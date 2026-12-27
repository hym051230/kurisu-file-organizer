"""Exercise complete organize/undo cycles inside disposable directories."""

from datetime import datetime
import json
import os
from pathlib import Path
import stat
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tidy_desktop import history, profiles
from tidy_desktop.core import apply_plan, list_history, preview, undo_batch, undo_last


class OrganizerTests(unittest.TestCase):
    nested = profiles.Profile(
        "归档", {}, archive="year_month",
        smart=(profiles.SmartRule("项目/文稿/定稿", profiles.Group(
            "all", (profiles.Condition("min_size", "0"),)
        )),),
    )

    def setUp(self):
        sandbox = TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.root = Path(sandbox.name).resolve() / "inbox"
        self.root.mkdir()

    def put(self, name, data=b"sample"):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def link(self, name, target):
        path = self.root / name
        try:
            path.symlink_to(target, target_is_directory=target.is_dir())
        except (OSError, NotImplementedError):
            # Restricted Windows accounts may create junctions but not symlinks.
            if target.is_dir():
                path.mkdir()
            else:
                path.touch()
            lstat = Path.lstat

            def simulated_link(file):
                if file == path:
                    return SimpleNamespace(st_mode=stat.S_IFLNK)
                return lstat(file)

            replacement = patch.object(Path, "lstat", simulated_link)
            replacement.start()
            self.addCleanup(replacement.stop)

    def junction(self, name):
        # Windows junctions can be exercised without symlink privileges.
        from _winapi import CreateJunction

        target = self.root.parent / "outside"
        target.mkdir()
        link = self.root / name
        CreateJunction(str(target), str(link))
        self.addCleanup(os.rmdir, link)
        return target

    def test_preview_is_read_only_and_top_level_only(self):
        photo = self.put("b.JPG")
        doc = self.put("A.pdf")
        for name in (".private.jpg", "nested/c.pdf", "draft.tmp", "app.lnk", "x.zzz"):
            self.put(name)
        before = set(self.root.rglob("*"))
        plan = preview(self.root)
        self.assertFalse(plan.errors)
        self.assertEqual(set(self.root.rglob("*")), before)
        self.assertEqual(
            [(i.source, i.target) for i in plan.items],
            [(doc, self.root / "文档/A.pdf"), (photo, self.root / "图片/b.JPG")],
        )

    def test_missing_directory_is_not_created(self):
        missing = self.root / "missing"
        with self.assertRaises((ValueError, OSError)):
            preview(missing)
        self.assertFalse(missing.exists())

    def test_custom_rules_replace_defaults(self):
        self.put("a.pdf")
        source = self.put("b.ABC")
        plan = preview(self.root, {"分类": (".abc",)})
        self.assertEqual(len(plan.items), 1)
        self.assertEqual(plan.items[0].source, source)
        self.assertEqual(plan.items[0].target, self.root / "分类/b.ABC")

    def test_nested_profile_preserves_extensionless_files_and_history(self):
        source = self.put("README")
        instant = datetime(2024, 3, 10, 12).timestamp()
        os.utime(source, (instant, instant))
        old = self.put("项目/文稿/定稿/2024/03/README", b"old")
        plan = preview(self.root, profile=self.nested)
        self.assertFalse(plan.errors)
        target = old.parent / "README (1)"
        self.assertEqual(plan.items[0].target, target)
        self.assertFalse(apply_plan(plan).errors)
        self.assertEqual(target.read_bytes(), b"sample")
        batch, = list_history(self.root)
        self.assertEqual(batch.items, plan.items)
        self.assertFalse(undo_batch(self.root, batch.id).errors)
        self.assertEqual(source.read_bytes(), b"sample")
        self.assertEqual(old.read_bytes(), b"old")

    def test_profile_excludes_rules_store_hidden_and_temporary_files(self):
        store = self.put("profiles.json")
        rules = self.put("rules.json")
        self.put(".hidden")
        self.put("unfinished.tmp")
        source = self.put("note.txt")
        with patch.object(profiles, "default_path", return_value=store):
            plan = preview(self.root, profile=self.nested, exclude=rules)
        self.assertEqual([i.source for i in plan.items], [source])
        self.assertFalse((self.root / "项目").exists())

    def test_intermediate_link_blocks_preview_and_creation(self):
        source = self.put("a.pdf")
        plan = preview(self.root, profile=self.nested)
        (self.root / "项目").mkdir()
        outside = self.root.parent / "outside"
        outside.mkdir()
        self.link("项目/文稿", outside)
        self.assertTrue(preview(self.root, profile=self.nested).errors)
        self.assertTrue(apply_plan(plan).errors)
        self.assertTrue(source.exists())
        self.assertEqual(list(outside.iterdir()), [])

    def test_old_one_level_journal_remains_undoable(self):
        source = self.put("a.jpg")
        item, = preview(self.root).items
        item.target.parent.mkdir()
        source.rename(item.target)
        legacy = [["a.jpg", "图片", "a.jpg", item.stamp]]
        self.put(f"{history.HISTORY}/batch-00000000000000000001.json",
                 json.dumps(legacy).encode("utf-8"))
        self.assertEqual(list_history(self.root)[0].items, (item,))
        self.assertFalse(undo_last(self.root).errors)
        self.assertTrue(source.exists())

    def test_collision_reserves_existing_and_planned_names(self):
        old = self.put("文档/a.pdf", b"old")
        self.put("a (1).pdf", b"first")
        self.put("a.pdf", b"second")
        report = apply_plan(preview(self.root))
        self.assertFalse(report.errors)
        self.assertEqual(len(report.moved), 2)
        self.assertEqual(old.read_bytes(), b"old")
        self.assertEqual((old.parent / "a (1).pdf").read_bytes(), b"first")
        self.assertEqual((old.parent / "a (2).pdf").read_bytes(), b"second")

    def test_collision_keeps_the_matched_compound_suffix(self):
        existing = self.put("压缩包/photos.2026.TAR.GZ", b"old")
        archive = self.put("photos.2026.TAR.GZ", b"original")
        moved = apply_plan(preview(self.root)).moved
        self.assertEqual(moved[0].target.name, "photos.2026 (1).TAR.GZ")
        self.assertFalse(undo_last(self.root).errors)
        self.assertEqual(archive.read_bytes(), b"original")
        self.assertEqual(existing.read_bytes(), b"old")

    def test_empty_plan_does_not_leave_metadata(self):
        other = self.put("remaining.unknown")
        self.assertFalse(apply_plan(preview(self.root)).moved)
        self.assertEqual(list(self.root.iterdir()), [other])

    def test_never_organize_undo_metadata(self):
        source = self.put("note.txt")
        apply_plan(preview(self.root))
        with self.assertRaises(ValueError):
            preview(self.root / history.HISTORY, {"配置": (".json",)})
        self.assertEqual(undo_last(self.root).moved[0].target, source)

    def test_reject_invalid_size_in_history(self):
        self.put("item.txt")
        item = apply_plan(preview(self.root)).moved[0]
        path = history.latest(self.root / history.HISTORY)
        rows = json.loads(path.read_text(encoding="utf-8"))
        for size in (-1, 2**1000):
            rows[0][3][2] = size
            path.write_text(json.dumps(rows), encoding="utf-8")
            with self.assertRaises(ValueError):
                undo_last(self.root)
            self.assertTrue(item.target.exists())

    def test_stale_plan_leaves_changed_files_alone_and_continues(self):
        changed = self.put("a.jpg")
        occupied = self.put("b.pdf")
        good = self.put("c.jpg")
        plan = preview(self.root)
        changed.write_bytes(b"changed after preview")
        existing = self.put("文档/b.pdf", b"new occupant")
        report = apply_plan(plan)
        self.assertTrue(report.errors)
        self.assertEqual([i.source for i in report.moved], [good])
        self.assertEqual(changed.read_bytes(), b"changed after preview")
        self.assertEqual(occupied.read_bytes(), b"sample")
        self.assertEqual(existing.read_bytes(), b"new occupant")
        self.assertFalse(good.exists())
        self.assertEqual((self.root / "图片/c.jpg").read_bytes(), b"sample")

    def test_undo_restores_one_batch_at_a_time(self):
        first = self.put("a.jpg")
        apply_plan(preview(self.root))
        second = self.put("b.pdf")
        apply_plan(preview(self.root))
        self.assertEqual(len(undo_last(self.root).moved), 1)
        self.assertFalse(first.exists())
        self.assertTrue(second.exists())
        self.assertEqual(len(undo_last(self.root).moved), 1)
        self.assertTrue(first.exists())
        self.assertFalse(undo_last(self.root).moved)

    def test_progress_counts_failures_but_not_unselected_files(self):
        a, b, _ = (self.put(name) for name in ("a.jpg", "b.jpg", "c.jpg"))
        plan = preview(self.root)
        a.unlink()
        events = []

        def progress(done, total):
            events.append((done, total))

        apply_plan(plan, progress=progress)
        self.assertEqual(events, [(1, 3), (2, 3), (3, 3)])
        events.clear()
        batch, = list_history(self.root)
        b.write_bytes(b"conflict")
        undo_batch(self.root, batch.id, batch.items[:1], progress=progress)
        self.assertEqual(events, [(1, 1)])
        events.clear()
        undo_last(self.root, progress=progress)
        self.assertEqual(events, [(1, 2), (2, 2)])

    def test_browsing_history_never_creates_metadata(self):
        self.assertEqual(list_history(self.root), ())
        self.assertEqual(list(self.root.iterdir()), [])
        source = self.put("a.jpg")
        mtime = source.stat().st_mtime_ns
        items = apply_plan(preview(self.root)).moved
        lock = self.root / history.HISTORY / "lock"
        lock.unlink()
        batch, = list_history(self.root)
        self.assertFalse(lock.exists())
        self.assertEqual(batch.items, items)
        self.assertEqual(batch.items[0].mtime_ns, mtime)
        self.assertRegex(batch.id, r"^batch-[0-9]{20}$")
        self.assertIsInstance(batch.timestamp, float)

    def test_undo_older_selection_preserves_conflicts_and_other_batches(self):
        a, b, c = (self.put(name) for name in ("a.jpg", "b.jpg", "c.jpg"))
        apply_plan(preview(self.root))
        d = self.put("d.jpg")
        apply_plan(preview(self.root))
        newest, older = list_history(self.root)
        self.assertGreaterEqual(newest.timestamp, older.timestamp)
        b.write_bytes(b"occupied")
        report = undo_batch(self.root, older.id, older.items[:2])
        self.assertEqual(report.skipped, 1)
        self.assertEqual(len(report.errors), 1)
        self.assertEqual([i.target for i in report.moved], [a])
        self.assertFalse(c.exists() or d.exists())
        self.assertEqual(b.read_bytes(), b"occupied")
        current, pending = list_history(self.root)
        self.assertEqual(current, newest)
        self.assertEqual(pending.items, older.items[1:])
        b.unlink()
        self.assertEqual(len(undo_batch(self.root, older.id).moved), 2)
        self.assertEqual(list_history(self.root), (newest,))

    def test_stale_or_duplicate_selection_rejected_before_any_move(self):
        a = self.put("a.jpg")
        b = self.put("b.jpg")
        apply_plan(preview(self.root))
        batch, = list_history(self.root)
        self.assertFalse(undo_batch(self.root, batch.id, ()).moved)
        self.assertFalse(a.exists() or b.exists())
        undo_batch(self.root, batch.id, batch.items[:1])
        for selection in (batch.items, [batch.items[1]] * 2):
            with self.assertRaises(ValueError):
                undo_batch(self.root, batch.id, selection)
            self.assertFalse(b.exists())
        undo_last(self.root)
        with self.assertRaises(ValueError):
            undo_batch(self.root, batch.id)

    def test_batch_identifier_cannot_be_a_path(self):
        self.put("a.jpg")
        apply_plan(preview(self.root))
        batch, = list_history(self.root)
        for invalid in ("", f"../{history.HISTORY}/{batch.id}", batch.id + ".json"):
            with self.assertRaises(ValueError):
                undo_batch(self.root, invalid)
        self.assertEqual(list_history(self.root), (batch,))

    def test_partial_undo_keeps_only_conflicts_for_retry(self):
        original = self.put("a.jpg", b"original")
        other = self.put("b.pdf")
        apply_plan(preview(self.root))
        original.write_bytes(b"replacement")
        report = undo_last(self.root)
        self.assertTrue(report.errors)
        self.assertEqual(len(report.moved), 1)
        self.assertTrue(other.exists())
        self.assertEqual(original.read_bytes(), b"replacement")
        self.assertEqual((self.root / "图片/a.jpg").read_bytes(), b"original")
        original.unlink()
        retry = undo_last(self.root)
        self.assertFalse(retry.errors)
        self.assertEqual(len(retry.moved), 1)
        self.assertEqual(original.read_bytes(), b"original")

    def test_undo_leaves_edited_destination_in_place(self):
        source = self.put("a.jpg")
        target = apply_plan(preview(self.root)).moved[0].target
        target.write_bytes(b"edited after moving")
        report = undo_last(self.root)
        self.assertTrue(report.errors)
        self.assertFalse(source.exists())
        self.assertEqual(target.read_bytes(), b"edited after moving")

    def test_corrupt_or_escaping_history_stops_before_any_move(self):
        self.put("a.jpg")
        self.put("b.pdf")
        items = apply_plan(preview(self.root)).moved
        batch = history.latest(self.root / history.HISTORY)
        rows = json.loads(batch.read_text(encoding="utf-8"))
        cases = ["["]
        for unsafe in ("../outside", [], ["a", "."], ["..", "folder"],
                       ["a", ".tidy-desktop"], ["a/b"], ["x"] * 6):
            rows[1][1] = unsafe
            cases.append(json.dumps(rows))
        for data in cases:
            with self.subTest(data=data):
                batch.write_text(data, encoding="utf-8")
                with self.assertRaises(ValueError):
                    list_history(self.root)
                with self.assertRaises(ValueError):
                    undo_last(self.root)
                self.assertTrue(all(i.target.exists() for i in items))
                self.assertEqual(batch.read_text(encoding="utf-8"), data)

    def test_locked_directory_prevents_apply(self):
        source = self.put("a.jpg")
        plan = preview(self.root)
        with history.session(self.root, create=True):
            with self.assertRaises(OSError):
                apply_plan(plan)
            with self.assertRaises(OSError):
                list_history(self.root)
        self.assertTrue(source.exists())
        self.assertEqual(len(apply_plan(plan).moved), 1)

    def test_journal_write_failure_aborts_before_moving(self):
        source = self.put("a.jpg")
        plan = preview(self.root)
        with patch.object(history.os, "fsync", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                apply_plan(plan)
        self.assertTrue(source.exists())
        self.assertFalse(plan.items[0].target.exists())
        self.assertIsNone(history.latest(self.root / history.HISTORY))

    def test_undo_recovers_after_an_interrupted_batch(self):
        a, b = self.put("a.jpg"), self.put("b.jpg")
        plan = preview(self.root)
        with history.session(self.root, create=True) as directory:
            history.save(history.new_batch(directory), plan.items)
        plan.items[0].target.parent.mkdir()
        a.rename(plan.items[0].target)
        result = undo_last(self.root)
        self.assertEqual(len(result.moved), 1)
        self.assertFalse(result.errors)
        self.assertTrue(a.exists() and b.exists())

    @unittest.skipUnless(os.name == "nt", "Windows junctions")
    def test_destination_swapped_for_junction_after_preview(self):
        source = self.put("a.jpg")
        plan = preview(self.root)
        outside = self.junction("图片")
        self.assertTrue(apply_plan(plan).errors)
        self.assertTrue(source.exists())
        self.assertEqual(list(outside.iterdir()), [])

    @unittest.skipUnless(os.name == "nt", "Windows junctions")
    def test_intermediate_junction_blocks_nested_undo(self):
        source = self.put("a.jpg")
        item, = apply_plan(preview(self.root, profile=self.nested)).moved
        parent = self.root / "项目/文稿"
        staged = self.root / "staged"
        parent.rename(staged)
        outside = self.junction("项目/文稿")
        (staged / "定稿").rename(outside / "定稿")
        self.assertTrue(undo_last(self.root).errors)
        self.assertTrue((outside / item.target.relative_to(parent)).exists())
        self.assertFalse(source.exists())

    @unittest.skipUnless(os.name == "nt", "Windows junctions")
    def test_junction_cannot_redirect_history(self):
        source = self.put("a.jpg")
        plan = preview(self.root)
        outside = self.junction(history.HISTORY)
        with self.assertRaises(ValueError):
            list_history(self.root)
        with self.assertRaises(ValueError):
            apply_plan(plan)
        with self.assertRaises(ValueError):
            undo_last(self.root)
        self.assertTrue(source.exists())
        self.assertEqual(list(outside.iterdir()), [])
        batch = self.root / history.HISTORY / "batch-00000000000000000001.json"
        protected = outside / batch.name
        protected.write_bytes(b"unrelated")
        with self.assertRaises(ValueError):
            history.save(batch, ())
        self.assertEqual(protected.read_bytes(), b"unrelated")

    @unittest.skipUnless(os.name == "nt", "Windows junctions")
    def test_undo_rejects_swapped_folder_even_if_file_identity_matches(self):
        source = self.put("a.jpg")
        apply_plan(preview(self.root))
        batch, = list_history(self.root)
        folder = self.root / "图片"
        staged = self.root / "staged"
        folder.rename(staged)
        outside = self.junction("图片")
        (staged / "a.jpg").rename(outside / "a.jpg")
        self.assertTrue(undo_batch(self.root, batch.id, batch.items).errors)
        self.assertTrue((outside / "a.jpg").exists())
        self.assertFalse(source.exists())
        self.assertEqual(list_history(self.root), (batch,))

    def test_symlink_source_is_ignored(self):
        outside = self.root.parent / "outside.jpg"
        outside.write_bytes(b"outside")
        self.link("a.jpg", outside)
        self.assertFalse(preview(self.root).items)

    def test_destination_swapped_for_link_after_preview(self):
        outside = self.root.parent / "outside"
        outside.mkdir()
        source = self.put("a.jpg")
        plan = preview(self.root)
        self.link("图片", outside)
        report = apply_plan(plan)
        self.assertTrue(report.errors)
        self.assertTrue(source.exists())
        self.assertEqual(list(outside.iterdir()), [])
