# LESSONS — 错题本

项目过程中实际踩过的问题与解法。**给 AI 助手的约定**：

- **碰到任何报错、异常输出、命令失败、行为不符预期时，先查本文件**——很多坑已经踩过一次，别踩第二次。
- **解决了一个新问题，解决后必须追加记录到这里**（含：现象、根因、解法、日期）。重复踩坑 = 记录失败。
- 已验证过时的条目不要删——本机环境问题会复发（网络、代码页、路径），留着当指纹。

条目倒序排列（新的在上）。

---


## 2026-10-15 git push 连续失败，但浏览器能打开 GitHub（代理 / TUN 模式）
- **根因**：git 直连 443 被间歇阻断（ping 通不代表 HTTPS 通——ICMP 不走 443）。浏览器能访问是因为走了代理；git 默认不走。系统代理注册表 `ProxyServer=127.0.0.1:7890` 但 `ProxyEnable=0`（关闭状态的残留值，勿被骗）；实际代理是 v2rayN（`xray.exe` 监听 `127.0.0.1:10808`，socks5 混合端口）。
- **诊断顺序**：`git push` 失败 → `ping github.com`（通也不能排除 443 被阻断）→ `netstat -ano | grep LISTEN` + `tasklist` 找本地代理端口 → `curl -x socks5h://127.0.0.1:10808 -sI https://github.com` 验证通 → 走代理推送。
- **解法**（用户明确：临时性，仅本次，禁止持久化）：
  ```bash
  git -c http.proxy=socks5h://127.0.0.1:10808 -c https.proxy=socks5h://127.0.0.1:10808 push origin master
  ```
- **TUN 模式（2026-10-15 下午验证）**：用户把 v2rayN 切到 TUN（虚拟网卡接管全流量）后，git **直连即可**，不带任何 `-c` 代理参数；`curl -sI https://github.com` 直连返回 200。两种模式的判断：先试直连 push，失败再试 socks5h 代理参数，最后才怀疑网络本身。代理端口（10808）和模式（TUN/系统代理）是用户侧可变状态，动手前可问一句或用 curl 探测，不要假设。

## 2026-10-09 tasklist 输出解码异常，Thread-1 UnicodeDecodeError 吞掉 stdout

- **现象**：升级 dbx 时控制台刷 `Exception in thread Thread-1 (_readerthread): UnicodeDecodeError: 'utf-8' codec can't decode byte 0xd0`；进程检测结果碰巧正确但输出整体丢失。
- **根因**：`tasklist` 把「信息: 没有运行的任务匹配指定标准。」按本机代码页 **CP936** 写到 **stdout**（不是 stderr），而 `subprocess.run(..., text=True)` 用 UTF-8 解码 → 读线程解码崩 → 整段 stdout 丢失。进程未运行时结果碰巧正确（返回 False），但输出一旦含非 ASCII（如中文映像名）就会误判「未运行」→ 替换正在运行程序的文件。
- **解法**：`subprocess.run([...], capture_output=True, text=True, errors="replace", timeout=15)`——只匹配 ASCII 映像名前缀，容错解码后中文提示变替换符、CSV 行不受影响（upgrade.py `_process_running`；auto_upgrade.py `_process_count` 同模式）。
- **教训**：Windows 上凡是 `text=True` 读外部命令输出，都问一句「输出是否可能非 UTF-8」。

## 2026-10-08 在伞目录 E:/code 里执行 git pull，把子项目文件污染进伞仓库

- **现象**：在 `E:/code/check_version_workflow_py`（当时是空目录）跑 `git pull`，git 向上找到 `E:/code/.git`（伞仓库）执行，产生与远程仓库的 add/add 合并冲突，差点把 GitHub 上 py 项目的内容合并进伞仓库根目录。
- **根因**：`E:/code` 是伞仓库（.gitignore 用 `*/` 忽略子目录，只追踪 4 个管理文件），其下各项目是独立 git 仓库。git 从 cwd 向上查找 `.git`，在子项目目录里执行 git 命令未必操作的是子项目自己的仓库（空目录尤其危险）。
- **解法**：子项目 git 操作一律显式定位：`git -C E:/code/check_version_workflow_py <命令>`，或先 `git rev-parse --show-toplevel` 确认仓库根。往空目录 clone 前先确认目录真为空、且不是伞仓库的工作范围。
- **教训**：任何 git 操作前先 `git rev-parse --show-toplevel` 确认落点；`pull_projects.py` v1.5.9 的入口仓库根校验即来自此教训。

## 2026-10-08 machine.example.toml 键序错误——TOML 表头后的裸键静默归入该表

- **现象**：照抄 `machine.example.toml` 模板配置后，`pull_all_exclude` 键不生效，pull all 未按预期排除。
- **根因**：模板把 `pull_all_exclude = []` 写在 `[install_dirs]` 表头之后——TOML 语义下裸键归入最近的表，实际解析为 `install_dirs.pull_all_exclude`，顶层键读不到，静默回退缺省值 `[]`。无任何报错。
- **解法**：模板键序已修正（全部顶层键在首个表头之前，这个布局本身就是修复）；`bbe9714`。写 machine.toml 时同样遵守：顶层键在最前，表段放最后。
- **教训**：TOML 配置"不生效但无报错"，先查键是否落在错误的表里。README「本机配置」示例片段键序仍有此错误（AGENTS.md「注意」已标注），以 example.toml 为准。

## 2026-10 测试在部分机器上挂——from-import 快照 + 本机配置污染

- **现象**：`TestCompareVersions` / `TestSuccessList` 等用例在某台机器（配置了 enabled_projects）上失败，另一台全绿。
- **根因**：脚本 `from lib import VERSION_PROJECTS` 是导入时快照，而 `lib.py:92` 在模块导入时就按本机 machine.toml 的 enabled_projects 过滤了清单——测试隐式消费的清单随机器配置变化。
- **解法**：涉及清单的用例在 setUp 把模块级清单**钉为** tests 顶部硬编码的 `FULL_VERSION_PROJECTS` / `FULL_PULL_PROJECTS`（与 lib.py 全量登记同步维护）；patch 报告路径同理，必须 patch 各脚本模块属性（`upgrade.RESULT_PATH`），patch `lib.*` 无效。
- **教训**：给共享常量写测试，先问「这个值在本机会不会不一样」；改 lib.py 全量清单时必须同步测试常量（AGENTS.md 核对单已含）。
