# upgrade.py - 将 auto_download.py 下载成功的文件升级替换到安装位置
# 供其他 Agent 直接调用： python upgrade.py [项目名] [-WhatIf]
# 输入： 工作目录下 download_result.md 中“- 结果: 成功”的节（保存位置 + SHA256 + tag）
# 注意：直接替换、不备份；只覆盖不清空目标目录
#
# Usage:
#   python upgrade.py                升级 download_result.md 中所有“结果: 成功”项
#   python upgrade.py dbx            只升级指定项目（须在结果文档中有成功项）
#   python upgrade.py -WhatIf        只打印将要执行的动作，不改动任何文件
#   python upgrade.py -h             显示本帮助

import ctypes
import hashlib
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path

from lib import (ARCHIVE_DIRS, RESULT_PATH, UPGRADE_TARGETS, VERSION_PROJECTS, FileLock,
                 _read_text_raw, file_version, normalize_version)

HELP = """\
upgrade.py - Upgrade installed software from auto_download results

Usage:
  python upgrade.py               升级 download_result.md 中所有“结果: 成功”项
  python upgrade.py dbx           只升级指定项目（须在结果文档中有成功项）
  python upgrade.py -WhatIf       只打印将要执行的动作，不改动任何文件
  python upgrade.py -h            显示本帮助

What it does (per project, independent):
  1. 完整性复验：重算下载文件 SHA256，与结果文档记录比对
  2. 进程检查：目标 exe 正在运行（含文件被锁定）则打印提示并跳过该项，不等待、不杀进程
  3. 替换：直接覆盖，不备份（zip 解压后逐文件覆盖）
  4. 升级后校验：用与 get_local.py 相同方式读取本地版本，与 tag 比对
  5. 归档（可选）：配置了 machine.toml 的 archive_dirs.<项目> 时，把安装包移到该目录，
     并把该目录下同命名规则的旧包移入回收站；未配置则完全跳过

Rules:
  - 只覆盖、不清空目标目录；dbx 的 data/ 命中保留清单时跳过；直接替换不备份
  - archive_dirs 未配置（家里电脑）时不做归档，行为与本功能加入前完全一致
  - 走 UPDATE_CMDS 的项目自动跳过（命令更新，不做文件替换；清单见 lib.py UPDATE_CMDS）
  - 与 auto_upgrade.py 共用 cvw_soft_upgrade.lock 互斥锁
  - 退出码：0 = 无失败（含全部跳过）；1 = 任一项失败

Output: 控制台逐项结果 + Summary（不写结果文档）
"""

INVALID_HANDLE = ctypes.c_void_p(-1).value


def _file_locked(path: Path) -> bool:
    """独占打开测试：被锁定视为运行中（CreateFileW share_mode=0）。"""
    if not path.exists():
        return False
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateFileW.restype = ctypes.c_void_p
    handle = kernel32.CreateFileW(str(path), 0xC0000000, 0, None, 3, 0, None)
    if handle == INVALID_HANDLE or handle is None:
        return True
    kernel32.CloseHandle(handle)
    return False


def _process_running(name: str) -> bool:
    try:
        # tasklist 提示按本机代码页（中文机为 CP936）写到 stdout，与 text=True 的解码器
        # 不一定一致；此处只匹配 ASCII 映像名，容错解码以免读线程异常吞掉整段输出
        p = subprocess.run(["tasklist", "/NH", "/FO", "CSV", "/FI", f"IMAGENAME eq {name}.exe"],
                           capture_output=True, text=True, errors="replace", timeout=15)
        for line in (p.stdout or "").splitlines():
            if line.strip().lower().startswith(f'"{name}.exe"'):
                return True
        return False
    except Exception:
        return False


def _version_match(tag: str, installed: str) -> bool:
    """升级后版本比对：按点分段数值比较，允许 installed 尾部补零（P1#6 对齐）。"""
    if not installed:
        return False
    tm = re.search(r"\d+(\.\d+)+", tag)
    if not tm:
        return False
    im = re.match(r"\d+(\.\d+)*", installed)
    if not im:
        return False
    tag_parts = [int(x) for x in tm.group(0).split(".")]
    inst_parts = [int(x) for x in im.group(0).split(".") if x != ""]
    for i, tp in enumerate(tag_parts):
        ip = inst_parts[i] if i < len(inst_parts) else 0
        if tp != ip:
            return False
    for ip in inst_parts[len(tag_parts):]:
        if ip != 0:
            return False
    return True


def get_success_list(filter_project: str = "") -> list:
    """解析 download_result.md 中“结果: 成功”的节。"""
    if not RESULT_PATH.exists():
        print(f"ERROR: 结果文档不存在 {RESULT_PATH}，请先运行 auto_download.py")
        return []
    content = _read_text_raw(RESULT_PATH)
    heads = list(re.finditer(r"(?m)^##\s+(\S+)\s+(\S+)\s*$", content))
    items = []
    for i, h in enumerate(heads):
        proj_raw, tag = h.group(1), h.group(2)
        body_start = h.end()
        body_end = heads[i + 1].start() if i + 1 < len(heads) else len(content)
        body = content[body_start:body_end]
        canonical = [p for p in VERSION_PROJECTS if p.lower() == proj_raw.lower()]
        if not canonical:
            continue  # 跳过 Run Info / Update Items 等非项目节
        proj = canonical[0]
        if filter_project and filter_project.lower() != proj.lower():
            continue
        if not re.search(r"(?m)^-\s*结果:\s*成功\s*$", body):
            continue
        m_file = re.search(r"(?m)^-\s*保存位置:\s*(.+?)\s*$", body)
        m_hash = re.search(r"(?m)^-\s*SHA256:\s*([0-9A-Fa-f]+)\s*$", body)
        if not m_file or not m_hash:
            print(f"WARNING: {proj} {tag} 缺少保存位置或 SHA256，已跳过")
            continue
        items.append({"project": proj, "tag": tag,
                      "file": m_file.group(1).strip(), "sha256": m_hash.group(1).strip()})
    return items


def invoke_upgrade_one(item: dict, whatif: bool) -> str:
    proj, tag = item["project"], item["tag"]
    print(f"=== {proj} {tag} ===")
    if proj in _update_cmds():
        print(f"  跳过（走 {_update_cmds()[proj]}，不做文件替换）")
        return "Skipped"
    if proj not in UPGRADE_TARGETS:
        print("  跳过（无升级目标配置）")
        return "Skipped"
    t = UPGRADE_TARGETS[proj]
    if not t["install_dir"]:
        print(f"  跳过（本机配置未提供 {proj} 的安装目录，见 config/machine.toml → install_dirs）")
        return "Skipped"
    exe_path = Path(t["install_dir"]) / t["exe"]

    if whatif:
        print(f"  [WhatIf] 校验 {item['file']} SHA256")
        print(f"  [WhatIf] 进程检查 {t['process_name']}，运行中则跳过")
        print(f"  [WhatIf] 解压逐文件覆盖 {t['install_dir']}（不备份；"
              f"保留：{', '.join(t['keep']) if t['keep'] else '无'}）")
        return "Skipped"

    # 1. 完整性复验
    downloaded = Path(item["file"])
    if not downloaded.exists():
        print(f"  失败：下载文件不存在 {item['file']}")
        return "Failed"
    actual = hashlib.sha256(downloaded.read_bytes()).hexdigest().upper()
    if actual != item["sha256"].upper():
        print(f"  失败：SHA256 不一致（文档 {item['sha256']}，实测 {actual}）")
        return "Failed"

    # 2. 进程检查（含文件锁）
    if _process_running(t["process_name"]):
        print(f"  检测到 {t['exe']} 正在运行，请停掉程序后再升级；已跳过 {proj} 的升级")
        return "Skipped"
    if _file_locked(exe_path):
        print(f"  检测到 {exe_path} 被占用（可能正在运行），请停掉程序后再升级；已跳过 {proj} 的升级")
        return "Skipped"
    install_dir = Path(t["install_dir"])
    if not install_dir.exists():
        print(f"  失败：安装目录不存在 {t['install_dir']}")
        return "Failed"

    # 3. 替换（zip 解压逐文件覆盖，不备份；Keep 命中跳过）
    tmp_dir = None
    try:
        tmp_dir = Path(tempfile.mkdtemp(prefix=f"{proj}-upgrade-"))
        with zipfile.ZipFile(downloaded) as zf:
            zf.extractall(tmp_dir)
        src_root = tmp_dir
        children = list(tmp_dir.iterdir())
        if len(children) == 1 and children[0].is_dir():
            src_root = children[0]  # zip 套单一根目录则下沉一层
        keep_lower = [k.lower() for k in t["keep"]]
        for f in [p for p in src_root.rglob("*") if p.is_file()]:
            rel = os.path.relpath(f, src_root)
            rel_lower = rel.lower()
            if any(rel_lower == k or rel_lower.startswith(k + "\\") or rel_lower.startswith(k + "/")
                   for k in keep_lower):
                print(f"  保留（跳过覆盖）: {rel}")
                continue
            dest = install_dir / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, dest)
    except Exception as e:
        print(f"  失败：替换过程出错 - {e}")
        if tmp_dir:
            shutil.rmtree(tmp_dir, ignore_errors=True)
        return "Failed"

    # 4. 升级后校验
    installed = file_version(exe_path) if t["method"] == "fileversion" else ""
    if _version_match(tag, installed):
        print(f"  成功（本地版本 {installed}）")
        if tmp_dir:
            shutil.rmtree(tmp_dir, ignore_errors=True)
        _archive_installer(item, proj)
        return "OK"
    print(f"  失败：升级后版本 {installed} 与 {tag} 不符")
    return "Failed"


FO_DELETE = 0x0003
FOF_SILENT = 0x0004
FOF_NOCONFIRMATION = 0x0010
FOF_ALLOWUNDO = 0x0040


class _SHFILEOPSTRUCTW(ctypes.Structure):
    """SHFileOperationW 输入结构（只声明用到的字段）。"""
    _fields_ = [("hwnd", ctypes.c_void_p),
                ("wFunc", ctypes.c_uint),
                ("pFrom", ctypes.c_wchar_p),
                ("pTo", ctypes.c_wchar_p),
                ("fFlags", ctypes.c_uint16),
                ("fAnyOperationsAborted", ctypes.c_int),
                ("hNameMappings", ctypes.c_void_p),
                ("lpszProgressTitle", ctypes.c_wchar_p)]


def _recycle_delete(paths) -> tuple:
    """把文件移入 Windows 回收站（SHFileOperationW + FOF_ALLOWUNDO，仅标准库 ctypes）。
    返回 (已删除, [(未删路径, 原因)])；以"文件是否已不在"判定结果，不轻信返回码。"""
    paths = [Path(p) for p in paths if Path(p).is_file()]
    if not paths:
        return [], []
    if sys.platform != "win32":
        return [], [(p, "非 Windows 平台，跳过回收站删除") for p in paths]
    # pFrom 必须是双 \0 结尾的宽字符串；多个文件可放进同一次调用
    op = _SHFILEOPSTRUCTW()
    op.hwnd = None
    op.wFunc = FO_DELETE
    op.pFrom = "".join(str(p) + "\0" for p in paths) + "\0"
    op.pTo = None
    op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT
    res = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    deleted = [p for p in paths if not p.exists()]
    failed = [(p, f"SHFileOperationW 返回 {res}") for p in paths if p.exists()]
    return deleted, failed


def _archive_pattern(name: str) -> str:
    """由安装包名派生"同产品同格式"匹配式：把首个点分版本号替换为 *。
    DBX_0.6.37_x64-portable.zip → DBX_*_x64-portable.zip（x64 不带点，不会被误替换）。
    无点分版本号返回空串——此时不清理，避免误删归档目录里的其他文件。"""
    m = re.search(r"\d+(?:\.\d+)+", name)
    if not m:
        return ""
    return f"{name[:m.start()]}*{name[m.end():]}"


def _archive_installer(item: dict, proj: str) -> None:
    """下载型项目升级成功后归档安装包：移到本机配置 archive_dirs.<项目>，
    并把该目录下同命名规则的旧包移入回收站（本次文件按名排除，不会被删）。
    未配置 archive_dirs 时直接返回——该键只在本机 machine.toml（不入库）中，
    家里电脑因此与本功能完全隔离。"""
    raw = (ARCHIVE_DIRS.get(proj) or "").strip()
    if not raw:
        return
    src = Path(item["file"])
    if not src.is_file():
        print(f"  WARNING: 安装包不存在，跳过归档 {src}")
        return
    dest_dir = Path(raw)
    try:
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / src.name
        shutil.move(str(src), str(dest))
    except Exception as e:
        print(f"  WARNING: 归档失败 {src} -> {dest_dir}: {e}")
        return
    print(f"  归档: {dest}")
    pattern = _archive_pattern(src.name)
    if not pattern:
        return
    stale = [p for p in sorted(dest_dir.glob(pattern)) if p.is_file() and p.name != src.name]
    if not stale:
        return
    deleted, failed = _recycle_delete(stale)
    for p in deleted:
        print(f"  旧包已移入回收站: {p.name}")
    for p, why in failed:
        print(f"  WARNING: 旧包删除失败 {p.name}: {why}")


def _update_cmds():
    from lib import UPDATE_CMDS
    return UPDATE_CMDS


import os  # noqa: E402  （invoke_upgrade_one 的 relpath 使用）


def main(argv) -> int:
    project_name = ""
    whatif = False
    for a in argv:
        if a in ("-h", "--help", "help"):
            print(HELP)
            return 0
        elif a in ("-WhatIf", "-whatif", "--whatif"):
            whatif = True
        else:
            project_name = a
    if project_name:
        matched = [p for p in VERSION_PROJECTS if p.lower() == project_name.lower()]
        if not matched:
            print(f"ERROR: Unknown project '{project_name}'. Valid: {', '.join(VERSION_PROJECTS)}")
            return 1
        project_name = matched[0]

    lock = FileLock("soft_upgrade")
    if not lock.acquire():
        print("ERROR: Another upgrade is running, timeout (120s).")
        return 1
    try:
        items = get_success_list(project_name)
        if project_name and not items:
            print(f"ERROR: 结果文档中没有 {project_name} 的成功项，无法升级")
            return 1
        if not items:
            print("无可升级项（结果文档中没有“结果: 成功”的项目）")
            return 0
        ok = skipped = failed = 0
        for item in items:
            verdict = invoke_upgrade_one(item, whatif)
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
