import json
import tempfile
import unittest
from pathlib import Path

from tidy_desktop.rules import DEFAULT_RULES, classify, is_ignored, load_rules


class RuleTests(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.path = Path(sandbox.name) / "rules.json"

    def load(self, text):
        self.path.write_text(text, encoding="utf-8")
        return load_rules(self.path)

    def test_defaults(self):
        self.assertEqual(self.load(json.dumps(DEFAULT_RULES)), DEFAULT_RULES)
        for name, folder in (
            ("风景.JpG", "图片"), ("通知.pdf", "文档"), ("统计.2026.xlsx", "表格"),
            ("幻灯.pptx", "演示"), ("录像.mkv", "视频"), ("曲目.flac", "音频"),
            ("归档.TAR.GZ", "压缩包"), ("main.py", "代码"), ("脚本py", None),
            ("README", None), ("notes.unmatched", None), ("jpg", None),
        ):
            with self.subTest(name=name):
                self.assertEqual(classify(name), folder)

    def test_ignored_even_with_custom_rules(self):
        for name in (
            ".hidden.png", "~$成本.xlsx", "#draft#", "desktop.INI", "Thumbs.db",
            "pagefile.sys", "下载.zip.crdownload", "a.part", "b.download",
            "file.tmp", "project.lock", "快捷方式.LnK", "site.url", "app.desktop",
        ):
            with self.subTest(name=name):
                self.assertTrue(is_ignored(name))
                self.assertIsNone(classify(name, {"测试": (name,)}))

    def test_replacement_and_longest_suffix(self):
        rules = self.load('\ufeff{"压缩": ["GZ"], "源文件": [".Tar.Gz", "c++"]}')
        self.assertEqual(rules["源文件"], (".tar.gz", ".c++"))
        self.assertEqual(classify("test.TAR.GZ", rules), "源文件")
        self.assertEqual(classify("test.gz", rules), "压缩")
        self.assertEqual(classify("样本.c++", rules), "源文件")
        self.assertIsNone(classify("test.pdf", rules))
        self.assertIsNone(classify("testgz", {"压缩": ("gz",)}))

    def test_invalid_folder(self):
        for name in (
            "", ".", "..", "../x", r"a\b", "/tmp", "Z:demo", " x", "x ", "x.",
            ".hidden", "COM1", "CoM¹.dat", "LPT3", "con .csv", "NUL", "AUX.png",
            "conout$", "bad\0name", "a\u202eb", "a\nb", "?", "a" * 256,
        ):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.load(json.dumps({name: ["abc"]}))

    def test_duplicate_folder_or_suffix(self):
        for text in (
            '{"A":["x"],"A":["y"]}', '{"A":["x"],"a":["y"]}',
            '{"A":["x"],"B":[".X"]}', '{"A":["x","X"]}',
        ):
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, "重复"):
                self.load(text)

    def test_invalid_input(self):
        for text in (
            "{", "{}", "[]", "null", '{"A":[]}', '{"A":"jpg"}', '{"A":[null]}',
            '{"A":[123]}', '{"A":[""]}', '{"A":["*.jpg"]}', '{"A":["..gz"]}',
            '{"A":["tar..gz"]}', '{"A":["a/b"]}', '{"A":["pdf "]}',
        ):
            with self.subTest(text=text), self.assertRaises(ValueError):
                self.load(text)
        self.path.write_bytes(b"\xff")
        with self.assertRaisesRegex(ValueError, "UTF-8"):
            load_rules(self.path)
