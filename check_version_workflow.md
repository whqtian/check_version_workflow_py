# GitHub 项目版本流程（Python 版）

> Agent 执行每次版本追踪时，按以下步骤操作。流程文件几乎不改动，版本结果数据写入 `project_version.md`。

## 使用说明

本流程用于追踪 `<工作目录>` 目录下各项目的最新发布版本号与本地安装状态，结果写入 `project_version.md`，每次执行保留最近三次批次记录。

> **运行环境**：Python ≥ 3.11（仅标准库），工作目录 `D:\code\check_version_workflow_py`。所有脚本以 `python <脚本>.py` 调用，可在仓库根直接运行。

> **版本获取方式**：MiMo-Code、opencode、oh-my-pi、pi、codex、claudecode 用版本命令（`--version`），dbx 用 FileVersionRaw。

---

## 辅助脚本

仓库根下有 9 个可直接执行的 Python 脚本、1 个共享库（`lib.py`）和 1 份本机配置模板（`config\machine.example.toml`）。

> **机器专有值**（安装目录、下载目录、Git Bash 路径）统一放在 `config\machine.toml`；该文件不纳入版本控制，两台电脑各存一份。字段说明见 [README.md](./README.md) 的「本机配置」一节。

| 脚本 | 用途 | 调用方式 |
|------|------|---------|
| `check_github.py` | 检查 GitHub API 连通性 | `python check_github.py` |
| `get_releases.py` | 获取 GitHub 最新版本（release/tags 两源） | `python get_releases.py [name]` |
| `get_local.py` | 读取本地安装版本 | `python get_local.py [name]` |
| `pull_projects.py` | git pull 更新源码（仅完整流程） | `python pull_projects.py [name.../all/help]` |
| `run_standard.py` | 统一入口（标准/完整/单项目） | `python run_standard.py [-pull] [-y] [name]` |
| `auto_upgrade.py` | 命令更新型项目自动升级 | `python auto_upgrade.py [name]` |
| `auto_download.py` | 升级包流式下载（dbx） | `python auto_download.py [name] [-y]` |
| `upgrade.py` | 下载文件升级替换（dbx） | `python upgrade.py [name] [-WhatIf]` |
| `check_repos.py` | 辅助：列出 `<工作目录>` 下 git 仓库及 remote | `python check_repos.py` |
| `check_shallow.py` | 辅助：列出各仓库 shallow 深度与 commit 数 | `python check_shallow.py` |
| `lib.py` | 共享配置、比较与报告函数 | 由其他脚本 import |

> 各脚本的详细说明见 **[README.md](./README.md)**。

设计要点：
- **模块化**：`run_standard.py` 直接 import 子脚本模块调用 `main()`，返回 dict（PS 版的 `__JSON__` stdout 协议已废弃）
- **互斥锁**：锁文件 `%TEMP%\cvw_version_tracking.lock`（run_standard）与 `%TEMP%\cvw_soft_upgrade.lock`（auto_upgrade / upgrade 共用），O_EXCL 原子创建 + PID 陈旧检测，120s 超时
- **版本获取**：MiMo-Code/opencode/oh-my-pi/pi/codex/claudecode 用 `--version`，dbx 用 FileVersionRaw（ctypes 实现）；opencode 的版本号取 git tags（上游 v2 只打 tag 不发 release）
- **命令更新**：6 个命令型项目落后时按 `$autoUpgrade` 配置的 shell 自动执行更新命令（同名进程数达到 `min_process_count` 阈值才判运行中并跳过，缺省 1；`opencode` 配 2 豁免常年常驻的后台 service，仅 1 个进程不视为用户在用）；配了 `post_cmds` 后置命令的项目（如 pi 的 `pi update --extensions`）在主命令成功后追加执行，任一失败判该项 Failed
- **下载**：dbx 用标准库流式下载（.part 暂存 + SHA256 + 3 次重试），无 IDM 依赖
- **安装包归档**：下载型项目升级成功后，`upgrade.py` 把安装包移到本机 `config\machine.toml` 的 `[archive_dirs]` 所配目录，并把该目录下同命名规则（首个点分版本号替换为 `*`，如 `DBX_*_x64-portable.zip`）的旧包移入回收站；未配置 `archive_dirs` 的项目不归档，故该能力只在本机生效
- **单项目查询**：`get_releases.py opencode`、`run_standard.py opencode` 等支持仅查询单个项目
- **历史记录**：`project_version.md` 保留最近 3 批历史，自动递增批次号，超出自动裁剪
- **报告兼容**：与 PowerShell 版共用同一份报告，批次号跨语言无缝衔接

---

## Agent 标准执行流程

1. **检查连通**（可选）：`python check_github.py`
2. **运行标准流程**：`python run_standard.py`（或 `-pull` / `-y` / 单项目名）
3. **阅读报告**：`D:\code\project_version.md` 的 Update Suggestions 与 Version Comparison
4. **按需执行更新**：
   - 命令更新型（opencode/oh-my-pi/pi/MiMo-Code/codex/claudecode）：`python auto_upgrade.py`（或按提示手动运行 `omp update` 等）
   - 下载型（dbx）：`python auto_download.py dbx` → `python upgrade.py dbx`
5. **刷新报告**：更新后再跑一次 `python run_standard.py` 确认全 OK

> **注意**：与 PowerShell 版共用同一份 `project_version.md` / `download_result.md`。两版互斥锁已统一为同一组锁文件（PS 0.15.0 起与 py 版同构互通），PS 与 py 并发运行时后到者会等待或拒绝，报告契约受锁保护。
