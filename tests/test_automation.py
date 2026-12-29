"""全部任务、文件、运行记录和配置均位于测试临时目录中。"""

from dataclasses import replace
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tidy_desktop import automation as auto
from tidy_desktop import core, files, profiles


class AutomationTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        mock = patch.dict(os.environ, LOCALAPPDATA=str(self.root), XDG_CONFIG_HOME=str(self.root))
        mock.start()
        self.addCleanup(mock.stop)
        self.config = files.config_dir()
        self.folder = self.root / "测试"
        self.folder.mkdir()
        self.start = datetime(2026, 1, 5, 9, 0)  # 周一
        self.task = auto.Task(self.folder, enabled=True)
        self.engine = auto.Engine()

    def tick(self, seconds, *tasks, stop=None):
        return self.engine.tick(tasks or (self.task,), self.start + timedelta(seconds=seconds), stop)

    def test_default_off_and_missing_config_no_side_effects(self):
        self.assertEqual(auto.load_tasks(), ())
        self.assertFalse(auto.Task(self.folder).enabled)
        self.assertFalse(self.tick(0, auto.Task(self.folder)))
        self.assertFalse(self.config.exists())
        self.assertFalse(list(self.folder.iterdir()))

    def test_atomic_config_and_corruption(self):
        second = auto.Task(self.root / "归档", mode="weekly", weekday=2, hour=14)
        auto.save_tasks([self.task, second])
        self.assertEqual(auto.load_tasks(), (self.task, second))
        with patch("tidy_desktop.automation.os.fsync", side_effect=OSError("full")):
            with self.assertRaises(OSError):
                auto.save_tasks([])
        self.assertEqual(auto.load_tasks(), (self.task, second))
        path = self.config / "tasks.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data[0]["enabled"] = "false"
        for value in ("{", '[{"a":1,"a":2}]', "{}", "[{}]", json.dumps(data)):
            path.write_text(value, encoding="utf-8")
            with self.assertRaises(ValueError):
                auto.load_tasks()

    def test_invalid_settings_and_overlapping_active_tasks(self):
        for options in (dict(mode="sometimes"), dict(enabled=1), dict(profile=" "),
                        dict(minute=60), dict(hour=-1), dict(weekday=True),
                        dict(folder=Path("relative")), dict(folder=Path(self.root.anchor)),
                        dict(folder=self.folder / ".tidy-desktop" / "test"),
                        dict(folder=self.config), dict(folder=self.config / "nested")):
            with self.subTest(options=options), self.assertRaises(ValueError):
                auto.validate_tasks([replace(self.task, **options)])
        for folder in (self.folder, self.folder.parent, self.folder / "sub"):
            with self.assertRaises(ValueError):
                auto.validate_tasks([self.task, replace(self.task, folder=folder)])
        self.assertFalse(self.config.exists())

    def test_lease_rejects_concurrent_owner_and_releases_on_error(self):
        with self.assertRaises(ValueError):
            with auto.task_lease():
                with self.assertRaises(OSError):
                    with auto.task_lease():
                        self.fail("already locked")
                raise ValueError("close")
        with auto.task_lease():
            self.assertTrue((self.config / "automation.lock").is_file())
        with self.assertRaises(OSError):
            with auto.task_lease(self.folder):
                self.fail("invalid lock")

    def test_watch_requires_stability_and_only_moves_changes(self):
        old = self.folder / "old.jpg"
        old.touch()
        self.assertFalse(self.tick(0))
        new = self.folder / "new.pdf"
        new.write_bytes(b"a")
        self.assertFalse(self.tick(5))
        new.write_bytes(b"abc")
        self.assertFalse(self.tick(34))
        self.assertFalse(self.tick(63))
        self.assertFalse((self.folder / ".tidy-desktop").exists())
        self.assertEqual(self.tick(64), (auto.Event(self.task, 1),))
        self.assertTrue(old.exists())
        self.assertEqual((self.folder / "文档/new.pdf").read_bytes(), b"abc")
        self.assertFalse(self.tick(65))
        old.write_bytes(b"changed")
        self.assertFalse(self.tick(68))
        self.assertEqual(self.tick(98), (auto.Event(self.task, 1),))
        self.assertEqual(len(core.list_history(self.folder)), 2)
        self.assertFalse(core.undo_last(self.folder).errors)
        self.engine.reset()
        self.assertFalse(self.tick(99))
        self.assertFalse(self.tick(130))
        self.assertTrue(old.exists())

    def test_partial_download_sidecars_and_subfolders(self):
        path = self.folder / "clip.mp4"
        path.touch()
        marker = self.folder / "clip.mp4.aria2"
        marker.touch()
        self.tick(0)
        (self.folder / "pending.pdf.crdownload").touch()
        (self.folder / "sub").mkdir()
        nested = self.folder / "sub/stay.pdf"
        nested.touch()
        self.assertFalse(self.tick(3))
        self.assertFalse(self.tick(43))
        self.assertTrue(path.exists())
        marker.unlink()
        self.assertFalse(self.tick(46))
        self.assertEqual(self.tick(76)[0].moved, 1)
        self.assertTrue(nested.exists())

    def test_new_download_marker_cancels_old_wait(self):
        self.tick(0)
        path = self.folder / "video.mp4"
        path.touch()
        self.tick(1)
        marker = self.folder / "video.mp4.aria2"
        marker.touch()
        self.assertFalse(self.tick(31))
        marker.unlink()
        self.assertFalse(self.tick(35))
        self.assertFalse(self.tick(64))
        self.assertEqual(self.tick(65)[0].moved, 1)

    def test_restore_suppresses_only_restored_items(self):
        original = self.folder / "a.pdf"
        original.touch()
        core.apply_plan(core.preview(self.folder))
        other = self.root / "second"
        other.mkdir()
        tasks = (self.task, auto.Task(other, enabled=True))
        self.tick(0, *tasks)
        (self.folder / "b.pdf").touch()
        (other / "c.pdf").touch()
        self.tick(1, *tasks)
        self.engine.restored(core.undo_last(self.folder).moved)
        self.assertEqual([e.moved for e in self.tick(31, *tasks)], [1, 1])
        self.assertFalse(self.tick(70, *tasks))
        self.assertTrue(original.exists())
        original.write_bytes(b"changed")
        self.tick(71, *tasks)
        self.assertEqual(self.tick(101, *tasks)[0].moved, 1)

    @unittest.skipUnless(os.name == "nt", "Windows junctions")
    def test_linked_directories_do_not_redirect_tasks_or_configuration(self):
        from _winapi import CreateJunction

        target = self.root / "target"
        target.mkdir()
        link = self.root / "redirect"
        CreateJunction(str(target), str(link))
        self.addCleanup(os.rmdir, link)
        with self.assertRaises(ValueError):
            auto.save_tasks([self.task], link / "settings.json")
        with self.assertRaises(OSError):
            with auto.task_lease(link / "lock"):
                self.fail("unsafe lock")
        self.assertFalse(list(target.iterdir()))
        nested = target / "nested"
        nested.mkdir()
        task = replace(self.task, folder=link / "nested")
        self.assertTrue(self.tick(0, task)[0].errors)
        path = nested / "test.pdf"
        path.touch()
        self.tick(2, task)
        self.tick(35, task)
        self.assertTrue(path.exists())

    @unittest.skipUnless(os.name == "nt", "Windows share modes")
    def test_writer_stays_open(self):
        self.tick(0)
        path = self.folder / "stream.mp4"
        with path.open("wb"):
            self.assertFalse(self.tick(5))
            self.assertFalse(self.tick(36))
            self.assertTrue(path.exists())
        self.assertFalse(self.tick(60))
        self.assertEqual(self.tick(66)[0].moved, 1)

    def test_new_folder_identity_and_disabled_task_reset_baselines(self):
        self.tick(0)
        self.folder.rename(self.root / "original")
        self.folder.mkdir()
        original = self.folder / "keep.pdf"
        original.touch()
        self.assertFalse(self.tick(10))
        self.assertFalse(self.tick(45))
        self.engine.retain([replace(self.task, enabled=False)])
        second = self.folder / "next.pdf"
        second.touch()
        self.assertFalse(self.tick(55))
        self.assertFalse(self.tick(95))
        self.assertTrue(original.exists() and second.exists())

    def test_pause_and_late_stop_do_not_move_files(self):
        self.tick(0)
        path = self.folder / "stay.pdf"
        path.touch()
        self.tick(5)
        self.assertFalse(self.tick(35, stop=lambda: True))
        checks = iter((False, True))
        self.assertFalse(self.tick(40, stop=lambda: next(checks)))
        self.assertTrue(path.exists())
        self.assertEqual(self.tick(45)[0].moved, 1)

    def test_daily_runs_once_across_restart_and_clock_rollback(self):
        self.task = replace(self.task, mode="daily")
        path = self.folder / "fresh.pdf"
        path.touch()
        self.assertFalse(self.tick(-60))
        self.assertFalse(self.tick(1))
        self.assertFalse(self.tick(25))
        self.assertEqual(self.tick(31)[0].moved, 1)
        path.touch()
        self.engine = auto.Engine()
        for seconds in (40, 75, -86400, -86350, 86399, 86400):
            self.assertFalse(self.tick(seconds))
        self.assertTrue(path.exists())
        self.assertEqual(self.tick(86430)[0].moved, 1)
        self.assertTrue((self.folder / "文档/fresh (1).pdf").exists())

    def test_weekly_only_runs_on_due_day_and_skips_changing_files(self):
        self.task = replace(self.task, mode="weekly", weekday=1)
        path = self.folder / "a.txt"
        path.touch()
        stable = self.folder / "b.pdf"
        stable.touch()
        self.assertFalse(self.tick(30))
        self.assertFalse(self.tick(60))
        self.assertFalse(self.tick(86400))
        path.write_bytes(b"in progress")
        self.assertEqual(self.tick(86435)[0].moved, 1)
        self.assertTrue(path.exists())
        self.assertFalse(stable.exists())
        self.assertFalse(self.tick(86500))

    def test_corrupt_schedule_record_fails_closed(self):
        self.task = replace(self.task, mode="daily")
        path = self.folder / "a.pdf"
        path.touch()
        self.config.mkdir()
        state = self.config / "runs.json"
        state.write_text("{", encoding="utf-8")
        self.tick(0)
        self.assertTrue(self.tick(30)[0].errors)
        self.assertTrue(path.exists())
        self.assertEqual(state.read_text(encoding="utf-8"), "{")

    def test_missing_profile_does_not_fall_back_or_block_other_tasks(self):
        other = self.root / "B"
        other.mkdir()
        broken = auto.Task(other, profile="missing", enabled=True)
        tasks = (broken, self.task)
        self.assertTrue(self.tick(0, *tasks)[0].errors)
        (self.folder / "a.pdf").touch()
        path = other / "b.pdf"
        path.touch()
        self.assertFalse(self.tick(4, *tasks))
        self.assertEqual(self.tick(34, *tasks), (auto.Event(self.task, 1),))
        self.assertTrue(path.exists())
        profiles.save_profiles(profiles.default_path(), [profiles.Profile("missing", {"测试": ("pdf",)})])
        self.assertFalse(self.tick(39, *tasks))
        self.assertFalse(self.tick(70, *tasks))
        self.assertTrue(path.exists())

    def test_profile_exclusions_and_custom_route(self):
        profile = profiles.Profile("专用", {"资料": (".pdf",)}, exclude_files=("草稿*",))
        profiles.save_profiles(profiles.default_path(), [profile])
        self.task = replace(self.task, profile=profile.name)
        self.tick(0)
        for name in ("草稿.pdf", "报告.pdf", "保留.png", ".hidden.pdf"):
            (self.folder / name).touch()
        self.tick(1)
        self.assertEqual(self.tick(31)[0].moved, 1)
        self.assertTrue((self.folder / "资料/报告.pdf").exists())
        self.assertFalse(self.tick(65))
