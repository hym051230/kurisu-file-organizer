"""空间分析的参数和输出契约，使用临时样本与独立配置。"""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tidy_desktop import profiles, scan_cli


class ScanCliTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name).resolve()
        self.root = base / "files"
        self.root.mkdir()
        settings = str(base / "config")
        env = patch.dict(os.environ, LOCALAPPDATA=settings, XDG_CONFIG_HOME=settings)
        env.start()
        self.addCleanup(env.stop)

    def invoke(self, *args, status=0, root=None):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            try:
                result = scan_cli.main([str(root or self.root), "--scan", *args])
            except SystemExit as exc:
                result = exc.code
        self.assertEqual(result, status, err.getvalue())
        self.assertNotIn(str(self.root.parent), out.getvalue() + err.getvalue())
        return out.getvalue(), err.getvalue()

    def test_relative_results_without_hashes_content_or_writes(self):
        nested = self.root / "子目录"
        nested.mkdir()
        for file in (self.root / "a.txt", nested / "b.txt"):
            file.write_bytes(b"sample text")
        (self.root / "空目录").mkdir()
        before = set(self.root.rglob("*"))
        out, err = self.invoke("--large-mb", "0", "--stale-days", "0", "--json")
        self.assertFalse(err)
        data = json.loads(out)
        self.assertEqual((data["mode"], data["file_count"]), ("scan", 2))
        self.assertEqual((data["total_bytes"], data["reclaimable_bytes"]), (22, 11))
        self.assertEqual({x["path"] for x in data["duplicates"][0]}, {"a.txt", "子目录/b.txt"})
        self.assertEqual(len(data["large"]), 2)
        self.assertEqual(len(data["stale"]), 2)
        self.assertEqual(set(data["large"][0]), {"path", "size", "mtime_ns", "access_ns", "is_dir"})
        self.assertTrue(data["empty"][0]["is_dir"])
        self.assertFalse(data["cancelled"])
        self.assertFalse(data["errors"])
        self.assertNotIn("sample text", out)
        self.assertEqual(set(self.root.rglob("*")), before)
        self.assertFalse(profiles.default_path().exists())

    def test_profile_exclusions_apply_without_classification(self):
        nested = self.root / "sub"
        nested.mkdir()
        (nested / "more.txt").touch()
        (self.root / "other.bin").touch()
        (self.root / "private.txt").touch()
        profile = profiles.Profile("测试方案", {"文件": (".txt",)}, exclude_files=("PRIVATE.*",))
        profiles.save_profiles(profiles.default_path(), [profile])
        out, _ = self.invoke("--profile", "测试方案", "--top-only", "--json", "--large-mb", "0")
        data = json.loads(out)
        self.assertEqual([i["path"] for i in data["large"]], ["other.bin"])
        self.assertFalse(data["empty"])
        out, _ = self.invoke("--profile", "未知", "--json", status=1)
        self.assertTrue(json.loads(out)["errors"])

    def test_human_readable_and_safe_text(self):
        for name, data in (("示例.txt", b"a"), ("示例 (1).txt", b"b")):
            (self.root / name).write_bytes(data)
        out, err = self.invoke("--large-mb", "0")
        self.assertFalse(err)
        self.assertIn("示例 (1).txt", out)
        self.assertIn("仅名称相似", out)
        self.assertIn("只读", out)
        self.assertEqual(scan_cli._text("\x1b[0m\n"), r"\x1b[0m\n")

    def test_by_access_uses_both_dates(self):
        now, previous = 1_800_000_000, 1_600_000_000
        for name, times in (("a", (previous, previous)), ("b", (now, previous)),
                            ("c", (previous, now))):
            file = self.root / name
            file.write_bytes(name.encode() * ord(name))
            os.utime(file, times)
        with patch("tidy_desktop.cleanup.time.time_ns", return_value=now * 10**9):
            out, _ = self.invoke("--by-access", "--json")
            text, _ = self.invoke("--by-access")
        stale = json.loads(out)["stale"]
        self.assertEqual([item["path"] for item in stale], ["a"])
        self.assertEqual(stale[0]["access_ns"], previous * 10**9)
        self.assertIn("长期未访问且未修改", text)

    def test_reject_writes_invalid_thresholds_and_abbreviations(self):
        for args in (("--apply",), ("--undo",), ("--rules", "whatever.json"),
                     ("--profile", "默认分类", "--background"), ("--large-mb", "-1"),
                     ("--stale-days", "1.5"), ("--top",)):
            with self.subTest(args=args):
                self.invoke(*args, status=2)
        self.assertFalse(list(self.root.iterdir()))

    def test_failure_and_cancellation(self):
        out, err = self.invoke("--json", status=1, root=self.root / "missing")
        self.assertFalse(err)
        self.assertTrue(json.loads(out)["errors"])
        with patch("tidy_desktop.cleanup.scan", side_effect=KeyboardInterrupt):
            out, _ = self.invoke("--json", status=130)
            self.assertTrue(json.loads(out)["cancelled"])
            _, err = self.invoke(status=130)
            self.assertIn("已取消", err)
