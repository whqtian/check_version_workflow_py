# lib.py - Python 版共享配置与工具函数（check_version_workflow_py）
# 与 PowerShell 版（../check_version_workflow）行为对齐；报告 project_version.md 格式为持久契约，逐字节兼容。
# 依赖：仅 Python 3.11+ 标准库（tomllib 读本机配置；本机须 Python 3.12 亦可）。

import ctypes
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

# Windows 控制台缺省 GBK，中文/管道场景统一 UTF-8（等价 PS 版 [Console]::OutputEncoding=UTF8）
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

# ------------------------------------------------------------------ 目录派生
# 仓库根 = 本文件所在目录；工作目录 = 仓库的上级目录（各项目仓库与报告所在处）
SCRIPT_DIR = Path(__file__).resolve().parent
WORK_DIR = SCRIPT_DIR.parent
REPORT_PATH = WORK_DIR / "project_version.md"
RESULT_PATH = WORK_DIR / "download_result.md"

# ------------------------------------------------------------------ 本机配置
# machine.toml（不入库）两台机各存一份；模板见 config/machine.example.toml。
# PS 版 machine.ps1 为 PowerShell 语法，Python 版改用 TOML（标准库 tomllib 只读）。
MACHINE_CONFIG_PATH = SCRIPT_DIR / "config" / "machine.toml"
MACHINE = {}
if MACHINE_CONFIG_PATH.exists():
    try:
        import tomllib
        with open(MACHINE_CONFIG_PATH, "rb") as _f:
            MACHINE = tomllib.load(_f)
        if not isinstance(MACHINE, dict):
            MACHINE = {}
    except Exception as _e:
        print(f"WARNING: 本机配置解析失败 {MACHINE_CONFIG_PATH}: {_e}", file=sys.stderr)
else:
    print(f"WARNING: 未找到本机配置 {MACHINE_CONFIG_PATH}，改用内置默认值；"
          f"请复制 config/machine.example.toml 为 config/machine.toml 并按本机情况修改", file=sys.stderr)

DOWNLOAD_DIR = Path(MACHINE.get("download_dir") or Path.home() / "Downloads")
GIT_BASH_EXE = MACHINE.get("git_bash_exe") or r"C:\Program Files\Git\bin\bash.exe"
PULL_ALL_EXCLUDE = [x for x in (MACHINE.get("pull_all_exclude") or []) if x]
# 工作目录之外的 git 仓库（machine.toml 的 [extra_repos]，键=仓库名，值=绝对路径），
# 参与 pull all 与 tag 跟随；路径不存在时按 NOT FOUND 处理（如某台机器没克隆该仓库）。
_EXTRA_REPOS = MACHINE.get("extra_repos") or {}
EXTRA_REPOS = {str(k): Path(v) for k, v in _EXTRA_REPOS.items()
               if isinstance(v, str) and v.strip()}
_INSTALL_DIRS = MACHINE.get("install_dirs") or {}
# 下载型项目升级成功后的安装包归档目录（本机专有，不入库；键名同 install_dirs）。
# 未配置的项目不归档——家里电脑的 machine.toml 无此键，功能自动关闭。
ARCHIVE_DIRS = MACHINE.get("archive_dirs") or {}

# -------------------------------------------------------------- 项目级元数据
# 九张映射与 PowerShell 版 lib.ps1 $* 一一对应（2026-10-02 v0.13.0 形态）。
# VERSION_PROJECTS / PULL_PROJECTS 为全量清单；下方按本机 enabled_projects 过滤为实际启用清单。
VERSION_PROJECTS = ["opencode", "MiMo-Code", "dbx", "oh-my-pi", "pi", "codex", "claudecode"]
PULL_PROJECTS = ["opencode", "MiMo-Code", "dbx", "oh-my-pi", "pi"]


def filter_enabled_projects(enabled, version_projects=None, pull_projects=None) -> tuple:
    """按 machine.toml 的 enabled_projects 过滤本机启用的追踪项目（缺省/空 = 全部）。
    enabled：机器配置的 enabled_projects 列表（可为 None/空）；未知项目名 → stderr WARNING 后忽略；
    版本清单顺序跟随 version_projects（缺省 VERSION_PROJECTS）原序；
    PULL 清单取 pull_projects 与版本清单的交集（缺省 PULL_PROJECTS）。
    返回 (version_projects, pull_projects)。"""
    version_projects = list(VERSION_PROJECTS if version_projects is None else version_projects)
    pull_projects = list(PULL_PROJECTS if pull_projects is None else pull_projects)
    names = [p for p in (enabled or []) if isinstance(p, str) and p.strip()]
    if not names:
        return version_projects, pull_projects
    known = set(version_projects)
    for name in names:
        if name not in known:
            print(f"WARNING: enabled_projects 中的未知项目 '{name}' 已忽略；"
                  f"有效项目: {', '.join(version_projects)}", file=sys.stderr)
    wanted = {name for name in names if name in known}
    version = [p for p in version_projects if p in wanted]
    pull = [p for p in pull_projects if p in wanted]
    return version, pull


# 按本机配置 enabled_projects 重算启用清单（缺省/空 = 全部六项，向后兼容）；
# 元数据映射保持全量——单项目显式查询、AUTO_UPGRADE/UPGRADE_META 等仍按全量登记口径工作。
VERSION_PROJECTS, PULL_PROJECTS = filter_enabled_projects(MACHINE.get("enabled_projects"))
EXPECTED_FILES = {
    "opencode": "",       # 官方安装器安装，走 UPDATE_CMDS（同 codex），不下载文件
    "MiMo-Code": "",
    "dbx": "DBX_*_x64-portable.zip",
    "oh-my-pi": "",
    "pi": "",
    "codex": "",
    "claudecode": "",
}
REPO_MAP = {
    "opencode": "anomalyco/opencode",
    "MiMo-Code": "XiaomiMiMo/MiMo-Code",
    "dbx": "t8y2/dbx",
    "oh-my-pi": "can1357/oh-my-pi",
    "pi": "earendil-works/pi",
    "codex": "openai/codex",
    "claudecode": "anthropics/claude-code",
}
UPDATE_CMDS = {
    "codex": "codex update",
    "oh-my-pi": "omp update",
    "opencode": "opencode upgrade",
    "pi": "pi update",
    "MiMo-Code": "mimo upgrade",
    "claudecode": "claude update",
}
# PATH 命令型项目（npm/bun/官方安装器全局安装）：本地版本 = 对 PATH 命令执行 --version
PATH_VERSION_CMDS = {
    "codex": "codex",
    "oh-my-pi": "omp",
    "opencode": "opencode",
    "pi": "pi",
    "MiMo-Code": "mimo",
    "claudecode": "claude",
}
# 版本号取自 git tags 的项目（上游该线只打 tag 不发 release）：项目 → tag 前缀
TAG_VERSION_REPOS = {"opencode": "v2"}
# 命令更新型项目自动执行配置（auto_upgrade.py）：
#   shell = bash（Git Bash -c）/ powershell（powershell.exe -NoProfile -Command）
#   process_names = 任一进程运行则跳过（tasklist 精确映像名；空列表 = 不检测）。
#   post_cmds = 后置命令列表（主更新命令成功后按序执行，任一失败判该项 Failed；缺省无）
#   min_process_count = 跳过升级所需的最少同名进程数（缺省 1；opencode 常驻一个后台 service，配 2 表示仅 1 个进程不视为运行中）
#   注意：codex 的 app-server-daemon 常驻运行且实测不影响 update，不检测；
#         名单勿放 bun（magpie 等其他工具的 bun.exe 常驻，会误挡 omp）
AUTO_UPGRADE = {
    "oh-my-pi": {"shell": "bash", "process_names": ["omp"]},
    "opencode": {"shell": "bash", "process_names": ["opencode"], "min_process_count": 2},
    "MiMo-Code": {"shell": "bash", "process_names": ["mimo"]},
    "pi": {"shell": "bash", "process_names": ["pi"], "post_cmds": ["pi update --extensions"]},
    "codex": {"shell": "powershell", "process_names": []},
    "claudecode": {"shell": "bash", "process_names": ["claude"]},
}
# 文件替换型升级元数据（upgrade.py）：目前仅 dbx（唯一下载型项目）
UPGRADE_META = {
    "dbx": {"process_name": "DBX", "exe": "DBX.exe", "kind": "zip",
            "method": "fileversion", "keep": ["data"]},
}
UPGRADE_TARGETS = {
    k: {**v, "install_dir": _INSTALL_DIRS.get(k, "")} for k, v in UPGRADE_META.items()
}


def get_project_exe_path(name: str):
    """exe 型项目的完整路径 = 本机配置 install_dir + 元数据 exe；未配置返回 None。"""
    t = UPGRADE_TARGETS.get(name)
    if not t or not t["install_dir"]:
        return None
    return str(Path(t["install_dir"]) / t["exe"])


def github_headers() -> dict:
    """GitHub PAT 从环境变量读取；未设置时退回匿名（60 次/小时限额）。"""
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        return {"Authorization": f"Bearer {token}"}
    print("WARNING: GITHUB_TOKEN 未设置，GitHub API 将匿名访问（限速 60/h）", file=sys.stderr)
    return {}


# ------------------------------------------------------------------ 版本工具
def normalize_version(tag: str) -> str:
    """版本规范化：剥 release tag 前缀（desktop-/v/rust-v）与尾部补零（0.6.30.0 ≈ 0.6.30）。
    与 PS 版 ConvertTo-NormalVersion 的替换顺序一致。"""
    t = re.sub(r"^desktop-", "", tag)
    t = re.sub(r"^v", "", t)
    t = re.sub(r"^rust-v", "", t)
    t = re.sub(r"(\.0)+$", "", t)
    return t


def _resolve_command(cmd: str) -> list:
    """把命令解析为可被 subprocess 直接执行的形态。
    Python 的 CreateProcess 不解析 .cmd/.ps1 shim（PS 会自动解析），在此显式展开：
    .cmd/.bat → cmd /c；.ps1 → powershell -NoProfile -File；其余（.exe/无扩展）直接执行。"""
    resolved = shutil.which(cmd)
    if not resolved:
        return [cmd]
    ext = Path(resolved).suffix.lower()
    if ext in (".cmd", ".bat"):
        return ["cmd.exe", "/c", resolved]
    if ext == ".ps1":
        return ["powershell.exe", "-NoProfile", "-File", resolved]
    return [resolved]


def path_command_version(cmd: str) -> str:
    """PATH 命令型项目本地版本：执行 --version，正则提取首个 x.y.z；读不到返回空串。
    与 PS 版 Get-PathCommandVersion 一致（其每行 Select-String 取首个匹配）。"""
    try:
        p = subprocess.run(_resolve_command(cmd) + ["--version"],
                           capture_output=True, text=True, timeout=30)
        out = (p.stdout or "") + "\n" + (p.stderr or "")
        m = re.search(r"\d+\.\d+\.\d+", out)
        return m.group(0) if m else ""
    except Exception:
        return ""


def file_version(exe_path: str) -> str:
    """读取 exe 的 VS_FIXEDFILEINFO 版本（dbx 的 FileVersionRaw 等价实现，标准库 ctypes）。"""
    try:
        ver = ctypes.windll.version
        size = ver.GetFileVersionInfoSizeW(str(exe_path), None)
        if not size:
            return ""
        data = ctypes.create_string_buffer(size)
        if not ver.GetFileVersionInfoW(str(exe_path), 0, size, data):
            return ""
        ptr = ctypes.c_void_p()
        length = ctypes.c_uint()
        if not ver.VerQueryValueW(data, "\\", ctypes.byref(ptr), ctypes.byref(length)):
            return ""
        # VS_FIXEDFILEINFO：dwSignature(4) dwStrucVersion(4) dwFileVersionMS(4) dwFileVersionLS(4)
        buf = ctypes.string_at(ptr.value, min(length.value, 16))
        ms, ls = struct.unpack_from("=II", buf, 8)
        return f"{ms >> 16}.{ms & 0xFFFF}.{ls >> 16}.{ls & 0xFFFF}"
    except Exception:
        return ""


def get_installed_version(name: str) -> str:
    """exe 型项目本地版本（UPGRADE_META；method=fileversion → FileVersionRaw，cmd → --version）。"""
    exe_path = get_project_exe_path(name)
    if not exe_path:
        return ""
    try:
        t = UPGRADE_TARGETS[name]
        if t["method"] == "fileversion":
            return file_version(exe_path)
        return path_command_version(exe_path)
    except Exception:
        return ""


def _version_tuple(v: str):
    """'0.6.30' → (0, 6, 30)；含非数字段返回 None（等价 PS [version]::TryParse 过滤）。"""
    try:
        return tuple(int(x) for x in v.split("."))
    except ValueError:
        return None


# ------------------------------------------------------------------ 报告构建
def table_row(cells) -> str:
    return "| " + " | ".join(str(c).replace("|", "\\|") for c in cells) + " |"


def compare_versions(gh_data, local_data, project_name: str = "") -> dict:
    """版本对比与状态判定，与 PS 版 Compare-Versions 对齐并增强：
    - OK：版本一致；UPDATE：落后且有安装包（下载型）；WAIT：落后且无安装包
    - AHEAD：本地超前于上游最新 release（发版窗口，如 mimo 0.1.15 > v0.1.14）——
      不算待更新，不进 Update Suggestions，也不触发 auto_download/auto_upgrade 询问
    返回 table_rows / update_tips / history_rows 及
    download_projects（可下载更新项）/ command_projects（可命令更新项）。"""
    table_rows, update_tips, history_rows = [], [], []
    download_projects, command_projects = [], []
    projects = [project_name] if project_name else VERSION_PROJECTS
    for proj in projects:
        gh = (gh_data or {}).get("repos", {}).get(proj)
        local = (local_data or {}).get("versions", {}).get(proj)
        expected = EXPECTED_FILES.get(proj, "")
        if gh and local:
            gh_version = normalize_version(gh["Tag"])
            local_version = normalize_version(local)
            match = gh_version == local_version
            ahead = (not match
                     and _version_tuple(gh_version) is not None
                     and _version_tuple(local_version) is not None
                     and _version_tuple(local_version) > _version_tuple(gh_version))
            has_match, matched_file = False, ""
            # 过滤空串：tags 型项目 AssetNames 为空，split 出的空元素会与空 expected 恒等
            for file in [f for f in gh.get("AssetNames", "").split(", ") if f]:
                if re.search(r"[\*\?]", expected):
                    pattern = "^" + re.escape(expected).replace(r"\*", ".*").replace(r"\?", ".") + "$"
                    if re.match(pattern, file):
                        has_match, matched_file = True, file
                        break
                elif file == expected:
                    has_match, matched_file = True, file
                    break
            # P1#5：版本不一致但 release 无可用安装包 → WAIT（区别于 UPDATE），
            # 避免下游 auto_download 为空 Installer File 拼出 404/字面 * URL
            status = "OK" if match else ("AHEAD" if ahead else ("UPDATE" if has_match else "WAIT"))
            change = ("No change" if match else
                      "Local ahead" if ahead else
                      ("Need update" if has_match else "No installer"))
            table_rows.append(table_row([proj, gh["Tag"], local, status,
                                         str(gh["AssetCount"]), matched_file, change]))
            if match:
                history_rows.append(table_row([proj, gh["Tag"], local, "No change"]))
            elif ahead:
                history_rows.append(table_row([proj, gh["Tag"], local, "Local ahead"]))
            elif proj in UPDATE_CMDS:
                command_projects.append(proj)
                update_tips.append(f"> - **{proj}**: GitHub released {gh['Tag']}, local {local}"
                                   f" - Run `{UPDATE_CMDS[proj]}` to update")
                history_rows.append(table_row([proj, gh["Tag"], local, UPDATE_CMDS[proj]]))
            elif has_match:
                download_projects.append(proj)
                url = (f"https://github.com/{REPO_MAP[proj]}/releases/download/"
                       f"{gh['Tag']}/{matched_file}")
                update_tips.append(f"> - **{proj}**: GitHub released {gh['Tag']}, local {local}"
                                   f" - [Download CLI]({url})")
                history_rows.append(table_row([proj, gh["Tag"], local, url]))
            else:
                update_tips.append(f"> - **{proj}**: GitHub released {gh['Tag']}, local {local}"
                                   f" - no installer asset yet, check https://github.com/{REPO_MAP[proj]}/releases")
                history_rows.append(table_row([proj, gh["Tag"], local, "Wait for installer asset"]))
        elif local:
            table_rows.append(table_row([proj, "Cannot fetch", local, "WARNING", "-", "-", "Local only"]))
            history_rows.append(table_row([proj, "Cannot fetch", local, "Local only"]))
    return {"table_rows": table_rows, "update_tips": update_tips, "history_rows": history_rows,
            "download_projects": download_projects, "command_projects": command_projects}


def build_report(timestamp: str, change_summary: str, table_rows,
                 update_tips, workflow_label: str, pull_status_lines=None) -> list:
    """报告正文（不含 History；History 由 write_history 追加），行序与文案与 PS 版一致。"""
    lines = []
    lines += ["# Project Version Tracking Results", "",
              "> Generated by GitHub Project Version Workflow.", "", "---", "",
              "## Current Run Info", "", f"- **Run Time**: {timestamp}"]
    if workflow_label == "Full (with git pull)":
        lines.append("- **Workflow**: Full (with git pull)")
    else:
        lines.append("- **Git Pull**: Standard workflow - skipped git pull")
    lines.append(f"- **Working Directory**: {WORK_DIR}")
    lines.append(f"- **Change Summary**: {change_summary}")
    if pull_status_lines:
        lines += ["", "---", "", "## Git Pull Results", ""] + list(pull_status_lines)
    lines += ["", "---", "", "## Update Suggestions", ""]
    if not update_tips:
        lines.append("> All projects up to date, no updates needed")
    else:
        lines += list(update_tips)
        lines.append("> - **Other projects**: No changes, versions match")
    lines += ["", "---", "", "## Version Comparison", "",
              table_row(["Project", "GitHub Latest", "Local", "Status", "Assets", "Installer File", "Change"]),
              "|---|---|---|---|---|---|---|"]
    lines += list(table_rows)
    return lines


def _read_text_raw(file_path: Path) -> str:
    """原样读取（禁用 universal newline）：报告为 CRLF 契约，等价 PS ReadAllText 不做换行转换。"""
    with open(file_path, "r", encoding="utf-8", newline="") as f:
        return f.read()


def read_existing_history(file_path: Path):
    """读取报告尾部 History：返回 (前两批拼接文本, 最大批次号)。正则与校验规则照搬 PS 版。"""
    if not file_path.exists():
        return "", 0
    content = _read_text_raw(file_path)
    batch_numbers = [int(m.group(1)) for m in re.finditer(r"\(Batch (\d+)\)", content)]
    if not batch_numbers:
        return "", 0
    last_batch = max(batch_numbers)
    history_parts = []
    for m in re.finditer(r"(?s)(### .+?\(Batch (\d+)\)).*?(?=### .+?\(Batch \d+\)|$)", content):
        section = m.group(0)
        # 表头校验：批次行后紧跟空行 + History 表头 + 分隔行
        if not re.match(r"(?s)^### .+\r?\n\r?\n\| Project \| GitHub Version \| Local Version \| Notes \|\r?\n\|---",
                        section):
            continue
        table_lines = [l for l in re.split(r"\r?\n", section) if l.startswith("|")]
        if len(table_lines) < 2 or any(
                len(re.split(r"(?<!\\)\|", l)) != 6 for l in table_lines):
            continue
        history_parts.append(section.strip())
        if len(history_parts) == 2:
            break
    if history_parts:
        return "\r\n\r\n".join(history_parts), last_batch
    return "", 0


def write_history(file_path: Path, old_history: str, new_batch: int,
                  timestamp: str, history_rows) -> None:
    """把本批 History 追加进报告并裁剪保留最近 3 批（含本批）。"""
    if not history_rows:
        return
    new_table = (table_row(["Project", "GitHub Version", "Local Version", "Notes"])
                 + "\r\n" + "|---|---|---|---|" + "\r\n" + "\r\n".join(history_rows))
    new_section = f"### {timestamp} (Batch {new_batch})" + "\r\n\r\n" + new_table
    full_history = new_section + "\r\n\r\n" + old_history if old_history else new_section
    batches = [m.group(0).strip() for m in
               re.finditer(r"(?s)### .+?\(Batch \d+\).*?(?=### .+?\(Batch \d+\)|$)", full_history)]
    batches = batches[:3]
    trimmed = "\r\n\r\n".join(batches)
    existing = _read_text_raw(file_path).rstrip() if file_path.exists() else ""
    new_content = existing + "\r\n\r\n---\r\n\r\n## History\r\n\r\n" + trimmed
    with open(file_path, "w", encoding="utf-8", newline="") as f:
        f.write(new_content)


# ------------------------------------------------------------------ 交互与互斥
def confirm(prompt: str, auto_yes: bool = False, timeout: float = 10.0) -> bool:
    """Y/N 确认（10 秒超时缺省 N；auto_yes 快速路径；stdin 非交互立即 N）。
    与 PS 版 Wait-YNConfirm 行为对齐：Windows 走 msvcrt 按键，等待前后各清空一次
    键盘缓冲区（等待前清掉残留键防"抢答"，等待后清掉本次未消费键防泄漏到下一询问）；
    POSIX 走 select + 行读。"""
    print()
    print(prompt)
    if auto_yes:
        print("Y (auto-confirmed by -Yes)")
        return True
    if not sys.stdin.isatty():
        return False
    answer = False
    if sys.platform == "win32":
        try:
            import msvcrt
            # 等待前清空键盘缓冲区：上一询问按 Y 后补按的回车、或子进程运行
            # 期间按下的键会残留到本次被立即消费（\r 按 N 处理），表现为
            # 询问刚出现就直接出 N，用户来不及选择
            while msvcrt.kbhit():
                msvcrt.getwch()
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                if msvcrt.kbhit():
                    ch = msvcrt.getwch()
                    if ch.lower() == "y":
                        answer = True
                        break
                    if ch.lower() in ("n", "\r", "\x1b"):
                        break
                time.sleep(0.1)
            while msvcrt.kbhit():
                msvcrt.getwch()
        except ImportError:
            return False
    else:
        # POSIX（Linux/WSL）：select 等待可读，超时按 N；读到行以 y/Y 开头为 Y
        import select
        deadline = time.monotonic() + timeout
        try:
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not select.select([sys.stdin], [], [], remaining)[0]:
                    break
                line = sys.stdin.readline()
                answer = line.strip().lower().startswith("y")
                break
        except OSError:
            return False
    print("Y" if answer else "N")
    return answer


def _pid_alive(pid: int) -> bool:
    """探测进程是否存活（Windows OpenProcess；POSIX os.kill(pid, 0) 信号 0 探活）。"""
    if sys.platform == "win32":
        try:
            kernel32 = ctypes.windll.kernel32
            kernel32.OpenProcess.restype = ctypes.c_void_p
            handle = kernel32.OpenProcess(0x0400, False, pid)
            if handle:
                kernel32.CloseHandle(handle)
                return True
            return False
        except Exception:
            return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # 进程存在但属其他用户
    except OSError:
        return False
    except Exception:
        return False


class FileLock:
    """跨进程互斥（PS 版 Global Mutex 的文件锁等价实现）：
    TEMP 下 O_CREAT|O_EXCL 原子建锁文件并写入 PID；持有者进程已死视为陈旧锁可接管；
    acquire(timeout) 对应 WaitOne，context manager 保证释放（对应 P1#8 仅持锁才释放）。"""

    def __init__(self, name: str, timeout: float = 120.0):
        self.path = Path(tempfile.gettempdir()) / f"cvw_{name}.lock"
        self.timeout = timeout
        self._fd = None

    def acquire(self) -> bool:
        deadline = time.monotonic() + self.timeout
        while True:
            try:
                self._fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(self._fd, str(os.getpid()).encode())
                return True
            except FileExistsError:
                if self._stale():
                    try:
                        self.path.unlink()
                    except OSError:
                        pass
                    continue
                if time.monotonic() >= deadline:
                    return False
                time.sleep(0.5)

    def _stale(self) -> bool:
        try:
            pid = int(self.path.read_text().strip())
        except Exception:
            return True
        return not _pid_alive(pid)

    def release(self) -> None:
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None
            try:
                self.path.unlink()
            except OSError:
                pass

    def __enter__(self):
        return self.acquire()

    def __exit__(self, *exc):
        self.release()
        return False
