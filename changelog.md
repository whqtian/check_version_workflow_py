# Changelog

## 2026-10-23 — v1.6.4：auto_upgrade.py 独立运行 Ctrl+C 干净退出（130 不刷栈）

- **需求**（用户）：`run_standard.py -Yes` 跑到 `[Auto Upgrade]` 的 `pi update --extensions` 时按 Ctrl+C，auto_upgrade 子进程刷出 `main → invoke_auto_upgrade_one → subprocess.run → _winapi.WaitForSingleObject` 整条 KeyboardInterrupt traceback（末尾仍打出父进程 run_standard 的「已中断」提示）
- **根因**：Windows 控制台 Ctrl+C 发给整个进程组——v1.6.2 的 run_standard 包装只护住父进程；auto_upgrade.py 作为子进程运行，其 `__main__` 块裸调 `main(sys.argv[1:])`，栈从 `subprocess.run` 一路冒到顶层
- **fix**：`__main__` 块包 `try/except KeyboardInterrupt`——打印「已中断（Ctrl+C）；已完成的升级不受影响。」并以 130（128+SIGINT）退出；main 的失败映射退出码 1 语义不动；中断时 main 的 `finally: lock.release()` 先行执行，锁不泄漏
- **验证**：exec 文件内真实 try 块 + 桩 main 抛 KeyboardInterrupt → 「已中断」+ 退出码 130；`py_compile` 通过；新增 `tests/test_all.py::TestAutoUpgradeStandaloneCtrlC`（单类冒烟通过，按用户要求未跑全套件）
- VERSION 1.6.3 → 1.6.4

## 2026-10-22 — v1.6.3：pull_projects.py 独立运行 Ctrl+C 干净退出（130 不刷栈）

- **需求**（用户）：`python pull_projects.py all` 在 fetch 阶段按 Ctrl+C，冒出 `main → pull_one → _git → subprocess.communicate → threading.join` 整条 KeyboardInterrupt traceback
- **根因**：v1.6.2 的入口包装只加在 run_standard.py；pull_projects.py 独立运行的 `__main__` 块裸调 `main(args)`，KeyboardInterrupt 从 `_git` 的 stdout 读线程 join 一路冒到顶层
- **fix**：`__main__` 块 `main(args)` 包 `try/except KeyboardInterrupt`——打印「已中断（Ctrl+C）；已完成的仓库不受影响。」并以 130（128+SIGINT）退出；同时修正独立运行退出码——原先裸调丢弃 `main` 返回的 `{"results": ...}` dict，任一项目 FAILED 时进程仍退出 0，违背「退出码 1 = 任一失败」约定，现取 `summarize(results)` 的 failed 计数映射（0 = 无失败含全部跳过，1 = 任一失败）；`main` 签名与返回值不动，run_standard 的 `pull_projects.main("all")` 调用不受影响（其自身包装已覆盖该路径）
- **验证**：exec 文件内真实 try 块 + 桩 main 抛 KeyboardInterrupt → 打印「已中断」且进程退出码 130；`pull_projects.py 不存在名` 正常路径 NOT FOUND/Failed: 1 → exit 1（修复前为 0）；`summarize({})` → (0,0,0) 空 results 安全退出 0；help 路径 exit 0；`py_compile` 通过；新增 `tests/test_all.py::TestPullProjectsStandaloneExitCodes` 4 项回归（单类冒烟通过，按用户要求未跑全套件）
- VERSION 1.6.2 → 1.6.3

## 2026-10-16 — v1.6.2：Ctrl+C 干净退出（130 不刷栈）；pull 失败控制台显示 git 真实原因

- **需求**（用户）：家里机 `run_standard.py -Yes` 两次踩坑——① pull all 阶段 Ctrl+C 刷出一整段 KeyboardInterrupt traceback；② 7 个仓库 `FAILED (fetch, exit 128)` 完全看不出为什么，无法诊断
- **fix ①**：`run_standard.py` 原 `main` 改名 `_run`，新增包装 `main`——`try: return _run(argv) except KeyboardInterrupt: print("已中断（Ctrl+C）；已执行的步骤与已写出的报告不受影响。"); return 130`。覆盖 Step 0-5 与 pull all 全部路径（中断时 `finally: lock.release()` 仍先执行，锁不泄漏）；退出码 130 取 SIGINT 的 shell 惯例
- **fix ②**：`pull_projects.py` 新增 `_brief(text, limit=220)`（压行 + 截断），`pull_one` 的 checkout / fetch / reset / except 四个失败分支的 `print` 都补上原因摘要。原先 `results[name]` 已存 stderr 摘要但控制台不显示——`exit 128` 是 git 的万能码，不附 stderr 等于没报错
- **测试**：新增 `TestCtrlCAndGitErrorVisibility` 3 例（Ctrl+C → 130 且打印已中断；`_brief` 压行与截断；`pull_one` fetch 失败时 results 与控制台输出都含 git 真实原因）；61 项全绿（1 skip）
- **验证**：真实冒烟——remote 指向 `https://127.0.0.1:1/x.git` 调 `pull_one`，控制台输出 `FAILED (fetch, exit 128) - fatal: unable to access '...': Failed to connect to 127.0.0.1:1 after 2112 ms: Could not connect to server`；退出码链路 `raise SystemExit(main([]))` → 进程退出码 130 且无 Traceback
- **已知限制**：Windows 下 `subprocess.Popen` + `os.kill(pid, CTRL_C_EVENT)` 发 Ctrl+C 实测未送达子进程，真实信号冒烟做不了，靠单测 + 退出码链路覆盖（已记 LESSONS.md）
- VERSION 1.6.1 → 1.6.2

## 2026-10-16 — v1.6.1：修 get_releases 崩在 IncompleteRead（重试与降级两处 except 均漏协议层异常）

- **需求**（用户）：家里机 `run_standard.py -Yes` 崩 `http.client.IncompleteRead(510420 bytes read, 51635 more expected)`，前 3 个项目已取到的结果作废
- **bug**：`IncompleteRead` 继承自 `http.client.HTTPException`，**不是** `OSError`/`URLError` 子类。`get_releases._http_json` 的重试 `except (HTTPError, URLError, TimeoutError, OSError)` 与 `main` 的降级 `except (HTTPError, URLError, RuntimeError, KeyError, ValueError)` 都没覆盖它 → 逃过 4 次重试，也逃过「该项目记 None 继续跑」，直接冒到顶层崩掉整个流程。触发条件是响应体大且传输中断：codex release 的 `AssetNames` 拼成约 560KB JSON（当时 176 个 asset，现已 318）
- **fix**：两处 except 均加 `HTTPException`（一个名字覆盖 IncompleteRead / BadStatusLine 等协议层异常）——`_http_json` 负责重试，`main` 负责重试耗尽后把该项目记 `None` 并打印 ERROR 行继续跑其余项目；`_http_json` docstring 补记两层异常的分类与本次坑
- **测试**：新增 `TestHttpJsonIncompleteRead` 3 例（IncompleteRead 用满 4 次重试后仍抛出；BadStatusLine 同样重试 4 次；`main("codex")` 重试耗尽返回 `{"repos": {"codex": None}}` 且不抛异常）；58 项全绿（1 skip）
- **验证**：真实 `python get_releases.py` 全量 5 项取齐（codex `rust-v0.163.0` assets 318、claudecode `v2.1.304` assets 10），无 traceback
- **遗留**：`auto_download.py _stream_download` 的重试列表同为 `(HTTPError, URLError, OSError)`，下载路径同样会 IncompleteRead——本次按最小改动未动，已记入 LESSONS.md 待修
- VERSION 1.6.0 → 1.6.1

## 2026-10-15 — v1.6.0：新增 Claude Code 追踪（claudecode）

- **需求**（用户）：类似 codex，增加 claudecode 的版本/更新跟踪项
- **feature**：`lib.py` 六处映射新增 `claudecode`——`VERSION_PROJECTS` 末尾、`REPO_MAP["anthropics/claude-code"]`、`UPDATE_CMDS["claude update"]`、`PATH_VERSION_CMDS["claude"]`、`AUTO_UPGRADE[shell=bash, process_names=["claude"]]`、`EXPECTED_FILES[""]`。与 codex 同属命令更新型：`EXPECTED_FILES` 为空 → 落后时报告状态 WAIT（无安装包资产匹配），但 `proj in UPDATE_CMDS` 命中（compare_versions 分支序：AHEAD → UPDATE_CMDS → has_match）→ 进 `command_projects`，由 auto_upgrade 走「命令更新」询问
- **配置依据**（本机实测）：`claude` 位于 `~\.local\bin\claude.exe`（官方安装器，非 npm 全局）；`claude --version` → `2.1.300 (Claude Code)`（`path_command_version` 正则提取首个 x.y.z 即可）；`claude update` 子命令存在（help 显示 `update|upgrade`）；`claude.exe` 为独立原生映像，tasklist 可精确检测 → `process_names=["claude"]`（区别于 codex 的 `[]`——codex 有常驻 daemon 不检测）
- **契约**：`PULL_PROJECTS` 不含 claudecode（工作目录无该仓库，与 codex 同）；`TAG_VERSION_REPOS` / `UPGRADE_META` 不涉及（走 releases/latest、非下载型）；`normalize_version` 无需改动（tag `v2.1.300` 剥 `v` 后即语义化版本）；九张映射保持全量，单项目显式查询不受 enabled_projects 影响
- **文档**：README 追踪项目表 6 → 7 个并新增 claudecode 行、第 3 行版本说明、PATH 命令型项目清单、命令更新 shell 分组（claude 归 bash）；check_version_workflow.md 版本获取/命令更新/按需执行更新三处清单同步；machine.example.toml `enabled_projects` 示例与 PATH 命令型注释同步
- **验证**：`get_releases.py claudecode` → `v2.1.300 | assets: 10 | update: claude update`；`get_local.py claudecode` → `2.1.300`；`run_standard.py` 全流程 Projects Tracked: 5（本机 enabled_projects 已加 claudecode），报告表格含 claudecode 行且 v2.1.300 = 2.1.300 OK；`auto_upgrade.py MiMo-Code` 仍 Unknown（本机过滤生效）；unittest 55 项全绿（1 skip 为真实报告夹具缺省）
- VERSION 1.5.9 → 1.6.0

## 2026-10-12 — v1.5.9：pull 入口校验——点名非 git 仓库目录不再落到父仓库

- **需求**（用户）：修 P1（入口校验）
- **bug**：`pull_projects.pull_one` 只检查 `path.exists()`，不校验 path 是否为 git 仓库根。所有操作走 `git -C <path>`，git 会向上查找 `.git`——点名 zip 解压目录或仓库内普通子目录时会静默操作**父仓库**。实测（opencode2 当时为解压目录）：`git -C E:/code/opencode2 rev-parse --show-toplevel` = `E:/code`，`pull_projects.py opencode2` 报的 `SKIP (dirty worktree)` 检查的其实是 E:/code 根的文件（AGENTS.md/README.md/projects_inventory.md）。若父仓库干净且无未推送提交，随后的 `fetch --depth 1 origin <branch>` + `reset --hard origin/<branch>` 会打在父仓库上，可丢弃其全部未提交改动。触发路径：显式点名非仓库目录、`[extra_repos]` 登记此类路径（`all` 模式要求目录内有 `.git`，不受影响）
- **fix**：`pull_one` 在 `exists()` 之后加仓库根校验——`git rev-parse --show-toplevel` 失败或结果 ≠ path 自身（`resolve()` + `normcase` 比较）即 `SKIP: not a git repository root` 并返回。用 `--show-toplevel` 而非直接判断 `.git` 存在，兼容 gitfile 形式的派生工作树
- **测试**：新增 `TestPullEntryGuard` 2 例（仓库内子目录 → SKIP；仓库外普通目录 → SKIP）；55 项全绿（1 skip）
- **验证**：`E:/code/_p1smoke`（父仓库内子目录）实测 `SKIP (not a git repository root)`（修复前会落到 E:/code 上做脏检查）；`pull all` 实测 `OK: 13 / Skipped: 0 / Failed: 0`，真仓库行为不变
- VERSION 1.5.8 → 1.5.9

## 2026-10-12 — v1.5.8：修正 pull 汇总把 tag 跟随成功计成 Failed

- **需求**（用户）：`pull all` 汇总出现 `Failed: 1`，但 13 个仓库全部 `OK`——确认是不是 opencode2 的问题
- **bug**：`pull_projects.py` 汇总用 `ok = sum(... if v == "OK")` 只认精确 `"OK"`，而 v1.5.5 起的 tag 跟随成功串是 `"OK (tag vX.Y.Z already latest)"` / `"OK (tag A -> B)"`——既不等于 `"OK"` 又不以 `"SKIP"` 开头，被余数法 `failed = len(results) - ok - skipped` 计成失败。纯计数缺陷，仓库状态与实际行为均正常（`run_standard` 报告只回显 `PULL_PROJECTS`，opencode2 不在其中，故报告未被污染）
- **fix**：抽出 `summarize(results) -> (ok, skipped, failed)`，成功判定放宽为 `v == "OK" or v.startswith("OK (")`；`main()` 改为调用该函数
- **测试**：新增 `TestPullSummary` 2 例（混合 `"OK"` / `"OK (tag ...)"` / `SKIP` / `FAILED` → (3,1,1)；`NOT FOUND` → (0,0,1)）；53 项全绿（1 skip）
- **验证**：`python pull_projects.py opencode2` 实测由 `OK: 0 / Failed: 1` 变为 `OK: 1 / Failed: 0`；`pull all` 实测 `OK: 13 / Failed: 0`
- VERSION 1.5.7 → 1.5.8

## 2026-10-12 — v1.5.7：结尾询问精简为两次（更新 + pull），中间步骤跟随下载选择

- **需求**（用户）：结尾询问太多，只要「下载选择」和「pull 选择」两次；中间两步跟随下载的选择——下载 Y 则下载后升级安装包、命令更新一并执行，下载 N 则两者一并跳过
- **feature**：`run_standard.py` 抽出 `run_update_prompts(result, project_name, auto_yes)`——① 更新询问：有下载项时问 auto_download（其答案同时驱动中间两步：`-y` 透传给 auto_download.py，内部 upgrade.py 询问不再单独问；Y 且有命令更新项时继续跑 auto_upgrade.py）；没有下载项但有命令更新项时同一位置改问 auto_upgrade；② pull all 询问。`main()` 结尾改为调用该函数
- **行为**：有下载项 → 两次询问（下载 + pull）；无下载项有命令项 → 两次询问（命令更新 + pull）；无可更新项 → 一次（pull）。`-pull` 模式跳过全部询问、`-y` 全自动、非交互默认 N 的语义均不变
- **文档**：`run_standard.py -h` 的 End 段改写为「At most two Y/N questions」；README 快速开始注释与版本行同步
- **测试**：新增 `TestUpdatePrompts` 4 例（下载 Y 恰好两次询问且驱动中间两步、下载 N 中间全跳过、无下载项改问命令更新、无可更新项仅 pull）；51 项全绿（1 skip）
- **验证**：驱动脚本真实跑 `run_standard.main()`（仅桩交互层、报告写临时副本，不动真实报告）→ 恰好 2 次询问（命令更新 + pull；本机 dbx 已最新故无下载询问）、调用序列 `auto_upgrade.py` → `pull_projects.main("all")`、exit 0
- PS 版自 v0.13.0 起冻结为参考实现（本机已移除该目录，仅留 py 版），不回移植
- VERSION 1.5.6 → 1.5.7

## 2026-10-11 — v1.5.6：外部仓库登记（[extra_repos]），两台机器目录差异可配置

- **需求**（用户）：办公电脑的 opencode-2 参考仓在 `E:\code\opencode2`（无连字符、E 盘），不在工作目录内，pull all 发现不了；目录位置需可配置
- **feature**：`machine.toml` 新增 `[extra_repos]`（键=仓库名，值=绝对路径）——`lib.py` 解析为 `EXTRA_REPOS`；`pull_projects.py` 的 `all` 模式把外部仓库追加到工作目录仓库之后（同名时以工作目录内为准，不重复拉取；同样受 `pull_all_exclude` 与自身排除约束）；显式点名（`python pull_projects.py opencode2`）也认登记的绝对路径
- **行为**：路径不存在（如家里机没有 E 盘目录）按既有 `NOT FOUND` 上报，不影响其他仓库；detached HEAD 外部仓库同样走 v1.5.5 的 tag 自动跟随（冒充外部路径实测 `OK (tag v2.0.26, up to date)`）
- **配置**：本机 `machine.toml` 加注释示例（家里机 opencode-2 在工作目录内自动发现，无需登记）；`machine.example.toml` 补说明；`config/` 为本机文件不入库，模板同步入库
- **测试**：新增 4 项 `TestExtraRepos`（解析、all 并入、点名解析、同名遮蔽）；修复测试 stub `pull_one` 泄漏污染后续用例；47 项全绿
- VERSION 1.5.5 → 1.5.6

## 2026-10-11 — v1.5.5：opencode-2 冻结 tag 参考仓接入 pull 自动跟随最新版本

- **背景**：`opencode-2` 是钉在 tag 的浅层参考克隆（`git clone --depth 1 --no-tags --branch v2.0.26 anomalyco/opencode`，detached HEAD）。上游无 `main`/`release-*` 分支，2.0 发布线只以 `v2.*` tag 存在且与 `dev` 线已分叉（compare：diverged，dev ahead 1597），"跟随 2.0 版本"的载体只能是 tag；此前 pull 对 detached HEAD 报 FAILED（撤快照后临时提交 9bc5465 曾改为 SKIP）
- **feature**：`pull_projects.py` 新增 `_follow_latest_tag`——detached HEAD 仓库不再 SKIP/FAILED，自动跟随：`describe --exact-match` 取当前 tag → 浅 fetch 拉取 `v2.*` 范围内全部 tag（`--prune-tags --prune`）→ 本地三段数字 semver 排序取最大 → 大于当前才 `checkout --detach`。已在最新版时输出 `OK (tag vX.Y.Z already latest)`，升级时输出 `OK (tag A -> B)`
- **边界**：非 tag 的 detached HEAD（罕见）仍 SKIP；`TAG_GLOB = "v2.*"` 覆盖未来 v2.1（数字比较，v2.0.10 > v2.0.9 不会字符串误排）；fetch/checkout 失败按 FAILED 上报不阻塞其他仓库
- **验证**： unittest 全绿；opencode-2 实测"已是最新"路径 OK；本地伪造 v2.0.25 后重跑，自动 `v2.0.25 -> v2.0.26` 并恢复干净工作区
- VERSION 1.5.4 → 1.5.5

## 2026-10-11 — v1.5.4：撤销 zip 快照方案，real-api-pricing 恢复浅层 git 克隆

- **用户决策**：放弃 zip 解压快照方案，real-api-pricing 恢复为 `git clone --depth 1` 浅层克隆；全部 12 个 GitHub 仓库统一用 pull（浅层 fetch + reset）更新
- **执行**：zip 快照目录移入回收站 → 全新浅层克隆（.git 38MB，HEAD 5262576 与快照一致）；`sync_real_api_pricing.py` 移入回收站；`.real_api_pricing_last_sync` 删除；`run_standard.py` 移除快照同步钩子；`.gitignore` 移除 stamp 条目
- **背景**：v1.5.1–v1.5.3 的快照方案及其产物（含两个本地提交 dc1debd/a624ca2）全部回退；12 仓库已在今日完成"改名 + 全新浅层克隆 + --no-tags"转换（详见会话记录），后续 pull 更新均走 `pull_projects.py`
- VERSION 1.5.3 → 1.5.4

## 2026-10-11 — v1.5.1：（已撤销）real-api-pricing 改 zip 快照同步——方案详见 v1.5.4 回退条目

## 2026-10-09 — v1.5.0：升级后归档安装包并清理旧包；进程检测容错解码

- **feature**：下载型项目升级成功后自动归档安装包。`lib.py` 新增 `ARCHIVE_DIRS`（读 `machine.toml` 的 `[archive_dirs]`，键名同 `install_dirs`）；`upgrade.py` 在 `invoke_upgrade_one` 版本校验通过后调用 `_archive_installer`——把安装包移到 `archive_dirs.<项目>` 目录，并把该目录下「同产品同格式」的旧包移入回收站。未配置 `archive_dirs` 的项目不归档：该键只存在于本机 `machine.toml`（被 `.gitignore` 排除、不入库），家里电脑读到空配置直接返回，行为与本功能加入前完全一致
- **实现**：旧包匹配式由新包名派生（`_archive_pattern`）——把首个点分版本号替换为 `*`，如 `DBX_0.6.37_x64-portable.zip` → `DBX_*_x64-portable.zip`（`x64` 不带点不会被误替换；包名无点分版本号则不清理）。归档目录是混放多类工具的共享目录（DbGate/Navicat/Toad/`sq-*.zip` 等），故只用窄匹配的**非递归** `glob`，且本次归档的新包按名排除。删除走回收站：`_recycle_delete` 用标准库 `ctypes` 调 `SHFileOperationW` + `FOF_ALLOWUNDO`（项目约定零第三方依赖），以「文件是否已不在」判定结果而不轻信返回码，非 Windows 平台跳过。钩子位于版本校验成功之后，`-WhatIf` 提前 return 不触发，升级失败也不归档（安装包留在下载目录便于重试）
- **fix**：`upgrade.py _process_running` 的 `subprocess.run(..., text=True)` 未指定 `errors`。tasklist 把「信息: 没有运行的任务匹配指定标准。」按本机代码页 **CP936** 写到 **stdout**，而本机 Python 以 **UTF-8** 解码 → 读线程 `UnicodeDecodeError` → **整段 stdout 丢失**。此前表现为升级 dbx 时控制台刷一段 Thread-1 traceback；进程未运行时结果碰巧正确，但映像名或输出一旦含非 ASCII 就会误判「未运行」，进而替换正在运行程序的文件。改为 `errors="replace"`（一行）：仅匹配 ASCII 映像名前缀，容错解码后中文提示变替换符、CSV 行不受影响
- **契约**：`_process_running` 签名与返回值语义不变；`UPGRADE_META` / `install_dirs` / `download_dir` / 报告格式均未动；`auto_download.py _probe_version` 存在同类潜在解码问题，本次按「不扩散」原则未改
- **文档**：README 第 3 行当前版本同步 1.5.0 并补归档说明；check_version_workflow.md「设计要点」新增「安装包归档」条目；`config/machine.example.toml` 补 `[archive_dirs]` 说明（注释态，本身不生效）；`upgrade.py -h` 的 What it does 第 5 点与 Rules 补归档语义
- **验证**：新增 `TestArchiveInstaller` 7 例（匹配式只替换点分版本号、`x64` 不被误替换；未配置时安装包原地不动且不删任何东西；其他项目不归档；新包入库且仅同命名规则旧包进回收站、无关 `sq-*.zip` 保留；同名重跑不误删新包；安装包缺失只告警不动归档目录；无版本号包名不清理）。回收站删除实测：在 `$Recycle.Bin` 中找到被删文件的原内容字节，确认可恢复而非永久删除。真实端到端：dbx 0.6.37 升级成功 → 新包归档至 `G:\SoftWare\数据库工具\` → 旧 0.6.35 进回收站 → `sq-0.54.1-windows-amd64.zip` 完好。修复复现与确认：修复前 `py -c "import upgrade; upgrade._process_running('DBX')"` 抛 Thread-1 `UnicodeDecodeError: 'utf-8' codec can't decode byte 0xd0`，修复后无异常且返回 `False`、`_process_running('python')`（正在运行）返回 `True`。unittest 43 项全绿（1 skip 为真实报告夹具缺省）

## 2026-10-06 — v1.4.0：opencode 进程检测改按数量阈值（豁免常驻后台 service）

- **feature**：`lib.py AUTO_UPGRADE` 新增可选键 `min_process_count`（跳过升级所需的最少同名进程数，缺省 1）。`AUTO_UPGRADE["opencode"]` 配 `2`——opencode 常年常驻一个后台 service 进程，此前检测到 1 个进程即判「用户在用」跳过升级；配 2 后仅 1 个进程不视为运行中、不阻塞升级，2 个及以上才跳过。其余四项（oh-my-pi/MiMo-Code/pi/codex）不配该键，阈值缺省 1，行为不变
- **实现**：`auto_upgrade.py` 把 `_process_running` 拆为 `_process_count(name) -> int`（Windows 沿用 tasklist `/NH /FO CSV /FI "IMAGENAME eq {name}.exe"` 与 `"{name}.exe"` 开头的小写行匹配，改为返回命中行数；POSIX 改 `pgrep -c -x name`，stdout 去 strip 后转 int，解析失败或异常按 0；tasklist 异常/超时按 0）与薄封装 `_process_running(name, min_count=1) -> bool`（`_process_count(name) >= min_count`，缺省 1 与旧布尔语义一致）。`invoke_auto_upgrade_one` 进程检测块改为逐个 process_name 取 `t.get("min_process_count", 1)`，`_process_count(pn)` 达到阈值则记入 running 并带实际进程数展示（如 `opencode×2`），跳过文案其余部分与命令序列/后置命令/版本校验分支零改动
- **契约**：`UPDATE_CMDS`（报告展示口径）与 `post_cmds` 机制均未动；`min_process_count` 只进执行层配置 `AUTO_UPGRADE`（仅 auto_upgrade.py 消费）；project_version.md 报告格式不变；PowerShell 版已冻结不回移植
- **文档**：README 第 3 行当前版本同步 1.4.0；check_version_workflow.md「命令更新」设计条目补阈值说明；`auto_upgrade.py -h` 的 What it does 第 2 点与 Rules 补 min_process_count 语义；`lib.py` AUTO_UPGRADE 注释块补键说明
- **验证**：新增 `TestProcessCount` 6 例（tasklist 两行 → count 2 且 min_count=2 True / min_count=3 False / 缺省 True；一行 → count 1 且 min_count=1 True / min_count=2 False；无命中行 → 0；tasklist 抛异常 → 0；集成：patch `_process_count` 返回 1 → opencode 走升级 OK 且仅执行 `opencode upgrade`，返回 2 → Skipped 且输出含 `opencode×2` 且未执行任何命令），unittest 36 项全绿；`python auto_upgrade.py -h` 退出码 0 且含 min_process_count 说明；`python -c "import lib; print(lib.AUTO_UPGRADE['opencode'])"` 显示 min_process_count。全程未执行真实 opencode upgrade、未杀任何进程

## 2026-10-06 — v1.3.0：pi 升级后自动执行 pi update --extensions

- **feature**：命令更新型项目支持「后置命令」。`lib.py AUTO_UPGRADE` 新增可选键 `post_cmds`（后置命令列表，主更新命令成功后按序执行，任一失败判该项 Failed；缺省无），`AUTO_UPGRADE["pi"]` 配 `["pi update --extensions"]`——实测 `pi update` 只会打印 "Extensions are skipped. Run pi update --extensions to update."，追加执行该命令 extensions 才真正更新。其余四项（oh-my-pi/opencode/MiMo-Code/codex）不配后置命令，行为不变
- **实现**：`auto_upgrade.py invoke_auto_upgrade_one` 把「主命令 + post_cmds」统一为命令序列，逐条按既有 shell 分派执行（bash → `[GIT_BASH_EXE, "-c", c]`；powershell → `["powershell.exe", "-NoProfile", "-Command", c]`），每条打印 `  执行: {c}（shell: {t['shell']}）`；主命令失败沿用旧文案 `  失败：更新命令退出码 {rc}` 直接 Failed，不执行后置命令；后置命令失败打印 `  失败：后置命令退出码 {rc}（{c}）` 判 Failed（pi 本体已更新但 extensions 未更新，重跑 auto_upgrade 因无落后项不会自愈，必须显式报 Failed 引人关注）；主命令与后置全部成功后版本校验逻辑原样保留，仍只校验主命令版本；进程跳过（Skipped）分支的手动命令提示拼上后置命令（pi 显示 `pi update && pi update --extensions`），无后置项目文案不变
- **契约**：`UPDATE_CMDS`（报告展示口径，同时被 get_releases.py / lib.compare_versions / auto_download.py 消费）只字未动；后置命令只进执行层配置 `AUTO_UPGRADE`（仅 auto_upgrade.py 消费）；project_version.md 报告格式不变；PowerShell 版已冻结不回移植
- **文档**：README 第 17 行 pi 更新提示列改为 `pi update`（+ 后置自动执行 `pi update --extensions`）、第 3 行当前版本更正 1.3.0；check_version_workflow.md「命令更新」设计条目补后置命令说明；`auto_upgrade.py -h` 的 What it does 第 3 点补 post_cmds 说明
- **验证**：新增 `TestPostCmds` 3 例（pi 两次调用按序为 `pi update`、`pi update --extensions`，均 rc=0 且版本匹配 → OK 且版本查询恰一次；后置命令 rc=1 → Failed 且未调用版本查询；codex 无 post_cmds 仅一次调用、执行/成功文案不变），unittest 30 项全绿；`python auto_upgrade.py -h` 退出码 0 且含 post_cmds 说明；`python -c "import lib; print(lib.AUTO_UPGRADE['pi'])"` 显示 post_cmds。全程未执行真实 `pi update`、未触碰网络

## 2026-10-05 — v1.2.0：pull_projects 支持多选项目

- **feature**：`python pull_projects.py <name>...` 支持空格分隔多个项目名（如 `python pull_projects.py dbx codex`），按序逐个更新、间隔 0.8s，Summary 汇总口径不变。此前多传的参数被静默忽略（`pull_projects.py a b c` 实际只更新 a）
- **实现**：`main()` 入参放宽为 `str | list`——str 按空格/逗号拆分为多个项目名（"all" 仅单独出现时走全量分支），list 原样使用；CLI 收集 `sys.argv[1:]` 整体传入。`run_standard.py` 既有调用（无参默认清单 / `"all"`）不受影响
- **兼容**：单项目名、`all`、无参默认清单三种原用法语义不变
- **验证**：新增 `TestPullProjectsMultiSelect` 4 例（list 多选 / str 单名兼容 / 空格逗号混拆保序 / `"all"` 分派且排除自身，不存在的项目名走 NOT FOUND 路径、`all` 分支打桩 pull_one 不触碰真实仓库），unittest 27 项全绿；CLI 冒烟——`-h` 显示新用法、`__no_such_a__ __no_such_b__` 两项均 NOT FOUND 且 Summary Failed: 2、真实多选 `opencode MiMo-Code` 双 OK + Summary OK: 2

## 2026-10-05 — v1.1.3：confirm 等待前清空键盘缓冲区（修残留键抢答直接出 N）

- **bug**：`confirm()` Windows 分支（msvcrt 路径）只在等待**结束后**清空键盘缓冲区，等待前不清。上一询问按 Y 后习惯性补按的回车、或子进程运行期间（auto_download.py 下载需数十秒）按下的任意键会残留到下一次 confirm 被立即消费——`\r` 与 `n` 同按 N 处理，表现为询问刚出现就直接出 N，用户来不及选择。实际触发：dbx v0.6.34 下载完成后 auto_download.py 内部「是否执行 upgrade.py 升级已下载的软件」询问被上一询问的回车抢答直接 N，升级未执行（dbx 停留 0.6.33.0）
- **修复**：`lib.py confirm()` 进入等待循环前先 `while msvcrt.kbhit(): msvcrt.getwch()` 清空一次键盘缓冲区；等待后的清空保留（防本次未消费键泄漏到下一询问）。语义：只认 prompt 显示后按下的键
- **验证**：新控制台窗口 + `WriteConsoleInputW`（CONIN$ 句柄，nLength=1）注入残留回车——修复后等满 2s 超时出 N（不再被抢答）；等待中 0.5s 注入 Y 于 0.5s 即读出 Y（清空不误伤正常交互）。两用例均过
- **PS 版同修**：`Wait-YNConfirm` 同构问题（`[Console]::KeyAvailable` 等待前不清），同法注入验证通过（case1 等满 10.11s 出 N，case2 延迟 Y 0.68s 读到）

## 2026-10-04 — v1.1.2：auto_download 补导入 UPDATE_CMDS（修 NameError 崩溃）

- **bug**：`auto_download.py` 引用 `UPDATE_CMDS` 但 import 行漏了它（自首提交 da318c8 就存在）。该引用在下载循环内对每个待下载项执行，任何带待下载项的运行都在下载前抛 NameError 崩溃（run_standard 容错仅 WARN）。此前未触发是因为 dbx（唯一文件下载型项目）一直没有更新，本次 dbx v0.6.32 首次走到该路径
- **修复**：import 行补 `UPDATE_CMDS`（lib.py 已定义）
- **验证**：`-h` 冒烟通过；`auto_download.py dbx` 实测下载 v0.6.32 成功（35.65 MB，SHA256 见 download_result.md）；unittest 23 项全绿
- PS 版无此 bug（dot-source lib.ps1，`$updateCmds` 全局可见），无需回移植

## 2026-10-02 — v1.1.1：pull_projects 加人读 Summary；get_releases 重试加强至 4 次

- **pull_projects.py 新增 Summary**（OK/Skipped/Failed，独立运行与被 run_standard 调用时都打印）——PS 版的总结原本是 `__JSON__` 行，py 版废弃该协议后一直缺人读汇总；run_standard 直接消费返回 dict，不受影响
- **get_releases._http_json 重试加强**：实测 3 次尝试（间隔 1/2s，共 3s）撑不过本机 SSL 抖动窗口（oh-my-pi 三连挂记 Cannot fetch），改为 4 次尝试、间隔 1/2/4s 指数递增（覆盖 7s），与 PS 版 v0.14.2 同步
- **验证**：unittest 全绿；pull all 真跑 12 项全 OK + Summary 正常
- 注：v1.1.0（enabled_projects，另一并行会话完成）的改动在时序上被并入首个仓库提交 da318c8，无独立提交点

## 2026-10-02 — v1.1.0：按机器启用部分追踪项目（enabled_projects），Linux/WSL 最小兼容

- **feature：enabled_projects**：`config/machine.toml` 新增 `enabled_projects`（项目名列表）。缺省或空列表 = 全部启用（向后兼容）；未知项目名 → stderr WARNING 并忽略；结果顺序跟随 `VERSION_PROJECTS` 原序。`lib.py` 用 `filter_enabled_projects()` 在加载 machine.toml 后一次性重算 `VERSION_PROJECTS` 与 `PULL_PROJECTS`（后者取原列表与启用清单交集），各脚本 from-import 自动继承；九张元数据映射保持全量（单项目显式查询依赖），被过滤项目的单查在 `run_standard.py` 合法名校验处报 Unknown 属预期行为
- **fix：Linux 兼容**：`lib.py _pid_alive` POSIX 分支改 `os.kill(pid, 0)`（ProcessLookupError → False、PermissionError → True、其他 OSError → False），锁文件不再恒判陈旧；`lib.py confirm` 的 msvcrt ImportError 回退改为 `select.select` 等待 stdin 行读（超时按 N，y/Y 开头为 Y，仍先 print Y/N）；`auto_upgrade.py _process_running` 增加 `pgrep -x` 分支（returncode 0 = 运行中）。三处均以 `sys.platform == "win32"` 分派，Windows 分支原样保留
- **测试**：`tests/test_all.py` 平台中性化（真实报告夹具改用 `CVW_REAL_REPORT` 环境变量覆盖，缺省按平台选择 `D:\code\project_version.md` / `/mnt/d/code/project_version.md`）；新增 `TestEnabledProjectsFilter` 6 例（缺省/空/子集顺序/未知项忽略/PULL 交集/显式入参）
- **fix：测试钉全量清单（WSL 回流）**：`TestCompareVersions` / `TestSuccessList` 的用例此前隐式消费模块级 `VERSION_PROJECTS`/`upgrade.VERSION_PROJECTS`（from-import 拷贝），在配置了 `enabled_projects` 的机器上该清单被过滤成子集，导致 `test_update_categories`（期望 `download_projects == ['dbx']`）与 `test_parse_success_section`（解析 dbx 成功节）失败。改为 setUp 把两个模块级清单钉为全量后再测，与既有 `TestEnabledProjectsFilter` 的隔离手法一致，用例不再依赖本机 machine.toml
- **验证**：WSL Python 3.14.4 `python3 -m unittest discover -s tests` 全绿；现网 machine.toml（无 `enabled_projects` 键）下 `lib.VERSION_PROJECTS` 仍为 6 项全量；WSL machine.toml（`enabled_projects = ['oh-my-pi', 'opencode']`）下过滤为 2 项且单测仍全绿

## 2026-10-02 — v1.0.2：本地超前不算待更新（AHEAD），两个更新询问按类别门控

- **需求**：① MiMo-Code 本地 0.1.15 超前于上游 v0.1.14 时不应提示 Need Update；② dbx 无可下载项时不弹 auto_download 询问；③ 固定映射——下载型（dbx）→ auto_download.py，命令更新型（其余 5 个）→ auto_upgrade.py
- **lib.py compare_versions**：新增 AHEAD 状态——规范化版本可解析且 local > github 时，状态记 AHEAD/Local ahead，不进 Update Suggestions、不计 Need Update；返回值新增 `download_projects`（有安装包的落后下载型）与 `command_projects`（落后命令型）两个分类清单
- **run_standard.py**：结尾询问改为按类别门控——`download_projects` 非空才问 auto_download，`command_projects` 非空才问 auto_upgrade；帮助文本同步
- **配套行为**：AHEAD 行不匹配 auto_download 的 UPDATE 行解析、也不匹配 auto_upgrade 的 UPDATE|WAIT 行解析，两脚本对 AHEAD 项目天然不动作（auto_upgrade 内部的超前排除逻辑保留为防御层）
- **验证**：unittest 17 项全过（新增 AHEAD 不算更新、落后项按类型归档两用例）；真实全量 run_standard——Need Update: 0、两个更新询问均未出现、仅剩 pull 询问，报告 MiMo 行为 `AHEAD / Local ahead`（Batch 136）

## 2026-10-02 — v1.0.1：get_local 输出顺序对齐 VERSION_PROJECTS

- **现象**：run_standard 的 Step 3（get_local）输出顺序为 dbx/codex/oh-my-pi/opencode/pi/MiMo-Code——旧实现先遍历 UPGRADE_TARGETS 再遍历 PATH_VERSION_CMDS（dict 定义序），与 Step 2（get_releases）及报告表格的 VERSION_PROJECTS 顺序不一致
- **修复**：get_local.py 改为统一按 VERSION_PROJECTS 遍历、逐项分派 exe 型 / PATH 命令型读取；输出顺序与 Step 2、报告表格完全一致（opencode/MiMo-Code/dbx/oh-my-pi/pi/codex）
- **验证**：全量顺序对齐；单项目过滤（pi/dbx）正常；unittest 15 项回归全过
- 注：PS 版（冻结）同源实现存在同样的顺序问题，不回改

## 2026-10-02 — v1.0.0：自 PowerShell 版 v0.13.0 平行迁移为 Python 版（行为对齐）

- **背景**：经用户确认的三项决策——① dbx 升级包改标准库流式下载（弃 IDM）；② PowerShell 版原目录（`..\check_version_workflow`）原样保留，本目录（`check_version_workflow_py`）为平行 Python 版；③ dbx 保持下载/替换链路不改命令更新。D:\code\.gitignore 已加 `!/check_version_workflow_py/` 白名单
- **技术选型**：Python ≥ 3.11 仅标准库（GitHub API 用 urllib、本机配置用 tomllib、进程检测用 tasklist、文件版本用 ctypes）；零第三方依赖，两台机无需 venv
- **模块**（与 PS 版 1:1 映射）：`lib.py`（九张元数据映射 + 比较/报告 + 锁文件 + confirm）、`check_github.py`、`get_releases.py`（releases/latest 与 tags 语义化两源）、`get_local.py`（exe 型 + PATH 命令型）、`run_standard.py`（编排/单项目/-pull/-y/三询问）、`auto_upgrade.py`（进程检测 + bash/powershell 执行）、`pull_projects.py`（脏区/未推送 SKIP + 浅拉取 reset）、`check_repos.py`/`check_shallow.py`、`auto_download.py`（流式下载替代 IDM：.part 暂存 + SHA256 + 3 次重试 + exe 探活）、`upgrade.py`（SHA256 复验/进程与文件锁检测/zip 解压覆盖/Keep 清单/FileVersionRaw 校验）
- **机制差异**：`__JSON__` stdout 协议废弃（改函数返回 dict）；Windows Global Mutex 改 TEMP 锁文件 + PID 陈旧检测；命令解析经 `_resolve_command` 展开 .cmd/.ps1 shim（subprocess 不解析 PATHEXT）；报告读写显式 UTF-8 无 BOM 且禁用 universal newline（CRLF 契约）
- **开发中修复**：① `read_text()` 默认 universal newline 会把报告 CRLF 转成 LF——统一 `_read_text_raw`（newline=''）读取；② 报告路径在子模块是 from-import 拷贝绑定，测试须 patch 各自模块属性而非 lib；③ GitHub API 偶发 SSL EOF 抖动（本机已知环境问题）加 3 次重试防御
- **验证**：unittest 15 项全过（normalize/比较三态/History 裁剪/落后与超前解析/版本分段比对/成功节解析，真实报告只读夹具）；真实冒烟——check_github、get_local 六项目、get_releases（tags 实取 v2.0.22）、run_standard 全量（Need Update 1 = MiMo 超前窗口）、**报告批次号跨语言无缝衔接（PS Batch 131 → py Batch 132）**、auto_upgrade 超前跳过、auto_download 无更新分支、pull dbx OK（工作区已干净）+ 临时脏仓库 SKIP 验证、upgrade 空场景、下载函数真实下载 SHA256 一致
- **未验项**：dbx 真实 UPDATE 时的完整下载→替换链路（当前无 UPDATE 行可触发，函数级已分测）；PS 版与 py 版并发互斥不互通（文档已注明不要并发）

## 附：PowerShell 版历史

PowerShell 版（原 `..\check_version_workflow`）变更记录见其 changelog.md（v0.1.0 → v0.13.0），该目录自 2026-10-02 起冻结为参考实现，不再演进；本机已移除该目录，仅保留本 py 版。
