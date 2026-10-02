# check_version_workflow Python 版改造报告

> 日期：2026-10-02 ｜ 基线：PowerShell 版 v0.13.0（commit 8825aaa）｜ 交付版本：Python 版 v1.0.0

## 一、任务与决策

将 GitHub 项目版本追踪工作流从 PowerShell 平行迁移为 Python 版。经用户确认的三项决策：

1. **dbx 升级包下载**：弃用 IDM（IDMan.exe + DwnlData 分片轮询 + q_1.dt 队列解析，约 250 行 Windows 专有逻辑），改用 Python 标准库 `urllib` 流式下载（.part 暂存 + 边下边算 SHA256 + 3 次重试 + `--version` 探活）。
2. **PS 版处置**：原目录 `D:\code\check_version_workflow` 原样保留冻结为参考实现；Python 版建平行目录 `D:\code\check_version_workflow_py`；`D:\code\.gitignore` 白名单已加 `!/check_version_workflow_py/`（与 PS 版同等待遇）。
3. **dbx 保持下载/替换型**，不改命令更新。

## 二、交付物

```
D:\code\check_version_workflow_py\
├── lib.py               # 共享配置：九张元数据映射、比较/报告、锁文件、confirm、ctypes 文件版本
├── check_github.py      # 连通性
├── get_releases.py      # releases/latest + tags 语义化两源（重试 3 次）
├── get_local.py         # exe 型(FileVersionRaw/--version) + PATH 命令型
├── run_standard.py      # 统一入口：编排/单项目/-pull/-y/三询问/锁
├── auto_upgrade.py      # 命令更新自动执行：进程检测 + bash/powershell + 升级后校验
├── auto_download.py     # dbx 流式下载
├── upgrade.py           # dbx 文件替换（SHA256 复验/进程与文件锁/zip 解压覆盖/Keep）
├── check_repos.py / check_shallow.py
├── tests/test_all.py    # unittest 15 项
├── README.md / check_version_workflow.md / changelog.md / VERSION(1.0.0)
└── config/machine.example.toml（本机 machine.toml 已建）
```

技术选型：Python ≥ 3.11 **仅标准库**（tomllib / urllib / tasklist / ctypes / msvcrt），零第三方依赖，两台机无需 venv。

## 三、机制差异（PS → py）

| 机制 | PS 版 | Python 版 |
|---|---|---|
| 数据交换 | `__JSON__` stdout 行协议 | 废弃，函数返回 dict |
| 互斥 | Windows Global Mutex | TEMP 锁文件 + PID 陈旧检测（等价 AbandonedMutex 处理） |
| shim 解析 | PS 自动解析 .cmd/.ps1 | `_resolve_command` 显式展开（CreateProcess 不认 PATHEXT） |
| 换行处理 | ReadAllText 原样 | `_read_text_raw`（newline=''，禁用 universal newline） |
| SSL 抖动 | 失败记 Cannot fetch，手动重跑 | API 与下载均自动重试 3 次（本机已知环境问题） |
| 报告契约 | — | **完全一致**：CRLF、UTF-8 无 BOM、批次号跨语言无缝衔接 |

## 四、验证记录（全部实测）

**单元测试**（`python -m unittest discover -s tests`，15 项全过）：版本规范化（前缀/尾零）、比较三态（OK/UPDATE/WAIT）与命令提示/下载 URL、History 读取裁剪（真实报告只读夹具）、落后行解析与超前排除、版本分段比对（P1#6 防护）、成功节解析。

**真实冒烟**：
- `check_github.py` 连接成功
- `get_local.py` 六项目全读齐（dbx 0.6.30.0 / codex 0.160.0 / omp 18.4.10 / opencode 2.0.22 / pi 1.0.0 / mimo 0.1.15）
- `get_releases.py` 全量 + opencode tags 源实取 v2.0.22
- `run_standard.py` 全量 exit 0，报告写入 **Batch 132**（PS 版最后 Batch 131，跨语言无缝衔接）；三询问顺序出现，非交互默认 N
- `auto_upgrade.py` 全量与单项目：MiMo 超前窗口跳过提示、无可升级项 exit 0
- `auto_download.py dbx` 无更新分支正常写结果文档；`_stream_download` 真实下载 SHA256SUMS 文件，传输哈希与落盘一致
- `pull_projects.py dbx` OK（工作区已干净）；临时脏仓库实测 `SKIP: dirty worktree (1 file(s):  M tracked.txt)` 分支有效
- `upgrade.py` 空场景 exit 0；`check_repos.py` / `check_shallow.py` 扫描正常

## 五、开发过程中发现并修复的问题

1. **universal newline 破坏 CRLF 契约**（真 bug）：Python `read_text()` 默认把 CRLF 转 LF，History 追加后报告换行混乱。修复：统一 `_read_text_raw`（`newline=''`）读取。
2. **from-import 绑定污染**（测试方法）：`auto_upgrade.REPORT_PATH` 等是 import 时拷贝的绑定，测试 patch 必须打在各自模块上，patch `lib` 无效。
3. **测试自身两处**：fixture 批次顺序写反（History 最新批在前）；一次 fixture 误写真实 `download_result.md`（已用 `auto_download.py dbx` 真实运行恢复）。

## 六、未验项与风险

- **dbx 真实 UPDATE 全链路**：当前 dbx 与上游一致无 UPDATE 行，下载→替换的端到端未真实触发（函数级均已分测：流式下载实测通过、替换逻辑照搬 PS 版并含 WhatIf）。下次 dbx 发版时首次真实验证。
- **两套工作流并发**：PS 版与 py 版互斥锁不互通（Windows Mutex vs 锁文件），**不要并发运行**（文档已注明）。
- **办公机切换**：需确认 Python ≥ 3.11；手工建 `config\machine.toml`（参照 machine.example.toml）；py 目录目前未 git init，如需双机同步需初始化仓库并挂 remote。
- GitHub API 偶发 SSL 抖动为已知本机环境问题，py 版已内建重试，但极端情况下仍可能 Cannot fetch（重跑即可）。
