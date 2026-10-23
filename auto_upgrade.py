# auto_upgrade.py - 命令更新型项目的自动升级（进程运行中则跳过该项）
# 与 auto_download.py（下载型）平行：处理 lib.py AUTO_UPGRADE 里的命令更新型项目
# Usage:
#   python auto_upgrade.py            升级报告中所有落后的命令更新型项目
#   python auto_upgrade.py oh-my-pi   只升级指定项目
#   python auto_upgrade.py -h         帮助

import re
import subprocess
import sys
from pathlib import Path

from lib import (AUTO_UPGRADE, GIT_BASH_EXE, PATH_VERSION_CMDS, REPORT_PATH,
                 UPDATE_CMDS, VERSION_PROJECTS, FileLock, _read_text_raw,
                 normalize_version, path_command_version)

HELP = """\
auto_upgrade.py - Auto-upgrade command-update projects (skip if CLI process is running)

Usage:
  python auto_upgrade.py              升级报告中所有落后的命令更新型项目
  python auto_upgrade.py oh-my-pi     只升级指定项目
  python auto_upgrade.py -h           显示本帮助

What it does:
  1. 从 project_version.md 的 Version Comparison 表解析命令更新型项目（lib.py
     AUTO_UPGRADE）的落后行（版本规范化不等，状态 WAIT/UPDATE）
  2. 逐项进程检测：AUTO_UPGRADE.process_names 的同名进程数达到 min_process_count
     （缺省 1）才视为运行中并跳过该项（不等待、不杀进程）；opencode 配 2 以豁免
     常年常驻的后台 service——仅 1 个进程不视为用户在用，2 个及以上照旧跳过
  3. 按配置的 shell 依次执行命令序列（UPDATE_CMDS 主更新命令 + AUTO_UPGRADE.post_cmds
     后置命令）：bash → Git Bash -c；powershell → powershell.exe -NoProfile -Command。
     后置命令在主命令成功后按序执行，任一失败判该项 Failed（如 pi 的 pi update --extensions）
  4. 升级后重新读取本地版本（--version），与报告 tag 规范化比对

Rules:
  - 无落后项属正常结束（exit 0）；codex 常驻守护进程不影响检测（空名单，实测不影响 update）
  - 进程检测按 min_process_count 阈值（缺省 1）判定，opencode 配 2 豁免常驻后台 service
  - 执行的是各 CLI 自己的更新命令（装最新版，不会降级）；本地超前于上游发版的项跳过
  - 与 upgrade.py（文件替换型）共用 cvw_soft_upgrade.lock 互斥锁，不会并发
  - 退出码：0 = 无失败（含全部跳过/无项）；1 = 任一项失败

Output: 控制台逐项结果 + Summary（不写结果文档）
"""


def _process_count(name: str) -> int:
    """同名进程计数：Windows 用 tasklist 精确映像名（等价 Get-Process -Name 计数，名单为无扩展名
    进程名），逐行匹配以 `"{name}.exe"` 开头的行（小写比较）后返回命中行数；
    POSIX（Linux/WSL）用 pgrep -c -x 精确进程名计数（stdout 去 strip 后转 int）。
    命令缺失、执行异常（含超时）或 stdout 解析失败一律按 0。"""
    if sys.platform == "win32":
        try:
            p = subprocess.run(["tasklist", "/NH", "/FO", "CSV", "/FI", f"IMAGENAME eq {name}.exe"],
                               capture_output=True, text=True, timeout=15)
            count = 0
            for line in (p.stdout or "").splitlines():
                if line.strip().lower().startswith(f'"{name}.exe"'):
                    count += 1
            return count
        except Exception:
            return 0
    try:
        p = subprocess.run(["pgrep", "-c", "-x", name], capture_output=True, text=True, timeout=15)
        return int((p.stdout or "").strip())
    except Exception:
        return 0


def _process_running(name: str, min_count: int = 1) -> bool:
    """进程检测：同名进程数达到 min_count 方判运行中（缺省 1，与旧版布尔语义一致）。"""
    return _process_count(name) >= min_count


def get_auto_upgrade_list(filter_project: str = "") -> list:
    """从报告 Version Comparison 表解析命令更新型项目的落后行。
    版本规范化后不等（状态 WAIT/UPDATE 均视为落后）；本地超前于上游发版的窗口排除——
    执行更新命令无意义且升级后校验必对不上报告旧 tag。"""
    if not REPORT_PATH.exists():
        print(f"ERROR: 报告不存在 {REPORT_PATH}，请先运行 run_standard.py")
        return []
    content = _read_text_raw(REPORT_PATH)
    items = []
    for proj in AUTO_UPGRADE:
        if filter_project and filter_project.lower() != proj.lower():
            continue
        esc = re.escape(proj)
        m = re.search(rf"\|\s*{esc}\s*\|\s*([^|]+)\|\s*([^|]+)\|\s*(?:UPDATE|WAIT)\s*\|", content)
        if not m:
            continue
        tag, local = m.group(1).strip(), m.group(2).strip()
        n_tag, n_local = normalize_version(tag), normalize_version(local)
        if n_tag == n_local:
            continue
        from lib import _version_tuple
        v_tag, v_local = _version_tuple(n_tag), _version_tuple(n_local)
        if v_tag is not None and v_local is not None and v_local > v_tag:
            print(f"跳过 {proj} ：本地 {local} 超前于上游最新 release {tag}（等待上游发版追平）")
            continue
        items.append({"project": proj, "tag": tag, "local": local})
    return items


def invoke_auto_upgrade_one(item: dict) -> str:
    proj, tag = item["project"], item["tag"]
    t = AUTO_UPGRADE[proj]
    cmd = UPDATE_CMDS[proj]
    # 命令序列 = 主更新命令 + post_cmds 后置命令（缺省无；仅执行层配置，不进展示口径）
    cmds = [cmd] + (t.get("post_cmds") or [])
    print(f"=== {proj} {tag}（本地 {item['local']}） ===")

    # 1. 进程检测：同名进程数达到项目阈值（min_process_count，缺省 1）则跳过（不等待、不杀进程）
    running = []
    for pn in t["process_names"]:
        count = _process_count(pn)
        if count >= t.get("min_process_count", 1):
            running.append(f"{pn}×{count}")
    if running:
        print(f"  检测到进程运行中（{', '.join(running)}），已跳过 {proj} 的自动升级；"
              f"请退出后手动运行: {' && '.join(cmds)}")
        return "Skipped"

    # 2. 按配置的 shell 逐条执行命令序列（主命令 + 后置命令；subprocess 输出直通终端，
    #    返回值与输出天然分离——PS 版 stdout 混入返回管道导致 switch 误计 Failed 的坑在 Python 不存在）
    for idx, c in enumerate(cmds):
        print(f"  执行: {c}（shell: {t['shell']}）")
        if t["shell"] == "bash":
            argv = [GIT_BASH_EXE, "-c", c]
        else:
            argv = ["powershell.exe", "-NoProfile", "-Command", c]
        try:
            proc = subprocess.run(argv)
        except Exception as e:
            print(f"  失败：更新命令执行异常 - {e}")
            return "Failed"
        if proc.returncode != 0:
            if idx == 0:
                print(f"  失败：更新命令退出码 {proc.returncode}")
            else:
                # 后置失败：本体已更新但附带项（如 pi 的 extensions）未更新；
                # 重跑 auto_upgrade 因无落后项不会自愈，必须显式判 Failed 引人关注
                print(f"  失败：后置命令退出码 {proc.returncode}（{c}）")
            return "Failed"

    # 3. 升级后校验：重新读本地版本，与报告 tag 规范化比对
    after = path_command_version(PATH_VERSION_CMDS[proj])
    if normalize_version(tag) == normalize_version(after):
        print(f"  成功（本地版本 {after}）")
        return "OK"
    print(f"  失败：升级后版本 [{after}] 与 {tag} 不符（CLI 可能未提供该渠道最新版，或 --version 输出形态变化）")
    return "Failed"


def main(argv) -> int:
    project_name = ""
    for a in argv:
        if a in ("-h", "--help", "help"):
            print(HELP)
            return 0
        else:
            project_name = a
    if project_name:
        matched = [p for p in VERSION_PROJECTS if p.lower() == project_name.lower()]
        if not matched:
            print(f"ERROR: Unknown project '{project_name}'. Valid: {', '.join(VERSION_PROJECTS)}")
            return 1
        project_name = matched[0]

    if not Path(GIT_BASH_EXE).exists():
        print(f"ERROR: Git Bash 未找到于 {GIT_BASH_EXE}（可在 config/machine.toml 的 git_bash_exe 指定）")
        return 1

    lock = FileLock("soft_upgrade")
    if not lock.acquire():
        print("ERROR: Another upgrade is running, timeout (120s).")
        return 1
    try:
        items = get_auto_upgrade_list(project_name)
        if project_name and not items:
            print(f"报告中 {project_name} 无落后行（或已是最新），无可升级项")
            return 0
        if not items:
            print("无可自动升级项（命令更新型项目全部最新）")
            return 0
        print(f"待自动升级: {len(items)} 项")
        ok = skipped = failed = 0
        for item in items:
            verdict = invoke_auto_upgrade_one(item)
            if verdict == "OK":
                ok += 1
            elif verdict == "Skipped":
                skipped += 1
            else:
                failed += 1
        print()
        print("========== Summary ==========")
        print(f"Success: {ok}")
        print(f"Skipped: {skipped}")
        print(f"Failed: {failed}")
        if failed > 0:
            return 1
    finally:
        lock.release()
    return 0


if __name__ == "__main__":
    # Ctrl+C 中断：干净退出（130 = 128+SIGINT，与 run_standard v1.6.2 / pull_projects v1.6.3 同约定），
    # 不刷 traceback；main 的 finally 先行 lock.release()，锁不泄漏
    try:
        raise SystemExit(main(sys.argv[1:]))
    except KeyboardInterrupt:
        print("\n已中断（Ctrl+C）；已完成的升级不受影响。")
        raise SystemExit(130)
