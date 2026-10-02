# get_local.py - 读取本地安装版本
# exe 型项目：路径 = 本机配置 install_dirs[项目] + 元数据 exe（目前仅 dbx，FileVersionRaw）
# PATH 命令型项目（lib.py PATH_VERSION_CMDS，官方安装器/包管理器全局）：对 PATH 命令执行 --version
# 输出顺序 = VERSION_PROJECTS（与 Step 2 get_releases 及报告表格一致）
# 独立运行: python get_local.py [项目名]
# 作为模块: get_local_versions(project_name=None) 返回 {项目: 版本或 'NOT FOUND'}

import sys

from lib import (PATH_VERSION_CMDS, UPGRADE_TARGETS, VERSION_PROJECTS,
                 get_installed_version, get_project_exe_path, path_command_version)


def get_local_versions(project_name: str = "") -> dict:
    versions = {}

    def read_one(name: str, reader):
        try:
            v = reader(name)
            if not v:
                raise RuntimeError("No version output")
            versions[name] = v
            print(versions[name])
        except Exception as e:
            versions[name] = "NOT FOUND"
            print(f"NOT FOUND - {e}")

    def exe_reader(name: str) -> str:
        if not get_project_exe_path(name):
            raise RuntimeError(f"本机配置未提供安装目录（config/machine.toml → install_dirs.{name}）")
        return get_installed_version(name)

    # 统一按 VERSION_PROJECTS 顺序遍历，逐项分派 exe 型 / PATH 命令型读取
    for proj in VERSION_PROJECTS:
        if project_name and project_name.lower() != proj.lower():
            continue
        print(f"=== {proj} ===")
        if proj in UPGRADE_TARGETS:
            read_one(proj, exe_reader)
        elif proj in PATH_VERSION_CMDS:
            read_one(proj, lambda n, _c=PATH_VERSION_CMDS[proj]: path_command_version(_c))
    return versions


if __name__ == "__main__":
    name = ""
    if len(sys.argv) > 1 and sys.argv[1] not in ("-h", "--help", "help"):
        name = sys.argv[1]
    if len(sys.argv) > 1 and sys.argv[1] in ("-h", "--help", "help"):
        print("get_local.py - 读取本地安装版本（exe 型 + PATH 命令型）")
        print("Usage: python get_local.py [项目名]")
        raise SystemExit(0)
    get_local_versions(name)
