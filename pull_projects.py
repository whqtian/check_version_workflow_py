# pull_projects.py - 源码更新（浅拉取 + reset --hard，带脏工作区保护）
# Usage:
#   python pull_projects.py            更新跟踪的默认项目（PULL_PROJECTS）
#   python pull_projects.py <name>...  更新指定项目（可多选，空格分隔）
#   python pull_projects.py all        更新工作目录下全部 git 仓库
#   python pull_projects.py help       帮助
# 工作区有未提交改动或本地领先提交时跳过该仓库（SKIP），不执行 reset --hard；
# all 模式始终排除本工作流仓库自身（避免 reset --hard 覆盖本仓改动）。

import os
import re
import subprocess
import sys
import time
from pathlib import Path

from lib import EXTRA_REPOS, PULL_ALL_EXCLUDE, PULL_PROJECTS, SCRIPT_DIR, WORK_DIR

FETCH_TIMEOUT = 60  # 秒，fetch 单步超时（PS 版为 Start-Job 整体 60s，此处两步各 60s 近似）
TAG_GLOB = "v2.*"   # detached 仓库的 tag 跟随范围（当前仅为 opencode-2；后续钉其他线时改配置）


def _vkey(tag: str):
    """'v2.0.10' -> (2, 0, 10)；非标准三段版本返回 None（不参与比较）。"""
    m = re.match(r"v?(\d+)\.(\d+)\.(\d+)$", tag)
    return tuple(map(int, m.groups())) if m else None


def _follow_latest_tag(name: str, path: Path, results: dict) -> None:
    """detached HEAD（钉 tag 的冻结参考仓）自动跟随上游最新 tag。
    流程：fetch 范围内全部 tag -> 本地 semver 排序取最大 -> 大于当前才 checkout --detach。"""
    code, out = _git(path, "describe", "--tags", "--exact-match", "HEAD")
    current = out.splitlines()[0].strip() if code == 0 and out.splitlines() else ""
    if not current or _vkey(current) is None:
        results[name] = "SKIP: detached HEAD (not on a version tag)"
        print("  SKIP (detached HEAD, no version tag)")
        return
    code, out = _git(path, "fetch", "--depth", "1", "--prune-tags", "--prune", "origin",
                     f"+refs/tags/{TAG_GLOB}:refs/tags/{TAG_GLOB}", timeout=FETCH_TIMEOUT)
    if code != 0:
        results[name] = f"FAILED: tag fetch exit {code} - {' '.join(out.split())}"
        print(f"  FAILED (tag fetch, exit {code})")
        return
    code, out = _git(path, "tag", "--list", TAG_GLOB)
    if code != 0:
        raise RuntimeError(" ".join(out.split()))
    tags = [t.strip() for t in out.splitlines() if _vkey(t.strip())]
    if not tags:
        results[name] = f"SKIP: no tags matching {TAG_GLOB}"
        print("  SKIP (no upstream tags)")
        return
    latest = max(tags, key=_vkey)
    if _vkey(latest) <= _vkey(current):
        results[name] = f"OK (tag {current}, up to date)"
        print(f"  OK (tag {current} already latest)")
        return
    code, out = _git(path, "checkout", "--detach", latest, timeout=FETCH_TIMEOUT)
    if code != 0:
        results[name] = f"FAILED: checkout {latest} exit {code} - {' '.join(out.split())}"
        print(f"  FAILED (checkout {latest}) - {_brief(out)}")
        return
    results[name] = f"OK (tag {current} -> {latest})"
    print(f"  OK (tag {current} -> {latest})")


def _brief(text: str, limit: int = 220) -> str:
    """把 git / 异常输出压成一行并按长度截断，供控制台展示。
    完整内容本就存进 results[name]，这里只补「控制台看不到失败原因」的盲点
    （2026-10-16 实测：7 个仓库 fetch 全 FAILED (exit 128)，原因被吞，无法诊断）。"""
    s = " ".join((text or "").split())
    return s if len(s) <= limit else s[:limit] + " …"


def _git(path: Path, *args, timeout=None):
    p = subprocess.run(["git", "-C", str(path), *args],
                       capture_output=True, text=True, timeout=timeout)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def pull_one(name: str, path: Path, results: dict) -> None:
    if not path.exists():
        results[name] = "NOT FOUND"
        print(f"=== {name} === NOT FOUND")
        return
    # P1 防护：git -C <path> 会向上查找 .git，点名非仓库目录（zip 解压目录、
    # 仓库内普通子目录）会静默落到父仓库上 fetch / reset --hard。要求 path 自身
    # 就是仓库根（--show-toplevel 兼容 gitfile 形式的派生工作树）
    code, out = _git(path, "rev-parse", "--show-toplevel")
    toplevel = out.splitlines()[0].strip() if code == 0 and out.splitlines() else ""
    if not toplevel or os.path.normcase(str(Path(toplevel).resolve())) != os.path.normcase(str(path.resolve())):
        results[name] = "SKIP: not a git repository root"
        print(f"=== {name} === SKIP (not a git repository root)")
        return
    print(f"=== {name} ===")
    try:
        lock_file = path / ".git" / "shallow.lock"
        if lock_file.exists():
            lock_file.unlink()
            time.sleep(0.5)
        code, out = _git(path, "branch", "--show-current")
        if code != 0:
            raise RuntimeError(" ".join(out.split()))
        branch = out.splitlines()[0].strip() if out.splitlines() else ""
        if not branch:
            # detached HEAD（钉 tag 的冻结参考仓）：自动跟随上游最新版本 tag
            _follow_latest_tag(name, path, results)
            return
        # P0#2 防护：reset --hard 会丢弃未提交改动与未推送提交，先检查再放行
        # 只看跟踪文件的改动（??/!! 未跟踪行不受 reset 影响）
        code, out = _git(path, "status", "--porcelain=v1", "--untracked-files=normal")
        if code != 0:
            raise RuntimeError(" ".join(out.split()))
        tracked_dirty = [l for l in out.splitlines() if l and not re.match(r"^[?!][?!] ", l)]
        if tracked_dirty:
            preview = "; ".join(tracked_dirty[:3])
            results[name] = f"SKIP: dirty worktree ({len(tracked_dirty)} file(s): {preview})"
            print("  SKIP (dirty worktree)")
            return
        # HEAD 领先 origin/<branch> 即存在会被 reset 丢弃的本地提交；基准取不到时不拦截
        code, out = _git(path, "rev-list", "--count", f"origin/{branch}..HEAD")
        ahead_line = out.splitlines()[0].strip() if out.splitlines() else ""
        if code == 0 and re.match(r"^\d+$", ahead_line) and int(ahead_line) > 0:
            results[name] = f"SKIP: {int(ahead_line)} unpushed commit(s) on {branch}"
            print("  SKIP (unpushed commits)")
            return
        code, out = _git(path, "fetch", "--depth", "1", "origin", branch, timeout=FETCH_TIMEOUT)
        if code != 0:
            results[name] = f"FAILED: fetch exit {code} - {' '.join(out.split())}"
            print(f"  FAILED (fetch, exit {code}) - {_brief(out)}")
            return
        code, out = _git(path, "reset", "--hard", f"origin/{branch}", timeout=FETCH_TIMEOUT)
        if code != 0:
            results[name] = f"FAILED: reset exit {code} - {' '.join(out.split())}"
            print(f"  FAILED (reset, exit {code}) - {_brief(out)}")
            return
        results[name] = "OK"
        print("  OK")
    except subprocess.TimeoutExpired:
        results[name] = "TIMEOUT"
        print(f"  TIMEOUT ({FETCH_TIMEOUT}s)")
    except Exception as e:
        results[name] = f"FAILED: {e}"
        print(f"  FAILED - {_brief(str(e))}")


def summarize(results: dict) -> tuple[int, int, int]:
    """汇总计数 (ok, skipped, failed)。tag 跟随的成功串是 "OK (tag ...)"，
    必须与精确 "OK" 同算成功——否则 detached 参考仓（opencode2）的每次成功
    跟随都会被余数法计成 Failed。"""
    ok = sum(1 for v in results.values() if v == "OK" or v.startswith("OK ("))
    skipped = sum(1 for v in results.values() if v.startswith("SKIP"))
    return ok, skipped, len(results) - ok - skipped


def main(projects: str | list[str] = "") -> dict:
    results = {}
    repo_root = WORK_DIR
    # str 按空格/逗号拆为多选（"all" 仅在单独出现时走全量分支）；list 原样使用
    if isinstance(projects, str):
        names = [n for n in re.split(r"[,\s]+", projects.strip()) if n]
    else:
        names = list(projects)
    if names == ["all"]:
        # 排除两套工作流仓库自身：py 版自身与 PS 版仓库互相排除，避免 reset --hard
        # 覆盖对方未推送的改动（PS 版 pull_projects.ps1 的排除名单同理包含本仓库）
        self_names = {SCRIPT_DIR.name, "check_version_workflow"}
        candidates = [d for d in repo_root.iterdir() if d.is_dir() and (d / ".git").exists()]
        # machine.toml [extra_repos] 登记的外部仓库（如办公机 E:\code\opencode2）
        # 追加到队尾；同目录名已在 WORK_DIR 下时以工作目录内为准，不重复拉取
        inline_names = {d.name for d in candidates}
        extra = [(n, p) for n, p in EXTRA_REPOS.items()
                 if n not in inline_names and n not in self_names and n not in PULL_ALL_EXCLUDE]
        all_dirs = [d for d in candidates if d.name not in self_names and d.name not in PULL_ALL_EXCLUDE]
        excluded = [d for d in candidates if d.name in self_names or d.name in PULL_ALL_EXCLUDE]
        if excluded:
            print("Excluded (self/config): " + ", ".join(d.name for d in excluded))
        for i, d in enumerate(all_dirs):
            pull_one(d.name, d, results)
            if i < len(all_dirs) - 1 or i < len(extra):
                time.sleep(0.8)
        for i, (n, p) in enumerate(extra):
            pull_one(n, p, results)
            if i < len(extra) - 1:
                time.sleep(0.8)
    elif names:
        for i, name in enumerate(names):
            # 显式点名时也认 extra_repos 里的绝对路径（如 python pull_projects.py opencode2）
            pull_one(name, EXTRA_REPOS.get(name) or repo_root / name, results)
            if i < len(names) - 1:
                time.sleep(0.8)
    else:
        for i, proj in enumerate(PULL_PROJECTS):
            pull_one(proj, repo_root / proj, results)
            if i < len(PULL_PROJECTS) - 1:
                time.sleep(0.8)

    # Summary（PS 版 __JSON__ 行的机器协议在 py 版由 run_standard 直接消费返回值替代，
    # 独立运行时给人读的汇总）
    if results:
        ok, skipped, failed = summarize(results)
        print()
        print("========== Summary ==========")
        print(f"OK: {ok}")
        print(f"Skipped: {skipped}")
        print(f"Failed: {failed}")
    return {"results": results}


if __name__ == "__main__":
    args = sys.argv[1:]
    if any(a in ("-h", "--help", "help") for a in args):
        print("pull_projects.py - Shallow fetch/reset update for existing projects")
        print()
        print("Usage:")
        print("  python pull_projects.py            Update tracked projects")
        print("  python pull_projects.py <name>...  Update specific project(s) (multi-select, space separated)")
        print("  python pull_projects.py all        Update all git repos under the working directory")
        print("  python pull_projects.py help       Show this help")
        print("  工作区有未提交改动或本地领先提交时跳过该仓库（SKIP），不执行 reset --hard")
        print("  all 模式始终排除本工作流仓库自身（避免 reset --hard 覆盖本仓改动）")
        print()
        print(f"Tracked projects ({len(PULL_PROJECTS)}): {', '.join(PULL_PROJECTS)}")
        raise SystemExit(0)
    try:
        results = main(args)["results"]
    except KeyboardInterrupt:
        # Ctrl+C 中断：干净退出（130 = 128+SIGINT，与 run_standard v1.6.2 同约定），不刷 traceback
        print("\n已中断（Ctrl+C）；已完成的仓库不受影响。")
        raise SystemExit(130)
    # 独立运行退出码对齐仓库约定：0 = 无失败（含全部跳过），1 = 任一失败
    _, _, failed = summarize(results)
    raise SystemExit(1 if failed else 0)
