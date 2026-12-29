import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tidy_desktop import recycle_bin as rb


class RecycleTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.path = self.root / "sample.txt"
        self.path.write_bytes(b"source")
        self.guard = rb._Guard(self.path, rb._stamp(self.path))

    def test_reject_permanent_delete_and_repeated_calls(self):
        self.assertEqual(self.guard.before(None, 0, None), rb._ABORT)
        self.assertEqual(self.guard.before(None, rb._RECYCLE, None), 0)
        self.assertEqual(self.guard.before(None, rb._RECYCLE, None), rb._ABORT)
        self.assertTrue(self.path.exists())

    def test_reject_changed_item_and_new_folder_contents(self):
        self.path.write_bytes(b"modified")
        self.assertEqual(self.guard.before(None, rb._RECYCLE, None), rb._ABORT)
        folder = self.root / "empty"
        folder.mkdir()
        guard = rb._Guard(folder, rb._stamp(folder))
        (folder / "new").touch()
        self.assertEqual(guard.before(None, rb._RECYCLE, None), rb._ABORT)

    def test_require_post_operation_confirmation(self):
        self.guard.before(None, rb._RECYCLE, None)
        self.guard.after(None, 0, None, 0, None)
        self.assertFalse(self.guard.recycled)
        self.guard.after(None, 0, None, -1, 1)
        self.assertFalse(self.guard.recycled)
        self.guard.after(None, rb._RECYCLE, None, 0, 1)
        self.assertTrue(self.guard.recycled)

    def test_no_fallback_for_unsupported_platform(self):
        with patch.object(rb, "supported", return_value=False), self.assertRaises(OSError):
            rb.send(self.path)
        self.assertTrue(self.path.exists())

    @unittest.skipUnless(rb.supported(), "Windows Shell")
    def test_native_queue_without_executing(self):
        # 只向 Shell 队列添加临时样本，在执行系统操作前截断。
        with patch.object(rb, "_perform") as perform:
            rb._submit(self.path, self.guard)
        perform.assert_called_once()
        self.assertEqual(self.guard.refs, 1)
        self.assertTrue(self.path.exists())

    @unittest.skipUnless(rb.supported(), "Windows Shell")
    def test_abort_hresult_and_unsupported_drive_leave_file_intact(self):
        with patch.object(rb.c, "WinDLL") as api, patch.object(rb, "_submit") as submit:
            api.return_value.GetDriveTypeW.return_value = 2
            with self.assertRaises(OSError):
                rb.send(self.path)
            submit.assert_not_called()
            api.return_value.GetDriveTypeW.return_value = 3
            submit.side_effect = OSError("cancelled")
            with self.assertRaises(OSError):
                rb.send(self.path)
        self.assertEqual(self.path.read_bytes(), b"source")
