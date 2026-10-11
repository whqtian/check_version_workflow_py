# sync_real_api_pricing.py - real-api-pricing 内容快照同步（zip 覆盖式，非 git）
#
# 用途：用户只消费该仓库的数据/图表内容，不参与开发。git 仓库（.git 达 959MB，
# 被 17 个 origin/devin/* 分支引用钉住无法 gc）已改为 zip 快照：
# 每次运行下载 upstream main 分支 zip → 校验 → 解压 → 替换旧快照。
#
# Usage:
#   python sync_real_api_pricing.py          同步一次（run_standard ≥7 天自动调用，手动不限）
#   python sync_real_api_pricing.py -h       帮助
#
# 设计：
#   - 仅标准库（与 check_version_workflow_py 零依赖哲学一致），可独立运行，
#     不 import lib（不受工作流版本演进影响）
#   - 新快照先下载+校验+解压到临时区，全部通过才动旧目录；任一步失败旧内容不动
#   - 校验：zip CRC 全量走读 + 不安全路径过滤 + 解压后文件计数比对
#   - zip 落盘 D:\Downloads（本机下载目录），同步完成后即删除，不留残留
#   - 旧快照替换成功后移入回收站（删除红线：内容数据不永久删除）
#   - Windows 保留名/路径长度防御：zip 内出现非法条目直接中止（上游是普通文档仓）

import argparse
import ctypes
import hashlib
import shutil
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

REPO_ZIP_URL = "https://github.com/FeiZhuLulu/real-api-pricing/archive/refs/heads/main.zip"
ZIP_ROOT = "real-api-pricing-main"          # codeload zip 的顶层目录名
ZIP_DIR = Path(r"D:\Downloads")             # zip 落盘目录（完成后即删，不留文件）
TARGET_DIR = Path(__file__).resolve().parent.parent / "real-api-pricing"   # D:\code\real-api-pricing
STAMP_PATH = Path(__file__).resolve().parent / ".real_api_pricing_last_sync"   # 上次成功同步时间戳（epoch 秒）
RETRIES = 3

HELP = r"""\
sync_real_api_pricing.py - real-api-pricing 内容快照同步（zip 覆盖式，非 git）

Usage:
  python sync_real_api_pricing.py       下载 upstream main.zip 并覆盖本地快照
  python sync_real_api_pricing.py -h    显示本帮助

流程:
  1. 下载 main.zip 到 D:\Downloads（重试 3 次）
  2. zipfile 完整性校验（CRC 全量走读）
  3. 解压到临时目录，文件计数比对 zip 清单
  4. 旧快照改名备份 → 新快照就位 → 旧快照入回收站；zip 文件删除（中途失败自动回滚）
"""


def log(msg: str) -> None:
    print(msg, flush=True)


def download_zip(dest: Path) -> Path:
    last_err = None
    for attempt in range(1, RETRIES + 1):
        try:
            log(f"[1/4] 下载 zip（第 {attempt}/{RETRIES} 次）...")
            req = urllib.request.Request(REPO_ZIP_URL, headers={"User-Agent": "sync-real-api-pricing/1.0"})
            with urllib.request.urlopen(req, timeout=300) as resp, open(dest, "wb") as f:
                shutil.copyfileobj(resp, f)
            size_mb = dest.stat().st_size / 1024 / 1024
            log(f"      下载完成: {size_mb:.1f} MB")
            return dest
        except Exception as e:  # noqa: BLE001 - 网络类异常统一重试
            last_err = e
            log(f"      下载失败: {e}")
    raise RuntimeError(f"下载重试 {RETRIES} 次均失败: {last_err}")


def verify_zip(zpath: Path) -> None:
    log("[2/4] zip 完整性校验（CRC 全量走读）...")
    with zipfile.ZipFile(zpath) as z:
        bad = z.testzip()
        if bad is not None:
            raise RuntimeError(f"zip CRC 校验失败: {bad}")
        illegal = [n for n in z.namelist()
                   if n.startswith("/") or ".." in Path(n).parts or ":" in n]
        if illegal:
            raise RuntimeError(f"zip 内含不安全路径条目，中止: {illegal[:3]}")
        digest = hashlib.sha256(zpath.read_bytes()).hexdigest()
    log(f"      CRC 全部通过；SHA256: {digest}")


def extract_to(zpath: Path, dest: Path) -> int:
    log("[3/4] 解压到临时目录...")
    if dest.exists():
        shutil.rmtree(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zpath) as z:
        names = z.namelist()
        z.extractall(dest)
    extracted_root = dest / ZIP_ROOT
    if not extracted_root.is_dir():
        raise RuntimeError(f"解压后缺少顶层目录 {ZIP_ROOT}")
    # 文件计数比对（解压完整性）
    n_zip_files = sum(1 for n in names if not n.endswith("/"))
    n_disk_files = sum(1 for p in extracted_root.rglob("*") if p.is_file())
    if n_zip_files != n_disk_files:
        raise RuntimeError(f"解压文件数不一致: zip={n_zip_files} disk={n_disk_files}")
    log(f"      解压完成: {n_disk_files} 个文件")
    return n_disk_files


FOF_SILENT = 0x0004
FOF_NOCONFIRMATION = 0x0010
FOF_ALLOWUNDO = 0x0040


class _SHFILEOPSTRUCTW(ctypes.Structure):
    """SHFileOperationW 输入结构（与 upgrade.py 同款，只声明用到的字段）。"""
    _fields_ = [("hwnd", ctypes.c_void_p),
                ("wFunc", ctypes.c_uint),
                ("pFrom", ctypes.c_wchar_p),
                ("pTo", ctypes.c_wchar_p),
                ("fFlags", ctypes.c_uint16),
                ("fAnyOperationsAborted", ctypes.c_int),
                ("hNameMappings", ctypes.c_void_p),
                ("lpszProgressTitle", ctypes.c_wchar_p)]


def recycle_path(p: Path) -> None:
    """目录移入回收站（删除红线：内容数据一律回收站，不永久删除）。

    与 upgrade.py 的 _recycle_delete 同款 SHFileOperationW 结构体传法；
    结果以"路径是否已不在"判定，不轻信返回码。
    """
    if not p.exists():
        return
    op = _SHFILEOPSTRUCTW()
    op.hwnd = None
    op.wFunc = 3                                  # FO_DELETE
    op.pFrom = str(p) + "\0\0"                    # 双 \0 结尾的路径列表
    op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT
    ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    if p.exists():                                # 不轻信返回码，以结果为准
        raise RuntimeError(f"移入回收站失败: {p}")


def swap_into_place(new_snapshot_root: Path, target: Path) -> None:
    log("[4/4] 替换旧快照...")
    backup = target.with_name(target.name + ".old")
    recycle_path(backup)          # 上次异常残留的 .old 先清走
    rolled_back = False
    if target.exists():
        target.rename(backup)
        rolled_back = True
    try:
        try:
            new_snapshot_root.rename(target)   # 同盘直接改名（O(1)）
        except OSError:
            # TEMP 在 C:、目标在 D: 时 os.rename 报 WinError 17，回退 copytree
            shutil.copytree(new_snapshot_root, target)
    except Exception:
        if rolled_back and backup.exists() and not target.exists():
            backup.rename(target)   # 回滚，旧快照原地保留
        raise
    if backup.exists():
        recycle_path(backup)      # 替换成功后旧快照入回收站
    log("      替换完成，旧快照已入回收站")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(add_help=False)
    ap.add_argument("-h", "--help", action="store_true")
    args = ap.parse_args(argv)
    if args.help:
        print(HELP)
        return 0

    ZIP_DIR.mkdir(parents=True, exist_ok=True)
    zpath = ZIP_DIR / "real-api-pricing-main.zip"
    try:
        download_zip(zpath)
        verify_zip(zpath)
        with tempfile.TemporaryDirectory(prefix="sync-rap-") as td:
            extracted = extract_to(zpath, Path(td) / "extract")
            swap_into_place(Path(td) / "extract" / ZIP_ROOT, TARGET_DIR)
    finally:
        # zip 是小体积中转件：无论成功失败，完成后都从 D:\Downloads 清除，不落残留
        if zpath.exists():
            zpath.unlink()
            log("      zip 已删除: " + str(zpath))

    # 记录成功时间戳（run_standard.py 据此做 ≥7 天自动同步判定；手动运行不受限）
    import time
    STAMP_PATH.write_text(str(int(time.time())), encoding="utf-8")
    size_mb = sum(p.stat().st_size for p in TARGET_DIR.rglob("*") if p.is_file()) / 1024 / 1024
    log(f"完成: {TARGET_DIR} 现为 upstream main 快照（{extracted} 个文件, {size_mb:.1f} MB）")
    log("手动运行无频率限制；run_standard.py 每 ≥7 天自动调用一次")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
