# check_repos.py - 辅助：列出工作目录下 git 仓库及 origin remote（name|url|shallow|full）

import subprocess
from pathlib import Path

from lib import WORK_DIR


def main():
    for d in sorted(WORK_DIR.iterdir()):
        if not (d.is_dir() and (d / ".git").exists()):
            continue
        p = subprocess.run(["git", "-C", str(d), "remote", "get-url", "origin"],
                           capture_output=True, text=True)
        url = (p.stdout or "").strip().splitlines()[0] if (p.stdout or "").strip() else ""
        shallow = "shallow" if (d / ".git" / "shallow").exists() else "full"
        print(f"{d.name}|{url}|{shallow}")


if __name__ == "__main__":
    main()
