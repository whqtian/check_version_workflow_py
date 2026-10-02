# check_github.py - 检查 GitHub API 连通性
# 独立运行: python check_github.py
# 作为模块: main() 返回 bool（PS 版 __JSON__ 协议在 Python 版废弃，改为直接返回值）

from lib import github_headers
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError


def main() -> bool:
    headers = github_headers()
    headers["User-Agent"] = "check-version-workflow"
    try:
        urlopen(Request("https://api.github.com", headers=headers), timeout=60)
        print("GitHub connected successfully")
        return True
    except HTTPError as e:
        code_part = f"HTTP {e.code}"
        msg = str(e.reason) or code_part
        print(f"GitHub connection failed: {code_part} - {msg}")
        return False
    except Exception as e:
        # DNS 失败等无 Response 场景输出 no response（#17b 对齐）
        print(f"GitHub connection failed: no response - {e}")
        return False


if __name__ == "__main__":
    ok = main()
    raise SystemExit(0 if ok else 1)
