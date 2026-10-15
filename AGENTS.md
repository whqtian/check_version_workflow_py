# Repository Guidelines

AI 助手在本仓库工作的指南。项目全中文（注释/文档/commit message），产出保持中文。

> **遇到问题先查 [LESSONS.md](./LESSONS.md)**——报错、命令失败、行为不符预期时先对照错题本；解决新问题后必须把「现象/根因/解法/日期」追加进去。本仓库近半数的坑（网络阻断、代码页解码、TOML 键序、伞仓库污染）都复发过不止一次。

## 项目概述

GitHub 项目版本追踪工具（Python 版）：追踪 7 个 GitHub 项目的最新 release 与本地安装版本，对比后写入 `project_version.md` 报告，并按需自动更新——命令更新型 6 项（`omp update`、`claude update` 等）与下载替换型 1 项（dbx）。手动运行，无定时任务。2026-10-02 自 PowerShell 版 v0.13.0 平行迁移；PS 版已冻结为参考实现（本机目录已移除），行为对齐、不回移植。

## 架构与数据流

单层模块结构：`lib.py` 是唯一共享库，10 个单文件脚本各自 `from lib import ...`，也可独立运行。

```
check_github.py（连通性，可选）
→ get_releases.py   GitHub API 取 tag/asset        → {'repos': ...}
→ get_local.py      本地版本（--version / FileVersionRaw）→ {'versions': ...}
→ lib.compare_versions   状态 OK/UPDATE/WAIT/AHEAD + 分类
→ run_standard.py   写报告（批次号+1，History 留 3 批）→ 两次结尾询问（更新、pull）
    命令更新型 → auto_upgrade.py（执行 UPDATE_CMDS 命令序列）
    下载型     → auto_download.py（流式下载+SHA256 → download_result.md）→ upgrade.py（zip 逐文件覆盖 + 归档 + 回收站）
    pull all   → pull_projects.py（浅拉取 + reset）
```

关键机制：

- **九张映射**（lib.py:62-152）= 项目注册表：`VERSION_PROJECTS`/`PULL_PROJECTS`（清单）+ `EXPECTED_FILES`/`REPO_MAP`/`UPDATE_CMDS`/`PATH_VERSION_CMDS`/`TAG_VERSION_REPOS`/`AUTO_UPGRADE`/`UPGRADE_META`（元数据）。
- **`enabled_projects` 过滤**（machine.toml，lib 导入时一次性重算）：**只过滤两个清单**；九张元数据映射保持全量。被过滤项目的单项目显式查询报 Unknown 属预期行为。
- **compare_versions 分类分支序**（lib.py:303-320）：match → ahead（本地超前，不算待更新）→ `proj in UPDATE_CMDS` → command_projects → `has_match` → download_projects。命令更新型 `EXPECTED_FILES` 为空串，落后时报告状态 WAIT 但仍进「命令更新」询问（同 codex/claudecode 路径）。
- **互斥锁**（`lib.FileLock`，`%TEMP%\cvw_*.lock`，O_EXCL + PID 陈旧检测，120s）：`cvw_version_tracking.lock`（run_standard）；`cvw_soft_upgrade.lock`（auto_upgrade 与 upgrade 共用）。
- **报告契约**：`E:/code/project_version.md` 与 `download_result.md`（`WORK_DIR = SCRIPT_DIR.parent`，即伞目录 E:/code）。UTF-8 无 BOM、CRLF 原样（写 `newline=""`、读禁 universal newline）、History 保留 3 批、批次号自动递增。
- **数据边界**：auto_upgrade 从报告解析落后行——遍历 `AUTO_UPGRADE` 全量键 + 报告行正则，报告里没有该项目的行即不动作（enabled_projects 排除的实现基础）。

## 关键目录

```
lib.py                   共享配置 + 工具（核心，改前必读）
run_standard.py          统一入口（标准 / -pull / -y / 单项目名）
get_releases.py          releases/latest；TAG_VERSION_REPOS 项目走 git tags API
get_local.py             本地版本：UPGRADE_TARGETS exe 型 / PATH_VERSION_CMDS 命令型
auto_upgrade.py          命令更新（进程运行中跳过；post_cmds 后置命令）
auto_download.py         流式下载（.part 暂存 + SHA256 + 重试 3 次）
upgrade.py               zip 解压逐文件覆盖（-WhatIf；archive_dirs 归档 + 回收站删除）
pull_projects.py         源码更新（脏区保护、git 仓库根校验、extra_repos、detached tag 跟随）
check_github/check_repos/check_shallow.py   辅助脚本
tests/test_all.py        unittest 55 项（单文件，15 个测试类）
config/machine.example.toml  模板（入库）；config/machine.toml 本机配置（不入库）
docs/python-migration-report.md   PS→py 迁移报告
VERSION / changelog.md / README.md / check_version_workflow.md / AGENTS.md / LESSONS.md
E:/code/project_version.md   报告实际落盘处（仓库外，格式是跨语言契约勿随手改）
```

## 开发命令

```bash
python run_standard.py            # 标准检查：写报告 + 结尾询问（非交互缺省 N）
python run_standard.py -y         # 全自动
python run_standard.py -pull      # 先 pull 源码仓库
python run_standard.py opencode   # 单项目（不写报告）
python -m unittest discover -s tests   # 全部测试（无 build/lint/打包步骤）
```

单脚本均可独立运行：`python <脚本>.py [项目名]`，`-h` 看用法。

## 代码约定与模式

- **零第三方依赖是硬约束**：urllib（GitHub API）、tomllib（配置）、tasklist（进程检测）、ctypes（文件版本 / 回收站 SHFileOperationW）。新增功能先找标准库方案，不引入 pip 包。
- **脚本模式**：`def main(argv) -> int`；可独立运行也可被 run_standard import 调 `main()`。退出码 0=无失败（含全部跳过）、1=任一失败。
- **from-import 拷贝绑定**：脚本拿到的 `REPORT_PATH`/`VERSION_PROJECTS` 等是导入时快照；测试须 patch 各脚本模块属性（如 `upgrade.RESULT_PATH`），patch `lib.*` 无效。
- **subprocess 输出直通终端**（不 capture），返回值与输出分离；外部命令输出按本机代码页（中文机 CP936）时须 `errors="replace"` 容错解码（tasklist 中文提示坑，勿回退）。
- **配置**：machine.toml 全部键可省略，缺省回退 lib.py 内置值；**顶层键必须写在首个表头之前**（TOML 表头后裸键归入该表——config/machine.example.toml 的键序即修复示范）；路径用单引号 literal string。
- 中文注释只在意图不明显处加；不留注释掉的代码与调试输出。
- 文档与 commit 全中文：commit `type: 描述 vX.Y.Z`（feat/fix，`+` 连接多改动）；changelog 条目 `## YYYY-MM-DD — vX.Y.Z：标题` + `**分类**` bullets（需求/feature/fix/实现/契约/文档/验证/测试）+ 末行 `- VERSION A → B`。

## 版本发布流程（每次行为变更）

1. `VERSION` 单行 bump（patch 修 bug / minor 加功能）
2. README 第 3 行「当前版本」同步 + 追加一句话摘要
3. changelog.md 顶部新条目（格式见上）
4. 行为变更同步对应文档：README 追踪项目表与命令清单、check_version_workflow.md「设计要点」、machine.example.toml 注释
5. commit + push origin master

**新增追踪项目核对单**（命令更新型与下载型二选一）：

- lib.py：`VERSION_PROJECTS`、`REPO_MAP`、`UPDATE_CMDS`、`PATH_VERSION_CMDS`、`AUTO_UPGRADE`、`EXPECTED_FILES`（命令型填 `""`；下载型改填 `UPGRADE_META` + machine.toml `install_dirs`）
- tests：`FULL_VERSION_PROJECTS`（下载型还要 `FULL_PULL_PROJECTS`）
- 文档：README 追踪表（计数 + 行）、check_version_workflow.md 三处清单、machine.example.toml 示例

## 运行时与工具

- Python ≥ 3.11（tomllib）；Windows 为主（POSIX 有 pgrep / os.kill 分支但非日常验证环境）
- Git Bash：bash 型更新命令经 `[GIT_BASH_EXE, "-c", cmd]` 执行；本机 `E:\Program Files\Git\bin\bash.exe`（machine.toml `git_bash_exe`；内置缺省 C 盘路径本机不存在）
- GitHub API 支持环境变量 `GITHUB_TOKEN` 提限额（缺省匿名 60/h）；`check_github.py` 测连通
- push 报 Empty reply / Connection reset 而浏览器能开 GitHub = git 没走代理。临时单次（勿持久化）：
  `git -c http.proxy=socks5h://127.0.0.1:10808 -c https.proxy=socks5h://127.0.0.1:10808 push origin master`

## 测试与 QA

- `python -m unittest discover -s tests`（15 类 55 项；无 coverage/lint 工具）
- **钉全量清单模式**：涉及项目清单的用例在 setUp 把 `lib.VERSION_PROJECTS` / `upgrade.VERSION_PROJECTS` 钉为 tests 顶部硬编码的 `FULL_VERSION_PROJECTS` / `FULL_PULL_PROJECTS`——本机 machine.toml 的 enabled_projects 不影响测试；**往 lib.py 全量清单加项目时必须同步这两个常量**
- **报告 stub 模式**：替换各脚本模块属性（`auto_upgrade.REPORT_PATH` / `upgrade.RESULT_PATH`）写临时假报告；回收站删除 stub `upgrade._recycle_delete`，不碰真回收站
- `CVW_REAL_REPORT` 环境变量覆盖真实报告夹具路径；缺省文件不存在时 1 项 skip（属预期）
- 行为修改的验证惯例：先复现后修复；`-WhatIf` / 单项目路径冒烟；真实 `run_standard.py` 端到端确认 Need Update 与报告表格

## 错题本（LESSONS.md）

- 位置：仓库根 `LESSONS.md`，倒序记录实际踩过的问题（现象/根因/解法/日期）
- **碰问题先查**：报错指纹（错误消息原文）能直接对上报错类别；网络类（git push 失败、GitHub 不可达）、解码类（UnicodeDecodeError/CP936）、静默失效类（TOML 键序、配置不生效）优先对照
- **解决必记**：新问题解决后追加一条；条目只收「实际发生且已验证解法」的，不收猜测性预防措施
- 与 changelog 的分工：changelog 记「改了什么」（版本维度），LESSONS 记「为什么错、怎么避」（问题维度）；同一问题两边都可记，角度不同

## 注意
- 旧文档中的 `D:\code` 为迁移前路径；实际工作目录与报告在 `E:/code`
- `E:/code` 是伞目录（多独立仓库并存）：本仓库只是其中子目录，报告落在伞根；git 操作一律 `git -C E:/code/check_version_workflow_py`，勿在伞根操作
- README「本机配置」TOML 示例片段键序有误（`pull_all_exclude` 位于 `[install_dirs]` 之后，照抄会解析进该表失效）——以 `config/machine.example.toml` 键序为准
