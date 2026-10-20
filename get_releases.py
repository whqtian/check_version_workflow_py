# get_releases.py - 获取各项目最新版本
# 默认走 releases/latest；TAG_VERSION_REPOS 登记的项目（opencode）改走 git tags API
# （上游该线只打 tag 不发 release，releases/latest 恒指旧线），按前缀语义化取最大 tag。
# 独立运行: python get_releases.py [项目名]
# 作为模块: main(project_name=None) 返回 {'repos': {项目: {'Tag','AssetCount','AssetNames'} 或 None}}

import json
import re
import sys
import time
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
from http.client import HTTPException

from lib import (REPO_MAP, TAG_VERSION_REPOS, UPDATE_CMDS, EXPECTED_FILES,
                 VERSION_PROJECTS, github_headers)

_REPOS = [{"name": p, "owner_repo": REPO_MAP[p]} for p in VERSION_PROJECTS]


def _http_json(url: str, headers: dict, timeout: int = 10, retries: int = 4):
    """GET + JSON 解析；本机对 GitHub API 偶发 SSL EOF 抖动（已知环境问题），与
    auto_download 下载同策略但更强：共 retries 次尝试、间隔 1/2/4s 指数递增
    （实测 3 次连挂的抖动窗口可超 3s，1/2/4 撑过 7s）。http.client 协议层异常
    （IncompleteRead 等，HTTPException 子类而非 OSError，旧版会逃过重试与降级）
    同样纳入重试——GitHub 大响应体（如 codex 176 个 asset，约 560KB）易触发。"""
    last_exc = None
    for attempt in range(1, retries + 1):
        req = Request(url, headers={**headers, "User-Agent": "check-version-workflow"})
        try:
            with urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except (HTTPError, URLError, TimeoutError, OSError, HTTPException) as e:
            last_exc = e
            if attempt < retries:
                time.sleep(2 ** (attempt - 1))
    raise last_exc


def _asset_match(expected: str, asset_names):
    """按 expectedFiles 模式（支持 * 和 ?）在 assets 里找第一个命中名。"""
    if re.search(r"[\*\?]", expected):
        pattern = "^" + re.escape(expected).replace(r"\*", ".*").replace(r"\?", ".") + "$"
        for name in asset_names:
            if re.match(pattern, name):
                return name
    else:
        for name in asset_names:
            if name == expected:
                return name
    return None


def fetch_latest_tag(owner_repo: str, prefix: str, headers: dict) -> str:
    """git tags 版本源：matching-refs 取前缀下语义化版本最大的 tag。
    注意 refs 按字典序返回（v2.0.21 排在 v2.0.3 前），不能取'最后一个'；
    含非数字段的 tag（预发布后缀/异形命名）跳过。"""
    refs = _http_json(f"https://api.github.com/repos/{owner_repo}/git/matching-refs/tags/{prefix}", headers)
    best = None  # (tuple, tag)
    for r in refs:
        tag_name = r["ref"].replace("refs/tags/", "", 1)
        ver = _version_tuple_of(tag_name)
        if ver is None:
            continue
        if best is None or ver > best[0]:
            best = (ver, tag_name)
    if best is None:
        raise RuntimeError(f"前缀 {prefix} 下无可解析版本的 tag")
    return best[1]


def _version_tuple_of(tag: str):
    v = re.sub(r"^v", "", tag)
    try:
        return tuple(int(x) for x in v.split("."))
    except ValueError:
        return None


def main(project_name: str = "") -> dict:
    headers = github_headers()
    repos = list(_REPOS)
    if project_name:
        matched = [r for r in repos if r["name"].lower() == project_name.lower()]
        if not matched:
            print(f"ERROR: Unknown project '{project_name}'")
            raise SystemExit(1)
        repos = matched

    results = {}
    repo_projects = {}
    for repo in repos:
        repo_projects.setdefault(repo["owner_repo"], []).append(repo["name"])
    fetched = {}
    total_unique = len(repo_projects)
    fetch_count = 0
    for repo in repos:
        if repo["owner_repo"] in fetched:
            continue
        fetched[repo["owner_repo"]] = True
        fetch_count += 1
        try:
            if repo["name"] in TAG_VERSION_REPOS:
                # tags 型项目：无 release 资产 → AssetCount 0、AssetNames 空
                prefix = TAG_VERSION_REPOS[repo["name"]]
                tag = fetch_latest_tag(repo["owner_repo"], prefix, headers)
                proj_name = repo["name"]
                file_part = f" | update: {UPDATE_CMDS[proj_name]}" if proj_name in UPDATE_CMDS else ""
                print(f"{proj_name} | {tag} | assets: 0{file_part} (tags)")
                results[proj_name] = {"Tag": tag, "AssetCount": 0, "AssetNames": ""}
            else:
                release = _http_json(
                    f"https://api.github.com/repos/{repo['owner_repo']}/releases/latest", headers)
                assets = release.get("assets") or []
                asset_names = [a["name"] for a in assets]
                asset_names_str = ", ".join(asset_names)
                for proj_name in repo_projects[repo["owner_repo"]]:
                    expected = EXPECTED_FILES.get(proj_name, "")
                    file_part = ""
                    if proj_name in UPDATE_CMDS:
                        file_part = f" | update: {UPDATE_CMDS[proj_name]}"
                    elif expected:
                        matched_file = _asset_match(expected, asset_names)
                        if matched_file:
                            file_part = f" | file: {matched_file}"
                    print(f"{proj_name} | {release['tag_name']} | assets: {len(assets)}{file_part}")
                    results[proj_name] = {"Tag": release["tag_name"],
                                          "AssetCount": len(assets), "AssetNames": asset_names_str}
        except (HTTPError, URLError, RuntimeError, KeyError, ValueError, HTTPException) as e:
            for proj_name in repo_projects[repo["owner_repo"]]:
                print(f"{proj_name} | ERROR: {e}")
                results[proj_name] = None
        if fetch_count < total_unique:
            time.sleep(0.8)
    return {"repos": results}


if __name__ == "__main__":
    name = ""
    args = [a for a in sys.argv[1:] if a not in ("-h", "--help", "help")]
    if len(args) > 0:
        name = args[0]
    if len(sys.argv) > 1 and any(a in ("-h", "--help", "help") for a in sys.argv[1:]):
        print("get_releases.py - 获取各项目最新版本（releases/latest 或 git tags）")
        print("Usage: python get_releases.py [项目名]")
        raise SystemExit(0)
    data = main(name)
    print(json.dumps(data, ensure_ascii=False))
