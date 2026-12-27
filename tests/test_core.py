"""Exercise complete organize/undo cycles inside disposable directories."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tidy_desktop import history
from tidy_desktop.core import apply_plan, preview, undo_last


class OrganizerTests(unittest.TestCase):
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
        try:
            (self.root / name).symlink_to(target, target_is_directory=target.is_dir())
        except (OSError, NotImplementedError):
            self.skipTest("Creating symbolic links is unavailable on this system")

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
        rows[1][1] = "../outside"
        for data in ("[", json.dumps(rows)):
            with self.subTest(data=data):
                batch.write_text(data, encoding="utf-8")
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
    def test_junction_cannot_redirect_history(self):
        source = self.put("a.jpg")
        plan = preview(self.root)
        outside = self.junction(history.HISTORY)
        with self.assertRaises(ValueError):
            apply_plan(plan)
        with self.assertRaises(ValueError):
            undo_last(self.root)
        self.assertTrue(source.exists())
        self.assertEqual(list(outside.iterdir()), [])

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
