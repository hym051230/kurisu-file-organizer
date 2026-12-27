import json
import os
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from tidy_desktop.profiles import (
    Condition, Group, Profile, SmartRule, default_path, load_profiles, route,
    save_profiles, validate,
)


class ProfileTests(unittest.TestCase):
    def setUp(self):
        self.profile = Profile(
            "  素材  ", {"图片": ("PNG",), "归档": (".tar.gz", ".gz")},
            keywords=(("Photo", "相册"), ("旅行", "游记")),
            sizes=((100, "中"), (200, "大")),
            exclude_files=("私密*", "草稿?.PNG"), exclude_folders=("Private",),
        )
        self.modified = int(datetime(2024, 3, 1, 0, 0).timestamp()) * 1_000_000_000

    def match(self, name, size=1, **changes):
        profile = validate(replace(self.profile, **changes))
        return route(profile, Path(name), size, self.modified)

    def test_priority_and_case_preservation(self):
        p = validate(self.profile)
        self.assertEqual(p.name, "素材")
        self.assertEqual(p.rules["图片"], (".png",))
        self.assertEqual(p.sizes, ((200, "大"), (100, "中")))
        self.assertEqual(self.match("旅行-PHOTO.pNg", 300), (("相册",), ".pNg"))
        self.assertEqual(self.match("archive.TAR.GZ", 200), (("大",), ".TAR.GZ"))
        self.assertEqual(self.match("a.png", 100), (("中",), ".png"))
        self.assertEqual(self.match("a.png", 99), (("图片",), ".png"))
        self.assertEqual(self.match("archive.TAR.gz"), (("归档",), ".TAR.gz"))
        self.assertIsNone(self.match("other.unknown"))

    def test_no_extension_rule_required(self):
        self.assertEqual(self.match("photo.log", rules={}, sizes=()), (("相册",), ".log"))
        self.assertEqual(self.match("README", 100, rules={}, keywords=()), (("中",), ""))
        self.assertEqual(self.match("a", 0, sizes=((0, "全部"),)), (("全部",), ""))
        self.assertIsNone(self.match("preview.png", rules={}, keywords=(("p.*", "文字"),)))

    def test_exclusions_override_all_rules(self):
        for name in ("photo.tmp", ".photo", "app.lnk", "私密Photo.PNG", "草稿1.png",
                     "PRIVATE/photo.png", "archive/private/nested/Photo.pdf"):
            with self.subTest(name=name):
                self.assertIsNone(self.match(name, 999))
        self.assertIsNone(self.match("a.png", exclude_folders=("图片",)))
        self.assertIsNone(self.match(".git/refs/a.png", exclude_folders=(".git",)))
        self.assertIsNone(self.match("a.png", archive="year", exclude_folders=("2024",)))
        self.assertEqual(self.match("private2/a.png"), (("图片",), ".png"))

    def test_archive_uses_local_modification_time(self):
        self.assertEqual(self.match("a.png", archive="year"), (("图片", "2024"), ".png"))
        self.assertEqual(self.match("a.png", archive="month"), (("图片", "2024-03"), ".png"))
        p = validate(replace(self.profile, archive="month"))
        self.assertEqual(route(p, Path("a.png"), 1, self.modified - 1),
                         (("图片", "2024-02"), ".png"))
        with self.assertRaises(ValueError):
            route(p, Path("a.png"), 1, 10**35)

    def test_reject_unsafe_or_ambiguous_rules(self):
        for change in (
            {"name": "  "}, {"name": "a\nb"}, {"archive": "day"},
            {"rules": {}, "sizes": (), "keywords": ()}, {"rules": {"文件": []}},
            {"rules": {"../outside": ["abc"]}}, {"rules": {"a": ["*.jpg"]}},
            {"rules": {"a": ["png"], "b": [".PNG"]}},
            {"rules": {"a": ["png"], "A": ["jpg"]}},
            {"keywords": [("", "a")]}, {"keywords": [("a", "NUL")]},
            {"keywords": [("a", "b"), ("A", "c")]}, {"keywords": ["ab"]},
            {"sizes": [(-1, "a")]}, {"sizes": [(True, "a")]}, {"sizes": [(1, "a/b")]},
            {"sizes": [(10, "a"), (10, "b")]}, {"exclude_folders": [".."]},
            {"exclude_files": "*.tmp"}, {"exclude_files": ["../*"]},
            {"exclude_files": ["A*", "a*"]},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate(replace(self.profile, **change))


class SmartRuleTests(unittest.TestCase):
    def setUp(self):
        self.modified = int(datetime(2024, 3, 1).timestamp()) * 1_000_000_000
        self.when = Group("all", (
            Group("any", (Condition("name", "photo"), Condition("suffix", "Tar.Gz"))),
            Condition("min_size", "010"), Condition("max_size", "20"),
            Condition("after", "2024-03-01"), Condition("before", "2024-03-02"),
        ))
        self.rule = SmartRule("资料/旅行/原件", self.when)
        self.profile = Profile("智能", {}, smart=(self.rule,), archive="year_month")

    def match(self, name, size=10, modified=None, **changes):
        p = validate(replace(self.profile, **changes))
        return route(p, Path(name), size, self.modified if modified is None else modified)

    def test_nested_all_any_preserves_suffix_and_splits_archive(self):
        parts = ("资料", "旅行", "原件", "2024", "03")
        self.assertEqual(self.match("Trip.TAR.gz"), (parts, ".TAR.gz"))
        self.assertEqual(self.match("Photo", 20), (parts, ""))
        self.assertIsNone(self.match("unrelated.gz"))
        self.assertIsNone(self.match("Photo", 21))
        self.assertIsNone(self.match("Photo", 9))
        self.assertIsNone(self.match("Photo", modified=self.modified - 1))
        end = int(datetime(2024, 3, 2).timestamp()) * 1_000_000_000
        self.assertIsNone(self.match("Photo", modified=end))

    def test_first_rule_wins_exclusions_do_not_fall_through(self):
        p = dict(smart=(self.rule, SmartRule("下一条", self.when)),
                 keywords=(("photo", "相册"),), sizes=((1, "大"),), rules={"图片": ("png",)})
        self.assertEqual(self.match("Photo.PNG", **p)[0][:3], ("资料", "旅行", "原件"))
        self.assertEqual(self.match("Photo.PNG", 30, **p)[0][0], "相册")
        for name in ("照片/Photo.tmp", ".Photo.png", "资料/Photo.png"):
            self.assertIsNone(self.match(name, exclude_folders=("照片", "资料"), **p))
        for folder in ("资料", "旅行", "原件", "2024", "03"):
            self.assertIsNone(self.match("Photo.png", exclude_folders=(folder,), **p))
        self.assertIsNone(self.match("Photo.png", exclude_files=("photo.*",), **p))

    def test_five_group_levels_including_root(self):
        group = Group("any", (Condition("name", "a"),))
        for _ in range(4):
            group = Group("all", (group,))
        self.assertIsNotNone(self.match("a", smart=(SmartRule("五层", group),)))
        with self.assertRaisesRegex(ValueError, "5"):
            self.match("a", smart=(SmartRule("六层", Group("any", (group,))),))

    def test_invalid_rule_paths_and_nodes(self):
        for folder in ("", "x/../y", "/x", "a//b", "x/", "x/.hidden", "x/CON",
                       "x/LPT1.log", "x/y/z/a", r"x\y", "x/Z:docs", "a/b."):
            with self.subTest(folder=folder), self.assertRaises(ValueError):
                self.match("Photo", smart=(SmartRule(folder, self.when),))
        for node in (
            Group("none", (Condition("name", "a"),)), Group("all", ()), None,
            {"mode": "any", "children": [], "unexpected": "value"},
            Condition("name", ""), Condition("suffix", "..jpg"),
            Condition("min_size", "-1"), Condition("max_size", 12),
            Condition("min_size", "1.2"), Condition("before", "2024-02-30"),
            Condition("after", "20240302"), Condition("unsupported", "x"),
        ):
            with self.subTest(node=node), self.assertRaises(ValueError):
                self.match("Photo", smart=(SmartRule("分类", Group("any", (node,))),))

    def test_json_roundtrip_restores_nested_objects(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "profiles.json"
            save_profiles(path, [self.profile])
            (p,) = load_profiles(path)
            self.assertEqual(p, validate(self.profile))
            self.assertEqual(p.smart[0].when.children[0].children[1], Condition("suffix", ".tar.gz"))
            data = json.loads(path.read_text(encoding="utf-8"))
            data[0]["smart"][0]["folder"] = "x/../oops"
            path.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_profiles(path)


class StorageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root / "config" / "profiles.json"
        self.profile = Profile("  测试  ", {"文件": ("TXT",)}, (("旅行", "记事"),),
                               ((42, "大"),), "year", ("skip*",), ("保留",))

    def test_default_location_and_missing_file_are_read_only(self):
        with patch.dict(os.environ, LOCALAPPDATA=str(self.root), XDG_CONFIG_HOME=str(self.root)):
            self.assertEqual(default_path(), self.root / "KurisuAssistant" / "profiles.json")
        self.assertEqual(load_profiles(self.path), ())
        self.assertFalse(self.path.parent.exists())

    def test_roundtrip_with_unicode_and_empty_list(self):
        save_profiles(self.path, [self.profile])
        self.assertIn("测试", self.path.read_text(encoding="utf-8"))
        self.assertEqual(load_profiles(self.path), (validate(self.profile),))
        save_profiles(self.path, [])
        self.assertEqual(load_profiles(self.path), ())

    def test_validation_before_writing(self):
        profiles = [replace(self.profile, name=name) for name in ("É", " e\u0301 ")]
        with self.assertRaisesRegex(ValueError, "重复"):
            save_profiles(self.path, profiles)
        self.assertFalse(self.path.parent.exists())
        save_profiles(self.path, [self.profile])
        before = self.path.read_bytes()
        with self.assertRaises(ValueError):
            save_profiles(self.path, [replace(self.profile, archive="bad")])
        self.assertEqual(self.path.read_bytes(), before)

    def test_reject_corrupt_or_duplicate_input(self):
        self.path.parent.mkdir()
        row = {"name": "abc", "rules": {"照片": ["jpg"]}}
        for text in (
            "{", "{}", "[null]", "[{}]", '[{"name":"a","name":"b","rules":{}}]',
            json.dumps([row, dict(row, name=" ABC ")]), json.dumps([dict(row, extra=1)]),
        ):
            with self.subTest(text=text), self.assertRaises(ValueError):
                self.path.write_text(text, encoding="utf-8")
                load_profiles(self.path)
        self.path.write_bytes(b"\xff")
        with self.assertRaises(ValueError):
            load_profiles(self.path)

    def test_interrupted_update_preserves_previous_file(self):
        save_profiles(self.path, [self.profile])
        with patch("tidy_desktop.profiles.os.fsync", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                save_profiles(self.path, [])
        self.assertEqual(load_profiles(self.path), (validate(self.profile),))
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])
