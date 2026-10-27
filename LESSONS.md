# LESSONS — 错题本

项目过程中实际踩过的问题与解法。**给 AI 助手的约定**：

- **碰到任何报错、异常输出、命令失败、行为不符预期时，先查本文件**——很多坑已经踩过一次，别踩第二次。
- **解决了一个新问题，解决后必须追加记录到这里**（含：现象、根因、解法、日期）。重复踩坑 = 记录失败。
- 已验证过时的条目不要删——本机环境问题会复发（网络、代码页、路径），留着当指纹。

条目倒序排列（新的在上）。

---

## 2026-10-27 magpie 在 pull all 里永远 SKIP (unpushed commits)——浅克隆 + 上游 rebase 的孤儿提交

- **现象**：`pull_projects.py all` 中 13 个仓库 OK，唯独 magpie 恒 `SKIP (unpushed commits)`。该 SKIP 不自愈——每次 pull all 都跳过，magpie 从此永远停在旧提交。
- **根因**：magpie 是浅克隆（pull_projects 的 `--depth 1`）。本地 main 上有 `7499ebb`（"gateway: magpie goroutines answers ahead of the locks…"），author 是**上游维护者 yetone**——并非本地工作，而是上游 rebase/force-push 前短暂存在过的提交，被克隆捕获后成了孤儿（`git diff origin/main...HEAD` 报 `no merge base`）。pull_projects 的 unpushed-commits 保护（`rev-list --count origin/<branch>..HEAD` > 0 即 SKIP）如实触发——保护是对的，但它对「上游历史残影」无从分辨。
- **判定**：先验证内容归属再决定丢弃——`git grep -l <本地提交引入的符号> origin/main` 实测 `goroutinesRefused` / `dumpFirst` 全部存在于 origin/main 当前代码树 → 内容已在上游，丢弃无损失。
- **解法**：手动对齐一次：`git -C E:/code/magpie reset --hard origin/main`（reflog 保留 90 天可找回）。之后 ahead=0、工作区干净，下次 pull all 恢复 OK。
- **教训**：① unpushed-commits / dirty worktree 保护别绕过，但遇到**恒 SKIP** 先查 `git log -1 --format="%an"`——克隆仓库的「本地提交」可能不是你的工作，而是上游历史残影；② 对纯克隆用途的目录，孤儿提交的处置标准是「内容是否已在上游代码树」而非「提交本身」；③ 工作目录下其他活跃克隆（awesome-opencode、oh-my-opencode-slim 等）同样会出现此坑，修法通用。

## 2026-10-22 git fetch/pull 报 wincredman 无法持久化凭据——非交互环境偶发锁，凭据本体是好的

- **现象**：`git pull`/`git fetch` 连续失败：`fatal: Unable to persist credentials with the 'wincredman' credential store.` → `error: unable to read askpass response from 'C:\Program Files\coreutils\bin\false.exe'` → `fatal: could not read Username for 'https://github.com': terminal prompts disabled`。几分钟前同仓库 pull 还成功，配置（`credential.helper=manager`）未动。
- **根因**：GCM 访问 wincredman 偶发失败（瞬时锁或刷新竞态，未深究）；非交互环境（`GIT_TERMINAL_PROMPT=0`、`SSH_ASKPASS=false.exe`）把 GCM「交互索要凭据」的回退硬阻断——偶发抽风升级成硬失败。`cmdkey /list` 能看到 `git:https://github.com` 条目。
- **解法**（已验证）：先 `printf 'protocol=https\nhost=github.com\n\n' | git credential fill` 测凭据可读性——能吐出 username/password 说明存储正常，直接重试 fetch/pull 即成功（实测一次通过）。勿动 credential.helper 配置。
- **教训**：wincredman 报 persist 失败 ≠ 凭据坏了；先用 credential fill 分辨「存储真故障」与「瞬时抽风」，后者重试即可，别急着改配置。

## 2026-10-16 pull_projects 失败只报 exit 128，git 的真实原因被吞

- **现象**（家里机 `run_standard.py -Yes`）：7 个仓库全部 `FAILED (fetch, exit 128)`，看不出为什么；`claude update` 也报 `ECONNREFUSED`。想诊断都不知道从哪下手。
- **根因**：`pull_one` 里 `results[name]` **本来就存了** git 的 stderr 摘要（`' '.join(out.split())`），但 `print` 只打 `FAILED (fetch, exit {code})`——信息在返回值里，控制台看不到。同类还有 checkout/reset/except 三个分支。
- **解法**：加 `_brief(text, limit=220)`（压行 + 截断），4 处失败 print 都补上原因摘要。真实冒烟（remote 指向 `https://127.0.0.1:1/x.git`）：
  `FAILED (fetch, exit 128) - fatal: unable to access '...': Failed to connect to 127.0.0.1:1 after 2112 ms: Could not connect to server`
- **教训**：日志/控制台输出与返回值要同时给人看。失败路径尤其如此——`exit 128` 对 git 来说是个万能码，不附带 stderr 等于没报错。

## 2026-10-16 run_standard Ctrl+C 刷一大段 traceback

- **现象**（家里机）：`run_standard.py -Yes` 跑到 pull all 阶段按 Ctrl+C，冒出 `pull_projects.main → pull_one → _git → subprocess.run → threading → KeyboardInterrupt` 整条栈，最后还带 `raise SystemExit(main(...))`。
- **根因**：`main()` 没有捕获 `KeyboardInterrupt`，它从子调用一路冒到 `__main__`。
- **解法**：原 `main` 改名 `_run`，新增包装 `main`——`try: return _run(argv) except KeyboardInterrupt: print("已中断…"); return 130`。退出码 130 是 SIGINT 的 shell 惯例（128+2）。已验证：`raise SystemExit(main([]))` → 进程退出码 130，无 traceback。
- **注意**：Windows 下用 `subprocess.Popen` + `os.kill(pid, CTRL_C_EVENT)` 发 Ctrl+C **不可靠**（实测未送达子进程，子进程睡满超时正常退出）——真实信号冒烟做不了，靠单测 `test_ctrl_c_returns_130_without_traceback` + 退出码链路覆盖。要真验得手工在终端按 Ctrl+C。
- **同类参考**：同次家里机日志里 `claude update` 失败是 `ECONNREFUSED 35.190.46.17:443`（downloads.claude.ai，GCLB），与 git fetch 全挂是两个独立目标；而 `api.github.com` 同时是通的——**同一份日志内 API 通、git 不通，即可判定是分域名阻断而非全网断**。

## 2026-10-16 get_releases 崩在 IncompleteRead——重试与降级两处 except 都漏了它

- **现象**（家里机 `run_standard.py -Yes`，10-16）：前 3 个项目正常，取第 4 个 codex 时崩：
  `http.client.IncompleteRead: IncompleteRead(510420 bytes read, 51635 more expected)`
  整个流程退出，已取到的 3 个结果作废。
- **根因**：`http.client.IncompleteRead` 继承自 `HTTPException`，**不是** `OSError`/`URLError` 子类。`get_releases._http_json` 的 `except (HTTPError, URLError, TimeoutError, OSError)` 和 `main` 的降级 `except` 都没覆盖它 → 逃过 4 次重试，也逃过「该项目记 None 继续跑」的降级，直接冒到顶层。触发条件：响应体大且传输中断——codex 有 176 个 asset（现已 318），`AssetNames` 拼成的 JSON 约 560KB。
- **解法**：两处 except 都加 `HTTPException`（一个名字覆盖 IncompleteRead/BadStatusLine 等协议层异常）；`_http_json` 负责重试，`main` 负责重试耗尽后优雅降级。新增 `TestHttpJsonIncompleteRead` 3 例（IncompleteRead 用满 4 次重试、BadStatusLine 同样重试、main 记 None 不崩）。
- **教训**：`urlopen` 的异常分两层——`URLError`/`OSError`（连接层）与 `HTTPException`（协议层，如响应体读一半断掉）。写重试时两层都要覆盖，否则"偶发网络问题"会以 Traceback 形式出现在用户脸上。同类缺陷 `auto_download._stream_download` 的重试列表仍是 `(HTTPError, URLError, OSError)`，**待修**（下载路径同样会 IncompleteRead）。

## 2026-10-16 仓库状态会话间漂移：测试数 43→47→55 与"神秘提交"9b13a08

- **现象**：同一仓库测试数从 43 变 47 又变 55（均全绿）；某次拉取后 HEAD 多出一个自己没提交过的 `9b13a08`，一度怀疑测试动态生成或环境被改。
- **根因**：**同一仓库有另一会话在并行工作**（`git log -1 --format="%ci %an"` → `2026-10-12 13:30:58 whqtian`，`git show --stat` 见 README/VERSION/changelog/pull_projects.py 被改）。测试增量 = pull 进来的新测试（43→47）+ 本地另一会话提交的测试（47→55）。会话记忆里的"仓库现状"过期了。
- **解法**（三步定位）：`git reflog` 还原 commit→pull→commit 时间线 → `git log --oneline -2 -- tests/test_all.py` 找测试文件被哪个提交改过 → `grep -c "def test_" tests/test_all.py` 与实际运行数对齐。
- **教训**：报告测试数量或版本状态前，先确认 HEAD 与 reflog；不要把环境漂移当成自己引入的 bug。

## 2026-10-16 edit hashline 工具三种错法（两次硬报错 + 两次静默损坏）

- **现象**（4 次事件，均在 10-15/16 写文档时）：
  - `input must begin with "[PATH#HASH]" on the first non-blank line for anchored edits`——把 `old_string/new_string` 风格的内容直接塞 input；
  - ``line 4: `-` rows are not valid … For Markdown bullets or other literal `-` lines, prefix the literal row with `+`: `+- item` ``——PUT 体里裸 `-` 行被当成 CUT 指令；
  - `PUT 106.=106` 写「错题本」节时**静默吞掉**该行原有的「注意」节首条（`D:\code` 旧路径条目）；
  - `PUT 15.=15` 下写 `-旧标题`+`+新标题`，harness 只保留 `+` 行（`only +new rows were kept`）→ 旧标题没被替换，13 行与 15 行标题重复，且 `PUT >32` 的 bullet 插进了错误的 section。
- **根因**：edit 对已存在文件只接受 haseline patch（`[PATH#TAG]` + PUT/CUT ops）；`PUT N.=N` 是**替换**该行（替换体不含原内容 = 删除）；**没有 diff 语法**（`-旧/+新` 里的 `-` 行被直接丢弃）；同一 edit 内多个 op 的行号都基于编辑前快照，前面的 PUT 会让后面的 `>N` 指向漂移后的位置。
- **解法**（均已验证）：用 `[PATH#TAG]` 锚头；字面 `-` 行写 `+-`；覆盖型 PUT 必须把原行一并写进替换体，**插入优先用 `PUT >N`**（不占行号、不会吞内容）；每次 PUT 后立即窄范围 read 回读目标区段；错位后用 `CUT 坏行` + `PUT >正确行` 组合修正（本次 `CUT 13` + `PUT 22.` + `CUT 33` 修好 LESSONS.md）。
- **教训**：edit 之后必须回读验证，静默损坏比硬报错更危险（硬报错至少拦得住）。

## 2026-10-15 Windows 目录被占用，Restart Manager/handle/Get-Process 全部查不到

- **现象**：移动 `E:\code\check_version_workflow` 失败——`FAILED: The process cannot access the file because it is being used by another process.`。Restart Manager 脚本扫 288 个文件「未发现锁定进程」；`Get-Process | ? Path` 匹配无结果；句柄层干净但目录仍锁着。
- **根因**：目录锁来自**进程的 CWD**（当前工作目录）。Restart Manager 只报文件句柄锁，不覆盖 CWD 持有；`Get-Process` 只匹配 exe 镜像路径。真实持有者是 7 个已退出 omp 实例遗留的**孤儿 MCP 进程**（bun/cmd/node，父进程已不在，`npx mcp-dm8-server`、`bing-cn-mcp-enhanced` 等）。
- **解法**（已验证）：PEB 读 cwd（`NtQueryInformationProcess` 脚本）枚举「成功读取 cwd 的进程数: 198」→ 命中 7 个 cwd 在目标目录的进程 → `wmic` 顺 `ParentProcessId` 溯源确认是孤儿 → `Stop-Process -Force` → 复检清空 → `MOVED OK`。
- **占目录排查顺序**：`wmic process where "CommandLine like '%<关键词>%'"` → PEB cwd 枚举 → 父进程溯源 → 杀掉后复检再操作。
- **附带**：`Get-CimInstance` 在本机 pwsh 7 上直接崩（`The type initializer for 'Microsoft.Management.Infrastructure.Native.ApplicationMethods' threw an exception`），用 `wmic` 替代。

## 2026-10-09 Git Bash 双引号内 `$R`/`$I` 被 shell 展开，回收站验证连续假阴性

- **现象**：验证归档删除是否进了回收站，`py -c "...p.name.startswith('$R')..."` 两轮都报「回收站中找到原内容: 未找到」——但直接列目录明明看到 `$R088T8O.zip` 在。
- **根因**：`$Recycle.Bin`、`$R…`、`$I…` 这类回收站文件名天然撞 shell 变量语法。Git Bash 先展开一层，`py -c "..."` 双引号内 `\$R` 的转义到 Python 时已失效，`startswith('$R')` 实际匹配空串前缀 → 永远"未找到"。附带踩到枚举 `C:\$Recycle.Bin\S-1-5-18` 报 `PermissionError: [WinError 5] 拒绝访问`（SYSTEM 目录），以及自己的 SID 过滤规则把用户 SID `S-1-5-21-…` 误当 `S-1-5-20` 前缀挡掉。
- **解法**（已验证）：改用带引号定界符的 heredoc `py - <<'PYEOF'`（单引号定界符阻止一切展开）→ 「回收站中命中: ['$RTWC8VT.zip'] 结论: 回收站删除验证通过」。枚举回收站只进本机用户 SID 子目录。
- **教训**：凡是字符串里带 `$`（尤其 `$R`/`$I`/`$Recycle.Bin`）的 Python 验证脚本，一律 heredoc 单引号定界，别用 `py -c "..."`。注意方向：失败的是 `py -c`，heredoc 是解法不是坑。

## 2026-10-15 git push 连续失败，但浏览器能打开 GitHub（代理 / TUN 模式）

- **现象**：`git push` 连续多次失败，报错依次 `Empty reply from server` / `Recv failure: Connection was reset` / `Failed to connect to github.com:443` / `schannel: failed to receive handshake, SSL/TLS connection failed`；用户浏览器能正常访问 GitHub。commit 安全留在本地。
- **根因**：git 直连 443 被间歇阻断（ping 通不代表 HTTPS 通——ICMP 不走 443）。浏览器能访问是因为走了代理；git 默认不走。系统代理注册表 `ProxyServer=127.0.0.1:7890` 但 `ProxyEnable=0`（关闭状态的残留值，勿被骗）；实际代理是 v2rayN（`xray.exe` 监听 `127.0.0.1:10808`，socks5 混合端口）。**代理链路本身也会握手超时**（schannel），不是万能兜底。
- **诊断顺序**：`git push` 失败 → `ping github.com`（通也不能排除 443 被阻断）→ `netstat -ano | grep LISTEN` + `tasklist` 找本地代理端口 → `curl -x socks5h://127.0.0.1:10808 -sI https://github.com` 验证通 → 走代理推送。
- **解法**（两种模式，均已验证）：
  - socks 代理模式：`git -c http.proxy=socks5h://127.0.0.1:10808 -c https.proxy=socks5h://127.0.0.1:10808 push origin master`（一次性 `-c`，勿写 `git config --global`，勿设环境变量——已验证无残留）
  - **TUN 模式**（用户后来切换，2026-10-15 下午验证）：git **直连即可**，不带任何代理参数，`curl -sI https://github.com` 直连 200。判断顺序：先直连 push → 失败再 socks5h 参数 → 再怀疑网络。代理端口和模式是用户侧可变状态，动手前问一句或用 curl 探测，不要假设。

## 2026-10-09 tasklist 输出解码异常，Thread-1 UnicodeDecodeError 吞掉 stdout

- **现象**：升级 dbx 时控制台刷 `Exception in thread Thread-1 (_readerthread): UnicodeDecodeError: 'utf-8' codec can't decode byte 0xd0`；进程检测结果碰巧正确但输出整体丢失。
- **根因**：`tasklist` 把「信息: 没有运行的任务匹配指定标准。」按本机代码页 **CP936** 写到 **stdout**（不是 stderr），而 `subprocess.run(..., text=True)` 用 UTF-8 解码 → 读线程解码崩 → 整段 stdout 丢失。进程未运行时结果碰巧正确（返回 False），但输出一旦含非 ASCII（如中文映像名）就会误判「未运行」→ 替换正在运行程序的文件。
- **解法**：`subprocess.run([...], capture_output=True, text=True, errors="replace", timeout=15)`——只匹配 ASCII 映像名前缀，容错解码后中文提示变替换符、CSV 行不受影响（upgrade.py `_process_running`；auto_upgrade.py `_process_count` 同模式）。
- **教训**：Windows 上凡是 `text=True` 读外部命令输出，都问一句「输出是否可能非 UTF-8」。

## 2026-10-08 在伞目录 E:/code 里执行 git pull，把子项目文件污染进伞仓库

- **现象**：在 `E:/code/check_version_workflow_py`（当时是空目录）跑 `git pull`，git 向上找到 `E:/code/.git`（伞仓库）执行，产生 `fatal: refusing to merge unrelated histories` 与两个文件 `CONFLICT (add/add)`，差点把 GitHub 上 py 项目的内容合并进伞仓库根目录。`read E:/code/check_version_workflow_py/.gitignore` 报 not found，但 git 说它有冲突——当时误猜「路径大小写问题」，实为 cwd 与仓库根坐标系混淆（冲突文件路径全带 `../` 前缀，落在伞仓库根，空子目录里 read not found 是正确行为）。
- **根因**：`E:/code` 是伞仓库（.gitignore 用 `*/` 忽略子目录，只追踪 4 个管理文件），其下各项目是独立 git 仓库。git 从 cwd 向上查找 `.git`，在子项目目录里执行 git 命令未必操作的是子项目自己的仓库（空目录尤其危险）。合并暂存期间子目录里会短暂出现 `../` 路径的文件，`merge --abort` 后消失。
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
