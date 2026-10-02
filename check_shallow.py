# check_shallow.py - 辅助：列出各仓库 shallow 深度（name|shallow|HEAD 提交数）

import subprocess
from pathlib import Path

from lib import WORK_DIR


def main():
    for d in sorted(WORK_DIR.iterdir()):
        if not (d.is_dir() and (d / ".git").exists()):
            continue
        shallow = (d / ".git" / "shallow").exists()
        p = subprocess.run(["git", "-C", str(d), "rev-list", "--count", "HEAD"],
                           capture_output=True, text=True)
        count = (p.stdout or "").strip().splitlines()[0] if (p.stdout or "").strip() else ""
        print(f"{d.name}|{shallow}|{count}")


if __name__ == "__main__":
    main()
