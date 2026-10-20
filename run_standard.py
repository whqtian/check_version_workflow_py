# run_standard.py - 统一流程入口（标准/完整/单项目）
# Usage:
#   python run_standard.py            标准版本检查（默认）
#   python run_standard.py -pull      完整流程（含源码更新）
#   python run_standard.py -y         自动确认全部 Y/N 提示
#   python run_standard.py codex      单项目检查（不写报告）
#   python run_standard.py -h         帮助

import subprocess
import sys
from datetime import datetime
from pathlib import Path

from lib import (PULL_PROJECTS, REPORT_PATH, SCRIPT_DIR, VERSION_PROJECTS,
                 WORK_DIR, FileLock, build_report, compare_versions,
                 confirm, read_existing_history, write_history)

HELP = """\
run_standard.py - Standard workflow (with optional source update)

Usage:
  python run_standard.py           standard version check (default)
  python run_standard.py -pull     full version check with source updates
  python run_standard.py -y        auto-confirm all Y/N prompts (run auto_download,
                                   auto_upgrade and pull_projects without waiting)
  python run_standard.py codex     check single project only
  python run_standard.py -h        Show this help

What it does:
  Step 0: Check GitHub connectivity
  Step 1: Update default source projects (only with -pull)
  Step 2: Get GitHub release versions
  Step 3: Get local installed versions
  Step 4: Compare versions and generate report
  Step 5: Write report to project_version.md
  Step 6: Trim history to last 3 batches
  End:   At most two Y/N questions (10s timeout, default N; -y auto-confirms
        all; skipped with -pull; non-interactive input defaults to N):
        1) updates -- auto_download.py when download-type projects (dbx) have
           installable updates, else auto_upgrade.py when command-update
           projects are behind (locally-ahead projects don't count). The
           answer drives the middle steps too: with Y the downloaded
           packages are upgraded and command-update projects are refreshed
        2) pull_projects.py all

Output: project_version.md (in parent directory)
"""


def _invoke(script: str, *args, auto_yes: bool = False):
    """子脚本调用：本目录 .py 直接子进程执行（退出码非 0 打 WARN，与 PS 版 Invoke-Script 对齐）。
    PS 版 __JSON__ 协议废弃：结果文档/报告经文件契约交换，控制台输出实时透传。"""
    cmd = [sys.executable, str(Path(SCRIPT_DIR) / script)]
    cmd += [a for a in args if a]
    if auto_yes:
        cmd.append("-y")
    proc = subprocess.run(cmd)
    if proc.returncode != 0:
        print(f"WARN: {script} 异常结束 (exit={proc.returncode})")
    return proc.returncode


def run_update_prompts(result: dict, project_name: str, auto_yes: bool) -> None:
    """更新阶段询问（用户要求：最多两次选择）。
    ① 更新询问：有下载项时问「下载」，答案同时驱动中间两步——下载后升级安装包
       （-y 透传给 auto_download.py，其内部 upgrade.py 询问不再单独问）、命令更新项目刷新；
       没有下载项但有命令更新项时，同一位置改问「命令更新」；
    ② pull all 询问。答案 N 即跳过对应动作；-pull 模式不调用本函数。"""
    do_update = False
    if result["download_projects"]:
        do_update = confirm(
            "是否执行 auto_download.py 下载更新 (Y/N, 缺省N, 10秒超时)?", auto_yes)
        if do_update:
            print()
            print("[Auto Download] Running auto_download.py...")
            _invoke("auto_download.py", project_name, auto_yes=True)
    elif result["command_projects"]:
        do_update = confirm(
            "是否执行 auto_upgrade.py 命令更新（CLI 进程运行中的项目自动跳过）(Y/N, 缺省N, 10秒超时)?",
            auto_yes)
    if do_update and result["command_projects"]:
        print()
        print("[Auto Upgrade] Running auto_upgrade.py...")
        _invoke("auto_upgrade.py", project_name)
    if confirm("是否运行 pull_projects.py all (Y/N, 缺省N, 10秒超时)?", auto_yes):
        print()
        print("[Pull all] Updating all git repos under the working directory...")
        import pull_projects
        pull_projects.main("all")


def _run(argv) -> int:
    project_name = ""
    pull = False
    auto_yes = False
    for a in argv:
        if a in ("-h", "--help", "help"):
            print(HELP)
            return 0
        elif a in ("-y", "-Yes", "--yes"):
            auto_yes = True
        elif a == "-pull":
            pull = True
        else:
            project_name = a
    if project_name:
        matched = [p for p in VERSION_PROJECTS if p.lower() == project_name.lower()]
        if not matched:
            print(f"ERROR: Unknown project '{project_name}'. Valid: {', '.join(VERSION_PROJECTS)}")
            return 1
        project_name = matched[0]

    import check_github
    import get_local
    import get_releases

    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    lock = FileLock("version_tracking")
    if not lock.acquire():
        print("ERROR: Another script is running, timeout (120s).")
        return 1
    try:
        print()
        print("[Step 0] Checking GitHub connectivity...")
        github_ok = check_github.main()
        github_data = local_data = pull_data = None
        if pull and github_ok:
            print()
            print("[Step 1] Updating source projects (shallow fetch + reset)...")
            import pull_projects
            pull_data = pull_projects.main()
        if github_ok:
            print()
            print("[Step 2] Getting GitHub release versions...")
            github_data = get_releases.main(project_name)
        print()
        print("[Step 3] Getting local versions...")
        local_data = {"versions": get_local.get_local_versions(project_name)}

        print()
        print("[Step 4] Comparing versions...")
        result = compare_versions(github_data, local_data, project_name)
        old_history, last_batch = read_existing_history(REPORT_PATH)
        new_batch = last_batch + 1
        change_summary = ("All projects up to date" if not result["update_tips"]
                          else f"{len(result['update_tips'])} project(s) have new versions")

        print()
        print("[Step 5] Writing to project_version.md...")
        if project_name:
            print("Single project mode: report not updated")
        elif not github_ok:
            # GitHub 不可用时仅打印控制台摘要，不写报告、不消耗历史批次
            print("GitHub not connected: report not updated (local-only run, history untouched)")
        else:
            pull_status_lines = []
            if pull and pull_data and pull_data.get("results"):
                for proj in PULL_PROJECTS:
                    r = pull_data["results"].get(proj)
                    if r:
                        pull_status_lines.append(f"  - {proj}: {r}")
            elif pull:
                pull_status_lines.append("  Skipped - GitHub not connected")
            workflow_label = "Full (with git pull)" if pull else "Standard"
            lines = build_report(timestamp, change_summary,
                                 result["table_rows"], result["update_tips"],
                                 workflow_label, pull_status_lines)
            with open(REPORT_PATH, "w", encoding="utf-8", newline="") as f:
                f.write("\r\n".join(lines) + "\r\n")
            write_history(REPORT_PATH, old_history, new_batch, timestamp, result["history_rows"])
            print("Done! Report written to project_version.md")

        print()
        print("========== Summary ==========")
        print(f"GitHub Connected: {'Yes' if github_ok else 'No'}")
        print(f"Projects Tracked: {1 if project_name else len(VERSION_PROJECTS)}")
        print(f"Need Update: {len(result['update_tips'])}")
        for tip in result["update_tips"]:
            print(f"  {tip.replace('> - ', '')}")
    finally:
        lock.release()

    if not pull:
        run_update_prompts(result, project_name, auto_yes)
    return 0


def main(argv) -> int:
    """入口包装：把 Ctrl+C（KeyboardInterrupt）转成干净退出码 130，不刷 traceback。
    pull all、子脚本调用等交互阶段被中断时，已执行的步骤与已写出的报告不受影响。"""
    try:
        return _run(argv)
    except KeyboardInterrupt:
        print("\n已中断（Ctrl+C）；已执行的步骤与已写出的报告不受影响。")
        return 130


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
