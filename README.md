# check_version_workflow_py — GitHub 项目版本追踪工具（Python 版）

> **当前版本**：1.6.4（2026-10-02 自 PowerShell 版 v0.13.0 平行迁移而来，行为对齐；v1.3.0 起 pi 升级后自动执行 `pi update --extensions`；v1.4.0 起 opencode 进程检测按数量阈值，仅 1 个进程（常驻后台 service）不阻塞升级；v1.5.0 起下载型项目升级后自动归档安装包并清理旧包——归档目录经本机 `config\machine.toml` 的 `[archive_dirs]` 配置，未配置则不归档；v1.5.4 撤销 zip 快照方案，real-api-pricing 恢复浅层 git 克隆；v1.5.5 起 `opencode-2` 冻结 tag 参考仓由 pull 自动跟随上游最新 `v2.*` tag；v1.5.6 起 `machine.toml` 支持 `[extra_repos]` 登记工作目录之外的仓库参与 pull；v1.5.7 起结尾询问精简为两次——「更新」（下载/命令更新）与「pull all」，中间步骤跟随下载的选择；v1.5.8 修正 pull 汇总把 tag 跟随成功计成 `Failed`；v1.5.9 起 pull 入口校验 path 必须为 git 仓库根，点名非仓库目录只 SKIP 不落到父仓库；v1.6.0 起新增 Claude Code 追踪（`claude --version` / `claude update`）；v1.6.1 起 GitHub API 取版本对 `IncompleteRead` 等协议层异常重试，单个项目失败不再崩掉整个流程；v1.6.2 起 Ctrl+C 干净退出（码 130，不刷栈），pull 失败时控制台直接显示 git 的真实原因；v1.6.3 起 pull_projects.py 独立运行时 Ctrl+C 同样干净退出；v1.6.4 起 auto_upgrade.py 独立运行（含 run_standard 子进程方式）也干净退出）

## 概述

自动追踪 `<工作目录>` 目录下各 GitHub 项目的最新发布版本与本地安装状态，对比后将结果写入 `project_version.md`。本工作流不配置定时任务，日常手动运行（需要全自动可用 `-y` 一次跑完）。可通过 `config\machine.toml` 的 `enabled_projects` 按机器只启用部分追踪项目。

### 追踪项目（7 个）

| 项目 | GitHub 仓库 | 本地安装形态 | 版本获取方式 | 更新提示 |
|------|------------|-------------|-------------|---------|
| **opencode** | anomalyco/opencode | 官方安装器（`~\.opencode\bin`） | `opencode --version` | `opencode upgrade`（版本号取 git tags `v2` 前缀） |
| **MiMo-Code** | XiaomiMiMo/MiMo-Code | 官方安装器（`~\.mimocode\bin`） | `mimo --version` | `mimo upgrade` |
| **dbx** | t8y2/dbx | `install_dirs.dbx` | FileVersionRaw | GitHub release 下载（流式） |
| **oh-my-pi** | can1357/oh-my-pi | bun 全局（`omp.exe`） | `omp --version` | `omp update` |
| **pi** | earendil-works/pi | 官方安装器（`~\.pi\agent\bin`） | `pi --version` | `pi update`（+ 后置自动执行 `pi update --extensions`） |
| **codex** | openai/codex | npm 全局 | `codex --version` | `codex update` |
| **claudecode** | anthropics/claude-code | 官方安装器（`~\.local\bin\claude.exe`） | `claude --version` | `claude update` |

## 与 PowerShell 版的差异

| 项 | PowerShell 版（`..\check_version_workflow`） | Python 版（本目录） |
|---|---|---|
| 运行时 | pwsh 7 / Windows PowerShell 5.1（需 UTF-8 BOM 处理） | Python ≥ 3.11（仅标准库，零第三方依赖） |
| 本机配置 | `config\machine.ps1`（PowerShell 语法） | `config\machine.toml`（TOML，标准库 tomllib） |
| dbx 升级包下载 | IDM（IDMan.exe + DwnlData 分片轮询） | 标准库 `urllib` 流式下载（.part 暂存 + SHA256 + 重试 3 次） |
| `__JSON__` 行协议 | 子脚本经 stdout 交换数据 | 废弃：直接函数调用返回 dict |
| 互斥锁 | TEMP 下锁文件 + PID 陈旧检测（0.15.0 起与 py 版同构互通，原 Global Mutex 已废弃） | TEMP 下锁文件 + PID 陈旧检测 |
| GitHub API 抖动 | `_http_json` 自动重试 4 次（v0.14.2 起） | `_http_json` / 下载自动重试（v1.1.1 起加强至 4 次） |
| 报告格式 | `project_version.md` / `download_result.md` | **完全一致**（批次号无缝衔接，可互相接续运行） |

## 目录结构

```
<仓库根>\
├── check_github.py        # 检查 GitHub API 连通性
├── get_releases.py        # 获取 GitHub 最新版本（release/tags 两源）
├── get_local.py           # 读取本地安装版本
├── pull_projects.py       # 源码更新（浅拉取 + reset，带脏工作区保护）
├── run_standard.py        # 统一入口（标准/完整/单项目）
├── auto_upgrade.py        # 命令更新型项目自动升级（进程运行中则跳过）
├── auto_download.py       # 升级包流式下载（标准库，替代 IDM）
├── upgrade.py             # 下载文件升级替换（dbx）
├── check_repos.py         # 辅助：列出 <工作目录> 下 git 仓库及 remote
├── check_shallow.py       # 辅助：列出各仓库 shallow 深度
├── lib.py                 # 共享配置 + 工具函数
├── tests\                 # unittest 单元测试
├── docs\                  # 迁移报告等文档
├── check_version_workflow.md  # Agent 执行流程文档
├── changelog.md           # 变更日志
├── config\                # 本机配置（machine.toml 不入库；machine.example.toml 为模板）
└── VERSION                # 项目版本号
```

## 本机配置

复制模板并按本机修改（保存为 `config\machine.toml`，不入库，两台电脑各存一份）：

```toml
download_dir = 'D:\Downloads'          # 升级包落盘目录（缺省 %USERPROFILE%\Downloads）
git_bash_exe = 'C:\Program Files\Git\bin\bash.exe'   # auto_upgrade 用（有缺省值）

[install_dirs]
dbx = 'D:\Soft\DBX\'                   # 键名与 lib.py UPGRADE_META 一致

pull_all_exclude = []                  # pull all 额外排除的目录名

# 工作目录之外的 git 仓库（键=仓库名，值=绝对路径），同样参与 pull all 与 tag 跟随；
# 路径不存在按 NOT FOUND 上报。典型：办公机的 opencode-2 在 E:\code\opencode2
# [extra_repos]
# opencode2 = 'E:\code\opencode2'

# 本机启用的追踪项目（省略 = 全部 7 个；顺序任意）
# enabled_projects = ['opencode', 'dbx', 'codex']
```

> 未配置 `install_dirs` 的项目本地版本为 `NOT FOUND`（目前仅 dbx 需要）；PATH 命令型项目（opencode/pi/oh-my-pi/MiMo-Code/codex/claudecode）无需登记。
>
> `enabled_projects` 缺省或空列表 = 全部启用；结果顺序跟随 VERSION_PROJECTS 原序，未知项目名会给出 WARNING 并忽略。被过滤项目的单项目查询（`run_standard.py <名称>`）走合法名校验报 Unknown 属预期行为。

## 常用命令

```powershell
# 标准版本检查（写报告 + 两次结尾询问：更新、pull）
python run_standard.py

# 全自动（自动确认全部询问；dbx 下载后连带升级替换均不再询问）
python run_standard.py -y

# 完整流程（先 git pull 源码仓库）
python run_standard.py -pull

# 单项目检查（不写报告）
python run_standard.py opencode

# 单独执行各环节
python get_local.py
python get_releases.py opencode
python auto_upgrade.py
python auto_download.py dbx
python pull_projects.py all
python pull_projects.py dbx codex     # 多选：仅更新指定仓库（空格分隔）
python check_github.py

# 单元测试
python -m unittest discover -s tests
```

## 设计要点

- **零第三方依赖**：GitHub API 用 `urllib`，配置用 `tomllib`（3.11+），进程检测用 `tasklist`，文件版本用 `ctypes`
- **报告契约兼容**：与 PS 版共用 `D:\code\project_version.md`，History 批次号跨语言无缝衔接（实测 PS Batch 131 → py Batch 132）；文件读写显式 UTF-8 无 BOM、CRLF 原样（禁用 universal newline）
- **命令更新自动升级**：`auto_upgrade.py` 按 `$autoUpgrade` 配置执行——omp/opencode/mimo/pi/claude 走 Git Bash `-c`，codex 走 `powershell -NoProfile -Command`（用户实测）；进程运行中跳过（codex 常驻守护进程不检测，名单勿放 bun）
- **互斥**：锁文件（TEMP\cvw_*.lock）+ PID 陈旧检测；run_standard 与 upgrade/auto_upgrade 各一把，后者两脚本共用
- **单项目查询**：`run_standard.py opencode` 等支持仅查询单个项目，不写报告
- **历史记录**：`project_version.md` 保留最近 3 批历史，自动递增批次号，超出自动裁剪

完整设计见 [check_version_workflow.md](./check_version_workflow.md)，变更记录见 [changelog.md](./changelog.md)。
