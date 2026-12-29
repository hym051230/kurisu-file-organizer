"""仅使用临时样本与内存回收回调，绝不调用系统回收站。"""

import os
import stat
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from tidy_desktop import cleanup
from tidy_desktop.profiles import Profile


class CleanupTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "inbox"
        self.root.mkdir()
        self.send = Mock(return_value=None)

    def put(self, name, data=b"example"):
        path = self.root / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(data)
        return path

    def test_recursive_totals_age_and_physical_emptiness(self):
        photo = self.put("a.png", b"photo")
        self.put("旅行/b.png", b"photo")
        self.put("旅行/c.png", b"small")
        self.put("protected/.data")
        empty = self.root / "空目录"
        empty.mkdir()
        os.utime(photo, (1_600_000_000, 1_600_000_000))
        before = set(self.root.rglob("*"))
        events = []
        report = cleanup.scan(self.root, large_bytes=5, stale_days=30,
                              progress=lambda *event: events.append(event))
        self.assertEqual(set(self.root.rglob("*")), before)
        self.assertFalse(report.errors)
        self.assertTrue(events)
        self.assertEqual((report.file_count, report.total_bytes), (3, 15))
        self.assertEqual(report.reclaimable_bytes, 5)
        self.assertEqual(report.duplicates[0][0].path, photo)
        self.assertEqual(len(report.large), 3)
        self.assertEqual([f.path for f in report.stale], [photo])
        self.assertEqual([f.path for f in report.empty], [empty])
        self.assertTrue(report.empty[0].is_dir)
        self.assertEqual(report.empty[0].size, 0)
        top = cleanup.scan(self.root, recursive=False)
        self.assertEqual(top.file_count, 1)
        self.assertFalse(top.duplicates)
        self.assertEqual(top.empty, report.empty)

    def test_similar_names_are_not_counted_as_duplicate_bytes(self):
        first = self.put("Folder/Report.PDF", b"first")
        second = self.put("report (2).pdf", b"small")
        third = self.put("Report - 副本 (1).pdf", b"other")
        self.put("copy.txt", b"1")
        self.put("copy - Copy.txt", b"1")
        result = cleanup.scan(self.root)
        self.assertEqual(len(result.duplicates), 1)
        self.assertEqual(len(result.similar), 1)
        self.assertEqual({f.path for f in result.similar[0]}, {first, second, third})
        self.assertEqual(result.reclaimable_bytes, 1)

    def test_idle_by_last_access_or_modification_before_reading_contents(self):
        today, day = 1_800_000_000, 86400
        ages = {"accessed": (1, 100), "modified": (100, 1),
                "older": (80, 60), "newer": (30, 100)}
        for name, (access, modified) in ages.items():
            path = self.put(name, b"same content")
            os.utime(path, (today - access * day, today - modified * day))
        with patch("tidy_desktop.cleanup.time.time_ns", return_value=today * 10**9):
            idle = cleanup.scan(self.root, stale_days=30, by_access=True)
            old = cleanup.scan(self.root, stale_days=30)
        self.assertEqual([f.path.name for f in idle.stale], ["older", "newer"])
        self.assertEqual({f.path.name for f in old.stale}, {"accessed", "older", "newer"})
        item = idle.stale[0]
        self.assertEqual(item.access_ns, (today - 80 * day) * 10**9)
        self.assertEqual(item, replace(item, access_ns=0))
        self.assertEqual(hash(item), hash(replace(item, access_ns=0)))

    def test_top_only_does_not_enumerate_subdirectory_contents(self):
        self.put("nested/sub/file")
        (self.root / "empty").mkdir()
        original = Path.iterdir

        def check_top(path):
            self.assertEqual(path, self.root)
            return original(path)

        with patch.object(Path, "iterdir", check_top):
            result = cleanup.scan(self.root, recursive=False)
        self.assertEqual(result.file_count, 0)
        self.assertEqual([item.path.name for item in result.empty], ["empty"])

    def test_compound_extensions_keep_copy_groups_together(self):
        self.put("Archive.tar.gz", b"original")
        self.put("Archive (1).TAR.GZ", b"new")
        result = cleanup.scan(self.root)
        self.assertEqual(len(result.similar), 1)
        self.assertFalse(result.duplicates)

    def test_size_first_then_hash_then_byte_comparison(self):
        self.put("unique", b"unique")
        with patch.object(Path, "open", side_effect=AssertionError("不应读取唯一大小的文件")):
            self.assertEqual(cleanup.scan(self.root).file_count, 1)
        for name, data in (("a", b"abc"), ("b", b"xyz"), ("c", b"abc")):
            self.put(name, data)
        with patch.object(cleanup._Session, "digest", return_value=b"same"):
            result = cleanup.scan(self.root)
        self.assertEqual([[f.path.name for f in g] for g in result.duplicates], [["a", "c"]])
        self.assertEqual(result.reclaimable_bytes, 3)

    def test_exclude_internal_paths_names_folders_and_links(self):
        self.put(".tidy-desktop/batch.json")
        self.put(".git/config")
        self.put("settings/portrait.png")
        self.put("doc.pdf.part")
        self.put("private/records.txt")
        self.put("草稿01.txt")
        self.put("a.txt")
        linked = self.put("hardlink.txt")
        os.link(linked, self.root / "second.txt")
        protected = Profile("保留", {"文档": (".txt",)}, exclude_files=("草稿*.TXT",),
                            exclude_folders=("PRIVATE",))
        with patch("tidy_desktop.cleanup.config_dir", return_value=self.root / "settings"):
            result = cleanup.scan(self.root, profile=protected, large_bytes=0)
            with self.assertRaises(ValueError):
                cleanup.scan(self.root / "settings")
        self.assertEqual([item.path.name for item in result.large], ["a.txt"])
        self.assertEqual(result.reclaimable_bytes, 0)
        self.assertFalse(result.empty)
        with self.assertRaises(ValueError):
            cleanup.scan(self.root / ".tidy-desktop")
        with self.assertRaises(ValueError):
            cleanup.scan(self.root / "private", profile=protected)

    def test_permission_errors_are_local_to_one_candidate(self):
        bad = self.put("bad.txt")
        self.put("test/a.txt")
        self.put("test/b.txt")
        original = Path.open

        def restricted(path, *args, **kwargs):
            if path == bad:
                raise PermissionError("denied")
            return original(path, *args, **kwargs)

        with patch.object(Path, "open", restricted):
            result = cleanup.scan(self.root, large_bytes=1)
        self.assertEqual(len(result.errors), 1)
        self.assertIn("bad.txt", result.errors[0])
        self.assertEqual(len(result.duplicates[0]), 2)
        item = next(item for item in result.large if item.path == bad)
        self.assertTrue(cleanup.recycle(result, [item], self.send).errors)
        self.send.assert_not_called()

    def test_cancel_partway_through_hashing(self):
        self.put("first.dat")
        self.put("second.dat")
        reading = []

        def progress(phase, count, total):
            if phase == "校验内容":
                reading.append(True)

        def stop():
            if reading:
                reading.append(True)
            return len(reading) >= 6

        with patch.object(cleanup, "_CHUNK", 1):
            result = cleanup.scan(self.root, stop=stop, progress=progress)
        self.assertTrue(result.cancelled)
        with self.assertRaises(ValueError):
            cleanup.recycle(result, [], self.send)
        self.send.assert_not_called()

    def test_recycle_requires_verified_survivor_even_outside_duplicate_view(self):
        self.put("first")
        self.put("second")
        result = cleanup.scan(self.root, large_bytes=1)
        rejected = cleanup.recycle(result, result.large, self.send)
        self.assertTrue(rejected.errors)
        self.assertFalse(rejected.moved)
        self.send.assert_not_called()
        selected = result.large[1:]
        success = cleanup.recycle(result, selected, self.send)
        self.assertEqual(success.moved, selected)
        self.send.assert_called_once_with(selected[0].path)

    def test_download_markers_in_any_order_exclude_the_target(self):
        for index, marker in enumerate((".aria2", ".CRDOWNLOAD", ".lock", ".partial", ".tmp")):
            name = f"data-{index}.zip"
            self.put(name)
            self.put(name + marker)
        self.put("finished.zip")
        result = cleanup.scan(self.root, large_bytes=1)
        self.assertFalse(result.duplicates)
        self.assertEqual([f.path.name for f in result.large], ["finished.zip"])

    def test_download_marker_created_after_scan_blocks_recycle(self):
        self.put("new.bin")
        result = cleanup.scan(self.root, large_bytes=0)
        self.put("new.bin.aria2")
        rejected = cleanup.recycle(result, result.large, self.send)
        self.assertTrue(rejected.errors)
        self.send.assert_not_called()

    @unittest.skipUnless(os.name == "nt", "Windows 文件共享检查")
    def test_active_writer_blocks_scan_and_recycle_with_unchanged_metadata(self):
        file = self.put("open.bin")
        result = cleanup.scan(self.root, large_bytes=0)
        with file.open("ab"):
            self.assertEqual(cleanup.scan(self.root).file_count, 0)
            rejected = cleanup.recycle(result, result.large, self.send)
        self.assertTrue(rejected.errors)
        self.send.assert_not_called()
        self.assertEqual(cleanup.scan(self.root).file_count, 1)

    def test_same_keeper_is_rechecked_between_each_recycle(self):
        for name in ("a", "b", "c"):
            self.put(name)
        result = cleanup.scan(self.root)
        keeper, *copies = result.duplicates[0]

        def begin_download(_):
            self.put(keeper.path.name + ".part")

        report = cleanup.recycle(result, copies, begin_download)
        self.assertEqual(report.moved, (copies[0],))
        self.assertEqual(len(report.errors), 1)

    def test_missing_or_modified_retained_copy_prevents_recycle(self):
        a = self.put("a")
        self.put("b")
        result = cleanup.scan(self.root)
        selected = result.duplicates[0][1:]
        original = a.stat()
        a.write_bytes(b"changed")
        os.utime(a, ns=(original.st_atime_ns, original.st_mtime_ns))
        self.assertTrue(cleanup.recycle(result, selected, self.send).errors)
        a.unlink()
        self.assertTrue(cleanup.recycle(result, selected, self.send).errors)
        self.send.assert_not_called()

    def test_nonempty_or_changed_items_are_not_sent(self):
        original = self.put("file.bin")
        (self.root / "folder").mkdir()
        result = cleanup.scan(self.root, large_bytes=1)
        self.put("folder/.hidden")
        original.write_bytes(b"new contents")
        failure = cleanup.recycle(result, result.large + result.empty, self.send)
        self.assertEqual(len(failure.errors), 2)
        self.send.assert_not_called()

    def test_reject_duplicate_or_unlisted_selection(self):
        self.put("entry")
        result = cleanup.scan(self.root, large_bytes=1)
        selected = result.large[0]
        with self.assertRaises(ValueError):
            cleanup.recycle(result, [selected, replace(selected, path=self.root.parent / "x")], self.send)
        with self.assertRaises(ValueError):
            cleanup.recycle(result, [selected, selected], self.send)
        self.send.assert_not_called()

    def test_recycle_failure_and_cancel_never_fall_back_to_delete(self):
        self.put("entry")
        self.put("different", b"another size")
        result = cleanup.scan(self.root, large_bytes=1)
        self.send.side_effect = [OSError("Unavailable"), False]
        failed = cleanup.recycle(result, result.large, self.send)
        self.assertEqual(len(failed.errors), 2)
        self.assertTrue(all(item.path.exists() for item in result.large))
        moved = []
        paused = cleanup.recycle(result, result.large, moved.append, stop=lambda: bool(moved))
        self.assertTrue(paused.cancelled)
        self.assertEqual(moved, [result.large[0].path])
        self.assertEqual(paused.moved, result.large[:1])

    def test_recycle_uses_selection_snapshot_only(self):
        self.put("one")
        self.put("two", b"new")
        result = cleanup.scan(self.root, large_bytes=0)
        names = [result.large[0]]

        def send(_path):
            names.append(result.large[1])

        report = cleanup.recycle(result, names, send)
        self.assertEqual(report.moved, result.large[:1])

    def test_reject_replaced_root_and_invalid_thresholds(self):
        self.put("a.txt")
        result = cleanup.scan(self.root, large_bytes=1)
        self.root.rename(self.root.parent / "previous")
        self.root.mkdir()
        with self.assertRaises(ValueError):
            cleanup.recycle(result, result.large, self.send)
        self.send.assert_not_called()
        for kwargs in ({"large_bytes": -1}, {"stale_days": True}, {"stale_days": 1.5}):
            with self.assertRaises(ValueError):
                cleanup.scan(self.root, **kwargs)

    def test_links_and_windows_hidden_files_are_skipped(self):
        link, hidden = self.put("link.txt"), self.put("hidden.txt")
        original = Path.lstat

        def special(path):
            if path == link:
                return SimpleNamespace(st_mode=stat.S_IFLNK)
            if path == hidden:
                return SimpleNamespace(st_mode=stat.S_IFREG, st_file_attributes=stat.FILE_ATTRIBUTE_HIDDEN)
            return original(path)

        with patch.object(Path, "lstat", special):
            result = cleanup.scan(self.root)
        self.assertEqual(result.file_count, 0)

    @unittest.skipUnless(os.name == "nt", "Windows 目录联接")
    def test_replaced_folder_with_junction_does_not_escape_root(self):
        from _winapi import CreateJunction

        path = self.put("outer/inner/file.bin")
        result = cleanup.scan(self.root, large_bytes=1)
        junction, outside = self.root / "outer", self.root.parent / "outside"
        junction.rename(outside)
        CreateJunction(str(outside), str(junction))
        self.addCleanup(os.rmdir, junction)
        self.assertFalse(cleanup.scan(self.root).file_count)
        with self.assertRaises(ValueError):
            cleanup.scan(path.parent)
        self.assertTrue(cleanup.recycle(result, result.large, self.send).errors)
        self.send.assert_not_called()
