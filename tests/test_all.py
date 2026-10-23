# tests/test_all.py - Python 版单元测试（python -m unittest discover -s tests -v）
# 报告解析测试使用真实 project_version.md 做只读夹具 + 临时文件，不污染真实报告。

import io
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import get_releases  # noqa: E402
import lib  # noqa: E402
import auto_upgrade  # noqa: E402
import pull_projects  # noqa: E402
import run_standard  # noqa: E402
import upgrade  # noqa: E402
from lib import compare_versions, normalize_version, read_existing_history, write_history  # noqa: E402

# 真实报告只读夹具：环境变量 CVW_REAL_REPORT 可覆盖（Windows = D:\code\project_version.md，
# Linux/WSL = /mnt/d/code/project_version.md）；不存在时相关用例自动 skip
REAL_REPORT = Path(os.environ.get(
    "CVW_REAL_REPORT", r"D:\code\project_version.md" if sys.platform == "win32"
    else "/mnt/d/code/project_version.md"))


# 全量登记清单（硬编码，不依赖本机 machine.toml 是否配置 enabled_projects）：
# 各用例 setUp 把它钉到模块级 VERSION_PROJECTS 上，保证用例与机器配置无关
FULL_VERSION_PROJECTS = ["opencode", "MiMo-Code", "dbx", "oh-my-pi", "pi", "codex", "claudecode"]
FULL_PULL_PROJECTS = ["opencode", "MiMo-Code", "dbx", "oh-my-pi", "pi"]


class TestNormalizeVersion(unittest.TestCase):
    def test_prefixes(self):
        self.assertEqual(normalize_version("v18.4.10"), "18.4.10")
        # PS 行为：剥 rust-v 后再剥尾部 .0 → 0.160（codex 双侧同样规范化后比较）
        self.assertEqual(normalize_version("rust-v0.160.0"), "0.160")
        self.assertEqual(normalize_version("desktop-1.2.3"), "1.2.3")
        self.assertEqual(normalize_version("1.18.34"), "1.18.34")

    def test_trailing_zeros(self):
        self.assertEqual(normalize_version("v0.6.30.0"), "0.6.30")
        self.assertEqual(normalize_version("v1.0.0"), "1")


class TestCompareVersions(unittest.TestCase):
    GH = {"repos": {
        "oh-my-pi": {"Tag": "v18.4.10", "AssetCount": 12, "AssetNames": "omp-windows-x64.exe"},
        "opencode": {"Tag": "v2.0.22", "AssetCount": 0, "AssetNames": ""},
        "dbx": {"Tag": "v0.6.30", "AssetCount": 33,
                "AssetNames": "DBX_0.6.30_x64-portable.zip"},
        "pi": {"Tag": "v1.0.0", "AssetCount": 10, "AssetNames": "pi-windows-x64.zip"},
    }}

    def setUp(self):
        # 本机 machine.toml 可能配置 enabled_projects 使 lib.VERSION_PROJECTS 变成子集，
        # 钉为全量清单后此用例才与机器配置无关（同 TestEnabledProjectsFilter）
        self._v = lib.VERSION_PROJECTS
        lib.VERSION_PROJECTS = list(FULL_VERSION_PROJECTS)

    def tearDown(self):
        lib.VERSION_PROJECTS = self._v

    def test_ok_when_equal(self):
        local = {"versions": {"oh-my-pi": "18.4.10"}}
        r = compare_versions(self.GH, local, "oh-my-pi")
        self.assertIn("| OK |", r["table_rows"][0])
        self.assertIn("| No change |", r["table_rows"][0])
        self.assertEqual(r["update_tips"], [])

    def test_command_update_tip_when_behind(self):
        local = {"versions": {"oh-my-pi": "18.4.9"}}
        r = compare_versions(self.GH, local, "oh-my-pi")
        # 空 AssetNames 的 wait 状态与命令提示
        self.assertIn("| WAIT |", r["table_rows"][0])
        self.assertIn("Run `omp update` to update", r["update_tips"][0])
        self.assertNotIn("Download", r["update_tips"][0])
        self.assertIn("| omp update |", r["history_rows"][0])

    def test_empty_assetnames_not_mismatch_as_update(self):
        # 空 AssetNames split 出空元素不得与空 expected 恒等而误标 UPDATE
        local = {"versions": {"opencode": "2.0.21"}}
        r = compare_versions(self.GH, local, "opencode")
        self.assertIn("| WAIT |", r["table_rows"][0])

    def test_download_url_for_file_project(self):
        local = {"versions": {"dbx": "0.6.29.0"}}  # 0.6.30.0 规范化后 0.6.30 ≠ 0.6.29.0→0.6.29
        r = compare_versions(self.GH, local, "dbx")
        self.assertIn("| UPDATE |", r["table_rows"][0])
        self.assertIn("releases/download/v0.6.30/DBX_0.6.30_x64-portable.zip", r["update_tips"][0])

    def test_cannot_fetch(self):
        r = compare_versions({"repos": {"pi": None}}, {"versions": {"pi": "1.0.0"}}, "pi")
        self.assertIn("| Cannot fetch |", r["table_rows"][0])
        self.assertIn("| WARNING |", r["table_rows"][0])

    def test_local_ahead_not_update(self):
        # 本地超前于上游发版窗口（mimo 0.1.15 > v0.1.14）→ AHEAD，不算待更新、不进提示
        gh = {"repos": {"MiMo-Code": {"Tag": "v0.1.14", "AssetCount": 12,
                                      "AssetNames": "mimocode-windows-x64.zip"}}}
        r = compare_versions(gh, {"versions": {"MiMo-Code": "0.1.15"}}, "MiMo-Code")
        self.assertIn("| AHEAD |", r["table_rows"][0])
        self.assertIn("| Local ahead |", r["table_rows"][0])
        self.assertEqual(r["update_tips"], [])
        self.assertEqual(r["command_projects"], [])
        self.assertEqual(r["download_projects"], [])

    def test_update_categories(self):
        # 落后项按类型归档：命令型（oh-my-pi）→ command_projects；下载型（dbx）→ download_projects
        local = {"versions": {"oh-my-pi": "18.4.9", "dbx": "0.6.29.0"}}
        r = compare_versions(self.GH, local)
        self.assertEqual(r["command_projects"], ["oh-my-pi"])
        self.assertEqual(r["download_projects"], ["dbx"])


class TestEnabledProjectsFilter(unittest.TestCase):
    # 全量清单（来自共享常量，不依赖 machine.toml 是否配置 enabled_projects）
    FULL_VERSION = FULL_VERSION_PROJECTS
    FULL_PULL = FULL_PULL_PROJECTS

    def setUp(self):
        # 把 lib 模块级清单钉为全量，测试过滤函数本身而非本机配置
        self._v, self._p = lib.VERSION_PROJECTS, lib.PULL_PROJECTS
        lib.VERSION_PROJECTS, lib.PULL_PROJECTS = list(self.FULL_VERSION), list(self.FULL_PULL)

    def tearDown(self):
        lib.VERSION_PROJECTS, lib.PULL_PROJECTS = self._v, self._p

    def test_absent_key_keeps_all(self):
        # 缺省（None）与空列表都 = 全部启用，向后兼容
        v, p = lib.filter_enabled_projects(None)
        self.assertEqual(v, self.FULL_VERSION)
        self.assertEqual(p, self.FULL_PULL)

    def test_empty_list_keeps_all(self):
        v, p = lib.filter_enabled_projects([])
        self.assertEqual(v, self.FULL_VERSION)
        self.assertEqual(p, self.FULL_PULL)

    def test_subset_keeps_original_order(self):
        # 配置顺序无关，结果跟随 VERSION_PROJECTS 原序
        v, p = lib.filter_enabled_projects(["codex", "dbx", "pi"])
        self.assertEqual(v, ["dbx", "pi", "codex"])
        self.assertEqual(p, ["dbx", "pi"])

    def test_unknown_names_ignored(self):
        v, p = lib.filter_enabled_projects(["nope", "dbx", "opencode"])
        self.assertEqual(v, ["opencode", "dbx"])
        self.assertEqual(p, ["opencode", "dbx"])

    def test_pull_projects_intersection(self):
        # codex 只在 VERSION_PROJECTS 中 → PULL 清单不含
        v, p = lib.filter_enabled_projects(["codex", "opencode"])
        self.assertEqual(v, ["opencode", "codex"])
        self.assertEqual(p, ["opencode"])

    def test_explicit_lists_respected(self):
        v, p = lib.filter_enabled_projects(["pi"],
                                           version_projects=["pi", "codex"],
                                           pull_projects=["pi", "codex"])
        self.assertEqual(v, ["pi"])
        self.assertEqual(p, ["pi"])


class TestHistory(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.report = self.tmp / "project_version.md"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _seed_report(self, batches):
        head = ("# Project Version Tracking Results\r\n\r\n"
                "> Generated by GitHub Project Version Workflow.\r\n\r\n---\r\n\r\n"
                "## Version Comparison\r\n\r\n"
                "| Project | GitHub Latest | Local | Status | Assets | Installer File | Change |\r\n"
                "|---|---|---|---|---|---|---|\r\n"
                "| pi | v1.0.0 | 1.0.0 | OK | 10 |  | No change |\r\n\r\n---\r\n\r\n## History\r\n\r\n")
        # History 结构：最新批次在前（write_history 把新批追加到最前）
        parts = []
        for n, note in batches:
            parts.append(f"### 2026-10-02 10:00:{n:02d} (Batch {n})\r\n\r\n"
                         "| Project | GitHub Version | Local Version | Notes |\r\n"
                         "|---|---|---|---|\r\n"
                         f"| pi | v1.0.0 | 1.0.0 | {note} |")
        self.report.write_text(head + "\r\n\r\n".join(parts), encoding="utf-8", newline="")

    def test_read_existing(self):
        self._seed_report([(123, "No change"), (122, "ok update"), (121, "x")])
        old, last = read_existing_history(self.report)
        self.assertEqual(last, 123)
        self.assertIn("(Batch 122)", old)
        self.assertIn("(Batch 123)", old)
        self.assertNotIn("(Batch 121)", old)  # 只保留 2 个旧批

    def test_write_and_trim(self):
        # 模拟真实流程:run_standard 先把 build_report 正文（无 History）覆盖报告，
        # 再 write_history 追加（新批 + 旧 2 批，裁剪后共 3 批）
        self._seed_report([(122, "b"), (121, "c"), (120, "a")])
        old, last = read_existing_history(self.report)
        self.assertEqual((old.count("(Batch"), last), (2, 122))
        fresh = ("# Project Version Tracking Results\r\n\r\n---\r\n\r\n"
                 "## Version Comparison\r\n\r\n"
                 "| Project | GitHub Latest | Local | Status | Assets | Installer File | Change |\r\n"
                 "|---|---|---|---|---|---|---|\r\n"
                 "| pi | v1.0.0 | 1.0.0 | OK | 10 |  | No change |\r\n")
        self.report.write_text(fresh, encoding="utf-8", newline="")
        rows = [lib.table_row(["pi", "v1.0.0", "1.0.0", "No change"])]
        write_history(self.report, old, last + 1, "2026-10-02 12:00:00", rows)
        content = open(self.report, encoding="utf-8", newline="").read()
        self.assertEqual(content.count("## History"), 1)  # 不叠加旧 History 节
        for kept in ("121", "122", "123"):
            self.assertIn(f"(Batch {kept})", content)
        self.assertNotIn("(Batch 120)", content)
        self.assertIn("\r\n", content)  # CRLF 契约保持

    def test_real_report_readonly_fixture(self):
        """真实报告（若有）可被解析且批次号连续可续。"""
        if not REAL_REPORT.exists():
            self.skipTest("真实报告不存在")
        old, last = read_existing_history(REAL_REPORT)
        self.assertGreater(last, 0)
        self.assertIn("(Batch", old)


class TestAutoUpgradeList(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self._orig = auto_upgrade.REPORT_PATH

    def tearDown(self):
        auto_upgrade.REPORT_PATH = self._orig
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _set_report(self, table_body: str):
        # patch auto_upgrade 模块的绑定（from-import 拷贝，patch lib 无效）
        auto_upgrade.REPORT_PATH = self.tmp / "project_version.md"
        auto_upgrade.REPORT_PATH.write_text(
            "| Project | GitHub Latest | Local | Status | Assets | Installer File | Change |\r\n"
            "|---|---|---|---|---|---|---|\r\n" + table_body, encoding="utf-8", newline="")

    def test_behind_included(self):
        self._set_report("| oh-my-pi | v18.4.10 | 18.4.9 | WAIT | 12 |  | No installer |\r\n")
        items = auto_upgrade.get_auto_upgrade_list("oh-my-pi")
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["tag"], "v18.4.10")

    def test_local_ahead_excluded(self):
        self._set_report("| MiMo-Code | v0.1.14 | 0.1.15 | WAIT | 12 |  | No installer |\r\n")
        self.assertEqual(auto_upgrade.get_auto_upgrade_list("MiMo-Code"), [])

    def test_equal_excluded(self):
        self._set_report("| codex | rust-v0.160.0 | 0.160.0 | OK | 176 |  | No change |\r\n")
        self.assertEqual(auto_upgrade.get_auto_upgrade_list("codex"), [])


class TestPostCmds(unittest.TestCase):
    """invoke_auto_upgrade_one 命令序列：主命令（UPDATE_CMDS）+ 后置命令（AUTO_UPGRADE.post_cmds）。
    全部打桩（subprocess/版本查询/进程检测），不执行真实更新命令、不读写真实报告。"""

    def setUp(self):
        # from-import 拷贝：须 patch auto_upgrade 模块自身的绑定
        self._orig_run = auto_upgrade.subprocess.run
        self._orig_version = auto_upgrade.path_command_version
        self._orig_proc = auto_upgrade._process_count
        self.calls = []        # subprocess 收到的 argv（断言 argv[-1] = 命令原文）
        self.version_calls = 0
        self.rcs = []          # 按调用顺序预设退出码，缺省 0
        self.after = ""        # path_command_version 假返回值（升级后本地版本）

        def fake_run(argv, *a, **kw):
            self.calls.append(argv)
            return SimpleNamespace(returncode=self.rcs.pop(0) if self.rcs else 0)

        def fake_version(cmd):
            self.version_calls += 1
            return self.after

        auto_upgrade.subprocess.run = fake_run
        auto_upgrade.path_command_version = fake_version
        auto_upgrade._process_count = lambda name: 0

    def tearDown(self):
        auto_upgrade.subprocess.run = self._orig_run
        auto_upgrade.path_command_version = self._orig_version
        auto_upgrade._process_count = self._orig_proc

    def test_pi_post_cmd_runs_after_main(self):
        # pi 配了 post_cmds：pi update 成功后再追加 pi update --extensions；版本查询恰一次
        self.after = "1.2.0"
        r = auto_upgrade.invoke_auto_upgrade_one(
            {"project": "pi", "tag": "v1.2.0", "local": "1.1.0"})
        self.assertEqual(r, "OK")
        self.assertEqual([c[-1] for c in self.calls],
                         ["pi update", "pi update --extensions"])
        self.assertEqual(self.version_calls, 1)

    def test_pi_post_cmd_failure_marks_failed(self):
        # 后置命令失败：pi 本体已更新但 extensions 未更新；重跑 auto_upgrade 因无落后项
        # 不会自愈，必须显式判 Failed，且不再做版本校验查询
        self.rcs = [0, 1]
        self.after = "1.2.0"
        r = auto_upgrade.invoke_auto_upgrade_one(
            {"project": "pi", "tag": "v1.2.0", "local": "1.1.0"})
        self.assertEqual(r, "Failed")
        self.assertEqual([c[-1] for c in self.calls],
                         ["pi update", "pi update --extensions"])
        self.assertEqual(self.version_calls, 0)

    def test_codex_without_post_cmd_single_call(self):
        # 无 post_cmds 的项目（codex）：仅一条主命令，文案与旧行为一致（回归防护）
        self.after = "0.160"
        buf = io.StringIO()
        with redirect_stdout(buf):
            r = auto_upgrade.invoke_auto_upgrade_one(
                {"project": "codex", "tag": "rust-v0.160.0", "local": "0.159.0"})
        out = buf.getvalue()
        self.assertEqual(r, "OK")
        self.assertEqual([c[-1] for c in self.calls], ["codex update"])
        self.assertEqual(self.version_calls, 1)
        self.assertIn("  执行: codex update（shell: powershell）", out)
        self.assertIn("  成功（本地版本 0.160）", out)


class TestProcessCount(unittest.TestCase):
    """_process_count / _process_running 数量阈值（AUTO_UPGRADE.min_process_count）：
    Windows tasklist 行计数 + min_count 门限，以及 invoke_auto_upgrade_one 的跳过判定。
    全部打桩（subprocess.run / _process_count / 版本查询），不执行真实命令、不触碰真实进程。"""

    def setUp(self):
        # from-import 拷贝：须 patch auto_upgrade 模块自身的绑定
        self._orig_run = auto_upgrade.subprocess.run
        self._orig_count = auto_upgrade._process_count
        self._orig_version = auto_upgrade.path_command_version
        self._orig_platform = auto_upgrade.sys.platform
        self.stdout = ""      # 假 tasklist 输出（win32 分支专用）
        self.calls = []       # subprocess 收到的 argv（断言 argv[-1] = 命令原文）
        # sys.platform 是共享 sys 模块属性：钉为 win32 测 Windows 行计数分支，tearDown 还原
        auto_upgrade.sys.platform = "win32"

        def fake_run(argv, *a, **kw):
            self.calls.append(argv)
            return SimpleNamespace(returncode=0, stdout=self.stdout)

        auto_upgrade.subprocess.run = fake_run

    def tearDown(self):
        auto_upgrade.subprocess.run = self._orig_run
        auto_upgrade._process_count = self._orig_count
        auto_upgrade.path_command_version = self._orig_version
        setattr(auto_upgrade.sys, "platform", self._orig_platform)

    def test_two_processes_reach_threshold(self):
        # tasklist 命中 2 行 → count 2：min_count=2 True、=3 False、缺省 True（旧布尔语义）
        self.stdout = ('"opencode.exe","111","Console","1","120,000 K"\r\n'
                       '"opencode.exe","222","Console","1","130,000 K"\r\n')
        self.assertEqual(auto_upgrade._process_count("opencode"), 2)
        self.assertTrue(auto_upgrade._process_running("opencode", min_count=2))
        self.assertFalse(auto_upgrade._process_running("opencode", min_count=3))
        self.assertTrue(auto_upgrade._process_running("opencode"))

    def test_single_process_below_threshold(self):
        # 仅 1 行（opencode 常驻后台 service 的形态）：count 1，min_count=1 True、=2 False
        self.stdout = '"opencode.exe","111","Console","1","120,000 K"\r\n'
        self.assertEqual(auto_upgrade._process_count("opencode"), 1)
        self.assertTrue(auto_upgrade._process_running("opencode"))
        self.assertFalse(auto_upgrade._process_running("opencode", min_count=2))

    def test_no_match_zero(self):
        # 无命中行（tasklist 提示语不以 "opencode.exe" 开头）→ count 0，不视为运行中
        self.stdout = 'INFO: No tasks are running which match the specified criteria.\r\n'
        self.assertEqual(auto_upgrade._process_count("opencode"), 0)
        self.assertFalse(auto_upgrade._process_running("opencode"))

    def test_tasklist_exception_zero(self):
        # tasklist 缺失/异常（含超时）一律按 0，不误判为运行中
        def boom(argv, *a, **kw):
            raise OSError("tasklist not found")

        auto_upgrade.subprocess.run = boom
        self.assertEqual(auto_upgrade._process_count("opencode"), 0)
        self.assertFalse(auto_upgrade._process_running("opencode"))

    def test_invoke_single_process_not_blocked(self):
        # opencode 配 min_process_count=2：仅 1 个进程不阻塞，走正常升级（版本匹配 → OK）
        auto_upgrade._process_count = lambda name: 1
        auto_upgrade.path_command_version = lambda cmd: "2.0.24"
        r = auto_upgrade.invoke_auto_upgrade_one(
            {"project": "opencode", "tag": "v2.0.24", "local": "2.0.23"})
        self.assertEqual(r, "OK")
        self.assertEqual([c[-1] for c in self.calls], ["opencode upgrade"])

    def test_invoke_two_processes_skipped(self):
        # 2 个进程达到阈值 → Skipped，跳过文案带实际进程数（opencode×2），不执行更新命令
        auto_upgrade._process_count = lambda name: 2
        buf = io.StringIO()
        with redirect_stdout(buf):
            r = auto_upgrade.invoke_auto_upgrade_one(
                {"project": "opencode", "tag": "v2.0.24", "local": "2.0.23"})
        out = buf.getvalue()
        self.assertEqual(r, "Skipped")
        self.assertIn("检测到进程运行中（opencode×2）", out)
        self.assertIn("已跳过 opencode 的自动升级", out)
        self.assertEqual(self.calls, [])


class TestVersionMatch(unittest.TestCase):
    def test_segments(self):
        self.assertTrue(upgrade._version_match("v0.6.30", "0.6.30.0"))  # 尾部补零等价
        self.assertTrue(upgrade._version_match("v1.0.0", "1.0.0"))
        self.assertFalse(upgrade._version_match("v0.150.1", "0.15"))  # P1#6 误判防护


class TestSuccessList(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self._orig = upgrade.RESULT_PATH
        # get_success_list 消费 from-import 拷贝 upgrade.VERSION_PROJECTS，
        # 本机 enabled_projects 可能把它过滤成子集，钉为全量后用例与机器配置无关
        self._v = upgrade.VERSION_PROJECTS
        upgrade.VERSION_PROJECTS = list(FULL_VERSION_PROJECTS)

    def tearDown(self):
        upgrade.RESULT_PATH = self._orig
        upgrade.VERSION_PROJECTS = self._v
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_parse_success_section(self):
        upgrade.RESULT_PATH = self.tmp / "download_result.md"
        upgrade.RESULT_PATH.write_text(
            "# Auto Download Result\r\n\r\n## Run Info\r\n\r\n- **Result**: x\r\n\r\n---\r\n\r\n"
            "## dbx v0.6.30\r\n\r\n- URL: https://example.com\r\n- 保存位置: D:\\Downloads\\DBX.zip\r\n"
            "- SHA256: ABCD1234\r\n- 结果: 成功\r\n\r\n"
            "## dbx v0.6.29\r\n\r\n- 结果: 失败（未能完成下载）\r\n\r\n", encoding="utf-8", newline="")
        items = upgrade.get_success_list()
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["project"], "dbx")
        self.assertEqual(items[0]["tag"], "v0.6.30")
        self.assertEqual(items[0]["sha256"], "ABCD1234")


class TestArchiveInstaller(unittest.TestCase):
    """安装包归档（本机专有）：匹配式派生、旧包挑选、未配置时完全跳过。
    _recycle_delete 打桩为真实删除 + 记录调用，不触碰系统回收站。"""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.dl = self.tmp / "download"
        self.arc = self.tmp / "archive"
        self.dl.mkdir()
        self.arc.mkdir()
        self._orig_dirs = upgrade.ARCHIVE_DIRS
        self._orig_del = upgrade._recycle_delete
        self.deleted = []

        def fake_delete(paths):
            paths = list(paths)
            self.deleted += [p.name for p in paths]
            for p in paths:
                p.unlink()
            return paths, []

        upgrade._recycle_delete = fake_delete

    def tearDown(self):
        upgrade.ARCHIVE_DIRS = self._orig_dirs
        upgrade._recycle_delete = self._orig_del
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_pattern_replaces_version_only(self):
        # x64 不带点，不能被当成版本号替换掉，否则会把 sq- 之类无关包一起删掉
        self.assertEqual(upgrade._archive_pattern("DBX_0.6.37_x64-portable.zip"),
                         "DBX_*_x64-portable.zip")
        self.assertEqual(upgrade._archive_pattern("Tool_1.2.3.zip"), "Tool_*.zip")
        self.assertEqual(upgrade._archive_pattern("nodigits.zip"), "")

    def test_unconfigured_is_noop(self):
        # 家里电脑 machine.toml 无 archive_dirs：安装包原地不动，不删任何东西
        upgrade.ARCHIVE_DIRS = {}
        src = self.dl / "DBX_0.6.37_x64-portable.zip"
        src.write_bytes(b"x")
        upgrade._archive_installer({"file": str(src)}, "dbx")
        self.assertTrue(src.is_file())
        self.assertEqual(self.deleted, [])

    def test_other_project_not_archived(self):
        # 只配了 dbx：其他项目的安装包不归档（archive_dirs 按项目名查）
        upgrade.ARCHIVE_DIRS = {"dbx": str(self.arc)}
        src = self.dl / "other-1.0.0.zip"
        src.write_bytes(b"x")
        upgrade._archive_installer({"file": str(src)}, "opencode")
        self.assertTrue(src.is_file())
        self.assertEqual(self.deleted, [])

    def test_moves_new_and_deletes_only_same_shape(self):
        # 新包入库；旧版同命名规则进回收站；归档目录里的无关 zip 必须保留
        upgrade.ARCHIVE_DIRS = {"dbx": str(self.arc)}
        (self.arc / "DBX_0.6.35_x64-portable.zip").write_bytes(b"old")
        (self.arc / "sq-0.54.1-windows-amd64.zip").write_bytes(b"other")
        src = self.dl / "DBX_0.6.37_x64-portable.zip"
        src.write_bytes(b"new")
        with redirect_stdout(io.StringIO()):
            upgrade._archive_installer({"file": str(src)}, "dbx")
        self.assertFalse(src.exists())
        self.assertTrue((self.arc / "DBX_0.6.37_x64-portable.zip").is_file())
        self.assertFalse((self.arc / "DBX_0.6.35_x64-portable.zip").exists())
        self.assertTrue((self.arc / "sq-0.54.1-windows-amd64.zip").is_file())
        self.assertEqual(self.deleted, ["DBX_0.6.35_x64-portable.zip"])

    def test_same_version_redownload_replaces(self):
        # 重跑升级（同名包）不能把刚归档的新包也当旧包删掉
        upgrade.ARCHIVE_DIRS = {"dbx": str(self.arc)}
        (self.arc / "DBX_0.6.37_x64-portable.zip").write_bytes(b"stale")
        src = self.dl / "DBX_0.6.37_x64-portable.zip"
        src.write_bytes(b"new")
        upgrade._archive_installer({"file": str(src)}, "dbx")
        self.assertEqual((self.arc / "DBX_0.6.37_x64-portable.zip").read_bytes(), b"new")
        self.assertEqual(self.deleted, [])

    def test_missing_installer_warns_and_keeps(self):
        # 安装包已被移走：只告警，不动归档目录
        upgrade.ARCHIVE_DIRS = {"dbx": str(self.arc)}
        (self.arc / "DBX_0.6.35_x64-portable.zip").write_bytes(b"old")
        buf = io.StringIO()
        with redirect_stdout(buf):
            upgrade._archive_installer(
                {"file": str(self.dl / "DBX_9.9.9_x64-portable.zip")}, "dbx")
        self.assertIn("跳过归档", buf.getvalue())
        self.assertTrue((self.arc / "DBX_0.6.35_x64-portable.zip").is_file())
        self.assertEqual(self.deleted, [])

    def test_no_version_token_keeps_everything(self):
        # 包名无点分版本号 → 不清理（保守，避免误删），但仍完成归档
        upgrade.ARCHIVE_DIRS = {"dbx": str(self.arc)}
        (self.arc / "whatever.zip").write_bytes(b"keep")
        src = self.dl / "nodigits.zip"
        src.write_bytes(b"new")
        upgrade._archive_installer({"file": str(src)}, "dbx")
        self.assertTrue((self.arc / "nodigits.zip").is_file())
        self.assertTrue((self.arc / "whatever.zip").is_file())
        self.assertEqual(self.deleted, [])


class TestPullProjectsMultiSelect(unittest.TestCase):
    """多选入参归一化：用不存在的项目名走 NOT FOUND 路径，不触碰真实仓库"""

    def test_list_multi(self):
        data = pull_projects.main(["__no_such_a__", "__no_such_b__"])
        self.assertEqual(data["results"],
                         {"__no_such_a__": "NOT FOUND", "__no_such_b__": "NOT FOUND"})

    def test_string_single_backward_compatible(self):
        data = pull_projects.main("__no_such_a__")
        self.assertEqual(data["results"], {"__no_such_a__": "NOT FOUND"})

    def test_string_multi_space_and_comma(self):
        data = pull_projects.main("__no_such_a__, __no_such_b__  __no_such_c__")
        self.assertEqual(list(data["results"]),
                         ["__no_such_a__", "__no_such_b__", "__no_such_c__"])

    def test_all_string_dispatches_all_mode(self):
        # main("all") 走全量分支（run_standard.py 传 "all" 的既有路径）；
        # 打桩 pull_one 只记录不分发，避免测试中真实 fetch/reset
        calls = []
        orig = pull_projects.pull_one
        pull_projects.pull_one = lambda name, path, results: calls.append(name)
        try:
            pull_projects.main("all")
        finally:
            pull_projects.pull_one = orig
        self.assertNotIn("all", calls)  # "all" 不应被当成仓库名
        self.assertNotIn(lib.SCRIPT_DIR.name, calls)  # 自身仓库始终排除
        for name in lib.PULL_ALL_EXCLUDE:
            self.assertNotIn(name, calls)


class TestExtraRepos(unittest.TestCase):
    """machine.toml [extra_repos] 外部仓库并入 pull all；不存在路径 NOT FOUND 不误报"""

    def test_lib_parses_extra_repos(self):
        # 本机（家里）未登记 extra_repos -> 空表；字段存在但类型错误也不炸
        self.assertIsInstance(lib.EXTRA_REPOS, dict)

    def test_all_mode_includes_extra_repo(self):
        calls = []
        orig = pull_projects.pull_one
        pull_projects.pull_one = lambda name, path, results: (
            calls.append(name), results.update({name: "NOT FOUND"}))
        fake = lib.EXTRA_REPOS | {"__fake_ext__": Path("Z:/__no_such_dir__")}
        orig_extra = pull_projects.EXTRA_REPOS
        pull_projects.EXTRA_REPOS = fake
        try:
            data = pull_projects.main("all")
        finally:
            pull_projects.pull_one = orig
            pull_projects.EXTRA_REPOS = orig_extra
        self.assertIn("__fake_ext__", calls)
        # 路径不存在的 extra repo -> NOT FOUND（不抛异常、不算 FAILED）
        self.assertEqual(data["results"]["__fake_ext__"], "NOT FOUND")

    def test_single_name_resolves_extra_path(self):
        # 显式点名 extra repo 时用登记的绝对路径而非 WORK_DIR/<name>
        orig_extra = pull_projects.EXTRA_REPOS
        pull_projects.EXTRA_REPOS = {"__fake_ext__": Path("Z:/__no_such_dir__")}
        try:
            data = pull_projects.main("__fake_ext__")
        finally:
            pull_projects.EXTRA_REPOS = orig_extra
        self.assertEqual(data["results"]["__fake_ext__"], "NOT FOUND")

    def test_inline_dir_shadows_extra(self):
        # WORK_DIR 下已有同名仓库时，extra_repos 同名条目不重复拉取
        orig_extra = pull_projects.EXTRA_REPOS
        pull_projects.EXTRA_REPOS = {lib.SCRIPT_DIR.parent.name: Path("Z:/__no_such_dir__")}
        calls = []
        orig_pull = pull_projects.pull_one
        pull_projects.pull_one = lambda name, path, results: (calls.append(name), results.update({name: "OK"}))
        try:
            data = pull_projects.main("all")
        finally:
            pull_projects.pull_one = orig_pull
            pull_projects.EXTRA_REPOS = orig_extra
        self.assertNotEqual(data["results"].get(lib.SCRIPT_DIR.parent.name), "NOT FOUND")


class TestUpdatePrompts(unittest.TestCase):
    """更新阶段最多两次询问；下载选择同时驱动中间两步（下载后自动升级 + 命令更新）"""

    def setUp(self):
        self.orig_confirm = run_standard.confirm
        self.orig_invoke = run_standard._invoke
        self.orig_pull_main = pull_projects.main
        self.prompts = []
        self.calls = []
        run_standard._invoke = lambda script, *args, **kw: self.calls.append(
            (script, bool(kw.get("auto_yes"))))
        pull_projects.main = lambda arg="": self.calls.append(("pull_projects.main", arg))

    def tearDown(self):
        run_standard.confirm = self.orig_confirm
        run_standard._invoke = self.orig_invoke
        pull_projects.main = self.orig_pull_main

    def _answer(self, *answers):
        it = iter(answers)

        def fake_confirm(prompt, auto_yes=False, timeout=10.0):
            self.prompts.append(prompt)
            try:
                return next(it)
            except StopIteration:
                raise AssertionError(f"unexpected extra prompt: {prompt}")

        run_standard.confirm = fake_confirm

    def _run(self, download, command, *answers):
        self._answer(*answers)
        with redirect_stdout(io.StringIO()):
            run_standard.run_update_prompts(
                {"download_projects": download, "command_projects": command}, "", False)

    def test_download_yes_drives_middle_steps(self):
        # 有下载项 + 命令更新项：只问「下载」「pull」两次；下载 Y → 下载/升级/命令更新全跑
        self._run(["dbx"], ["opencode"], True, True)
        self.assertEqual(len(self.prompts), 2)
        self.assertIn("auto_download", self.prompts[0])
        self.assertIn("pull_projects", self.prompts[1])
        self.assertEqual(self.calls, [("auto_download.py", True),
                                      ("auto_upgrade.py", False),
                                      ("pull_projects.main", "all")])

    def test_download_no_skips_middle_steps(self):
        # 下载 N → 中间两步一并跳过，但 pull 仍单独询问（共两次）
        self._run(["dbx"], ["opencode"], False, True)
        self.assertEqual(len(self.prompts), 2)
        self.assertEqual(self.calls, [("pull_projects.main", "all")])

    def test_command_only_asks_command_question(self):
        # 无下载项、有命令更新项：同一位置改问「命令更新」，仍是两次询问
        self._run([], ["opencode"], True, False)
        self.assertEqual(len(self.prompts), 2)
        self.assertIn("auto_upgrade", self.prompts[0])
        self.assertEqual(self.calls, [("auto_upgrade.py", False)])

    def test_nothing_to_update_asks_pull_only(self):
        # 无可更新项：只剩 pull 一次询问，不触发任何更新脚本
        self._run([], [], False)
        self.assertEqual(len(self.prompts), 1)
        self.assertEqual(self.calls, [])


class TestPullSummary(unittest.TestCase):
    """汇总计数：tag 跟随的 "OK (tag ...)" 与精确 "OK" 同算成功（v1.5.8 修复）"""

    def test_tag_follow_counts_as_ok(self):
        ok, skipped, failed = pull_projects.summarize({
            "opencode": "OK",
            "opencode2": "OK (tag v2.0.27 already latest)",
            "opencode3": "OK (tag v2.0.26 -> v2.0.27)",
            "dirty": "SKIP: dirty worktree (1 file(s):  M x.txt)",
            "bad": "FAILED: fetch exit 128 - boom",
        })
        self.assertEqual((ok, skipped, failed), (3, 1, 1))

    def test_not_found_is_failed(self):
        ok, skipped, failed = pull_projects.summarize({"missing": "NOT FOUND"})
        self.assertEqual((ok, skipped, failed), (0, 0, 1))


class TestPullEntryGuard(unittest.TestCase):
    """入口校验（v1.5.9）：点名非 git 仓库目录必须 SKIP，绝不落到父仓库上 fetch/reset"""

    def _guard(self, d: Path) -> str:
        results = {}
        with redirect_stdout(io.StringIO()):
            pull_projects.pull_one("notrepo", d, results)
        return results["notrepo"]

    def test_subdir_of_repo_is_skipped(self):
        # 仓库内的普通子目录：git -C 会向上找到父仓库根 → 必须拒绝（否则 reset --hard 打在父仓库）
        d = Path(tempfile.mkdtemp(prefix="cvw_notrepo_", dir=str(lib.WORK_DIR)))
        try:
            self.assertEqual(self._guard(d), "SKIP: not a git repository root")
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_outside_repo_is_skipped(self):
        d = Path(tempfile.mkdtemp(prefix="cvw_notrepo_"))
        try:
            self.assertEqual(self._guard(d), "SKIP: not a git repository root")
        finally:
            shutil.rmtree(d, ignore_errors=True)


class TestHttpJsonIncompleteRead(unittest.TestCase):
    """get_releases._http_json 必须重试并降级 http.client.IncompleteRead。

    2026-10-16 家里机实测：run_standard -Yes 取 codex 版本时崩
    `http.client.IncompleteRead(510420 bytes read, 51635 more expected)`。
    IncompleteRead 是 HTTPException 子类，不是 OSError/URLError 子类，
    旧版两处 except 都漏它 → 逃过 4 次重试，也逃过 main 的降级捕获，
    整个流程崩掉（前 3 个项目已取到的结果全部作废）。"""

    def _patch(self, exc):
        """让 urlopen 恒抛 exc，并吃掉 sleep；返回调用计数器。"""
        import http.client
        calls = []

        class _Resp:
            def read(self):
                raise exc

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def _fake_urlopen(req, timeout=None):
            calls.append(1)
            return _Resp()

        orig_u, orig_s = get_releases.urlopen, get_releases.time.sleep
        get_releases.urlopen = _fake_urlopen
        get_releases.time.sleep = lambda s: None
        return calls, (orig_u, orig_s)

    def _restore(self, saved):
        get_releases.urlopen, get_releases.time.sleep = saved

    def test_incomplete_read_exhausts_retries(self):
        import http.client
        exc = http.client.IncompleteRead(b"partial-body")
        calls, saved = self._patch(exc)
        try:
            with self.assertRaises(http.client.IncompleteRead):
                get_releases._http_json("https://api.github.com/repos/x", {})
        finally:
            self._restore(saved)
        # 4 次尝试全部用尽才抛出（旧版第 1 次就抛）
        self.assertEqual(len(calls), 4)

    def test_other_http_exceptions_also_retried(self):
        import http.client
        exc = http.client.BadStatusLine("garbage")
        calls, saved = self._patch(exc)
        try:
            with self.assertRaises(http.client.BadStatusLine):
                get_releases._http_json("https://api.github.com/repos/x", {})
        finally:
            self._restore(saved)
        self.assertEqual(len(calls), 4)

    def test_main_degrades_to_none_not_crash(self):
        """重试耗尽后 main 把该项目记 None 继续跑，不向上抛。"""
        import http.client
        exc = http.client.IncompleteRead(b"partial-body")
        calls, saved = self._patch(exc)
        buf = io.StringIO()
        try:
            with redirect_stdout(buf):
                data = get_releases.main("codex")
        finally:
            self._restore(saved)
        self.assertEqual(data, {"repos": {"codex": None}})
        self.assertIn("ERROR", buf.getvalue())
        self.assertEqual(len(calls), 4)


class TestCtrlCAndGitErrorVisibility(unittest.TestCase):
    """v1.6.2 两处修复：
    ① run_standard Ctrl+C 不刷 traceback，退出码 130；
    ② pull_projects 失败时控制台也看得到 git 的真实原因（原先只存 results）。"""

    def test_ctrl_c_returns_130_without_traceback(self):
        def _boom(argv):
            raise KeyboardInterrupt()

        orig = run_standard._run
        run_standard._run = _boom
        try:
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = run_standard.main([])
        finally:
            run_standard._run = orig
        self.assertEqual(rc, 130)
        self.assertIn("已中断", buf.getvalue())

    def test_brief_collapses_and_truncates(self):
        self.assertEqual(pull_projects._brief("a\n  b\tc"), "a b c")
        self.assertEqual(pull_projects._brief(""), "")
        long = "x" * 500
        self.assertTrue(pull_projects._brief(long).endswith(" …"))
        self.assertEqual(len(pull_projects._brief(long)), 222)  # 220 + " …"

    def test_fetch_failure_shows_git_reason_on_console(self):
        """用户实测痛点：7 个仓库全 FAILED (exit 128) 却看不到原因。"""
        repo = Path(tempfile.mkdtemp(prefix="cvw_pullvis_"))
        err = ("fatal: unable to access 'https://github.com/x/y.git/': "
               "Failed to connect to github.com:443 after 21167 ms: "
               "Could not connect to server")
        try:
            def fake_git(path, *args, timeout=None):
                if args[0] == "rev-parse":
                    return 0, str(repo) + "\n"
                if args[0] == "branch":
                    return 0, "master\n"
                if args[0] == "status":
                    return 0, ""
                if args[0] == "rev-list":
                    return 0, "0\n"
                if args[0] == "fetch":
                    return 128, err + "\n"
                return 0, ""

            orig = pull_projects._git
            pull_projects._git = fake_git
            results, buf = {}, io.StringIO()
            try:
                with redirect_stdout(buf):
                    pull_projects.pull_one("demo", repo, results)
            finally:
                pull_projects._git = orig
            # results 与控制台输出都必须含真实原因
            self.assertIn("Could not connect to server", results["demo"])
            self.assertIn("Could not connect to server", buf.getvalue())
        finally:
            shutil.rmtree(repo, ignore_errors=True)


class TestPullProjectsStandaloneExitCodes(unittest.TestCase):
    """v1.6.3：pull_projects.py 独立运行（__main__ 块）——
    ① Ctrl+C 干净退出 130 不刷栈（与 run_standard v1.6.2 同约定）；
    ② 退出码对齐仓库约定：任一 FAILED → 1，无失败（含全部跳过）→ 0（原先裸调
    main(args) 丢弃返回 dict，FAILED 也 exit 0）。
    run_standard 包内调用 pull_projects.main 的路径不经过 __main__ 块，不受影响。"""

    def _run_main_block(self, fake_main):
        """执行 pull_projects.py 文件里真实的 __main__ try 块源码（锚定
        '    try:\\n        results = main(args)'），main 用桩替换，其余名字
        （summarize 等）取自真实模块命名空间。返回 (exit_code, stdout)。"""
        src = Path(pull_projects.__file__).read_text(encoding="utf-8")
        i = src.index("    try:\n        results = main(args)")
        ns = dict(vars(pull_projects))
        ns["main"] = fake_main
        ns["args"] = ["all"]
        buf = io.StringIO()
        code = None
        with redirect_stdout(buf):
            try:
                exec(textwrap.dedent(src[i:]), ns)
            except SystemExit as e:
                code = e.code
        return code, buf.getvalue()

    def test_ctrl_c_exits_130_cleanly(self):
        def _boom(args):
            raise KeyboardInterrupt()

        code, out = self._run_main_block(_boom)
        self.assertEqual(code, 130)
        self.assertIn("已中断", out)

    def test_any_failed_exits_1(self):
        code, _ = self._run_main_block(
            lambda args: {"results": {"a": "OK", "b": "FAILED (fetch)"}})
        self.assertEqual(code, 1)

    def test_no_failure_exits_0(self):
        # SKIP 不算失败：全部跳过时仍应退出 0
        code, _ = self._run_main_block(
            lambda args: {"results": {"a": "OK", "b": "SKIP: dirty"}})
        self.assertEqual(code, 0)

    def test_failed_project_cli_exits_1(self):
        """真实 CLI 端到端：不存在项目名 → NOT FOUND → Failed 计 1 → 退出码 1
        （v1.6.3 前为 0）。NOT FOUND 在 fetch 前返回，不碰网络。"""
        r = subprocess.run(
            [sys.executable, str(Path(pull_projects.__file__)), "cvw_no_such_proj_xyz"],
            capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 1)


class TestAutoUpgradeStandaloneCtrlC(unittest.TestCase):
    """v1.6.4：auto_upgrade.py 独立运行（__main__ 块）Ctrl+C 干净退出 130 不刷栈。
    run_standard 以子进程方式调它，Windows 控制台 Ctrl+C 进程组全收信号——
    子进程也必须干净，否则刷出 subprocess.run → _winapi.WaitForSingleObject 栈。"""

    def test_ctrl_c_exits_130_cleanly(self):
        def _boom(argv):
            raise KeyboardInterrupt()

        src = Path(auto_upgrade.__file__).read_text(encoding="utf-8")
        i = src.index("    try:\n        raise SystemExit(main(sys.argv[1:]))")
        ns = dict(vars(auto_upgrade))
        ns["main"] = _boom
        ns["sys"] = sys
        buf = io.StringIO()
        code = None
        with redirect_stdout(buf):
            try:
                exec(textwrap.dedent(src[i:]), ns)
            except SystemExit as e:
                code = e.code
        self.assertEqual(code, 130)
        self.assertIn("已中断", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
