# tests/test_all.py - Python 版单元测试（python -m unittest discover -s tests -v）
# 报告解析测试使用真实 project_version.md 做只读夹具 + 临时文件，不污染真实报告。

import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import lib  # noqa: E402
import auto_upgrade  # noqa: E402
import pull_projects  # noqa: E402
import upgrade  # noqa: E402
from lib import compare_versions, normalize_version, read_existing_history, write_history  # noqa: E402

# 真实报告只读夹具：环境变量 CVW_REAL_REPORT 可覆盖（Windows = D:\code\project_version.md，
# Linux/WSL = /mnt/d/code/project_version.md）；不存在时相关用例自动 skip
REAL_REPORT = Path(os.environ.get(
    "CVW_REAL_REPORT", r"D:\code\project_version.md" if sys.platform == "win32"
    else "/mnt/d/code/project_version.md"))


# 全量登记清单（硬编码，不依赖本机 machine.toml 是否配置 enabled_projects）：
# 各用例 setUp 把它钉到模块级 VERSION_PROJECTS 上，保证用例与机器配置无关
FULL_VERSION_PROJECTS = ["opencode", "MiMo-Code", "dbx", "oh-my-pi", "pi", "codex"]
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


if __name__ == "__main__":
    unittest.main()
