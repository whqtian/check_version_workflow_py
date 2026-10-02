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
  2. 逐项进程检测：AUTO_UPGRADE.process_names 任一进程运行中则跳过该项（不等待、不杀进程）
  3. 按配置的 shell 执行更新命令（UPDATE_CMDS）：bash → Git Bash -c；
     powershell → powershell.exe -NoProfile -Command
  4. 升级后重新读取本地版本（--version），与报告 tag 规范化比对

Rules:
  - 无落后项属正常结束（exit 0）；codex 常驻守护进程不影响检测（空名单，实测不影响 update）
  - 执行的是各 CLI 自己的更新命令（装最新版，不会降级）；本地超前于上游发版的项跳过
  - 与 upgrade.py（文件替换型）共用 cvw_soft_upgrade.lock 互斥锁，不会并发
  - 退出码：0 = 无失败（含全部跳过/无项）；1 = 任一项失败

Output: 控制台逐项结果 + Summary（不写结果文档）
"""


def _process_running(name: str) -> bool:
    """进程检测：Windows 用 tasklist 精确映像名（等价 Get-Process -Name，名单为无扩展名进程名）；
    POSIX（Linux/WSL）用 pgrep -x 精确进程名。命令缺失或执行异常一律按未运行处理。"""
    if sys.platform == "win32":
        try:
            p = subprocess.run(["tasklist", "/NH", "/FO", "CSV", "/FI", f"IMAGENAME eq {name}.exe"],
                               capture_output=True, text=True, timeout=15)
            for line in (p.stdout or "").splitlines():
                if line.strip().lower().startswith(f'"{name}.exe"'):
                    return True
            return False
        except Exception:
            return False
    try:
        p = subprocess.run(["pgrep", "-x", name], capture_output=True, timeout=15)
        return p.returncode == 0
    except Exception:
        return False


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
    print(f"=== {proj} {tag}（本地 {item['local']}） ===")

    # 1. 进程检测：任一名单进程在运行则跳过（不等待、不杀进程）
    running = [pn for pn in t["process_names"] if _process_running(pn)]
    if running:
        print(f"  检测到进程运行中（{', '.join(running)}），已跳过 {proj} 的自动升级；请退出后手动运行: {cmd}")
        return "Skipped"

    # 2. 按配置的 shell 执行更新命令（subprocess 输出直通终端，返回值与输出天然分离——
    #    PS 版 stdout 混入返回管道导致 switch 误计 Failed 的坑在 Python 不存在）
    print(f"  执行: {cmd}（shell: {t['shell']}）")
    if t["shell"] == "bash":
        argv = [GIT_BASH_EXE, "-c", cmd]
    else:
        argv = ["powershell.exe", "-NoProfile", "-Command", cmd]
    try:
        proc = subprocess.run(argv)
    except Exception as e:
        print(f"  失败：更新命令执行异常 - {e}")
        return "Failed"
    if proc.returncode != 0:
        print(f"  失败：更新命令退出码 {proc.returncode}")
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
    raise SystemExit(main(sys.argv[1:]))
