import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tidy_desktop import __main__ as cli


class CommandLineTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def run_cli(self, *args, status=0):
        proc = subprocess.run(
            [sys.executable, "-B", "-m", "tidy_desktop", self.root, *args],
            cwd=Path(__file__).resolve().parents[1],
            capture_output=True,
            encoding="utf-8",
            timeout=20,
        )
        self.assertEqual(proc.returncode, status, proc.stderr + proc.stdout)
        self.assertNotIn("Traceback", proc.stderr)
        return proc

    def test_no_args_opens_gui(self):
        with patch.object(cli, "_launch_gui", return_value=0) as launch:
            self.assertEqual(cli.main([]), 0)
            launch.assert_called_once_with()

    def test_preview_is_read_only_and_uses_relative_paths(self):
        source = self.root / "测试.png"
        source.touch()
        proc = self.run_cli()
        self.assertIn("仅预览", proc.stdout)
        self.assertIn("测试.png", proc.stdout)
        self.assertNotIn(str(self.root), proc.stdout)
        self.assertEqual(list(self.root.iterdir()), [source])

    def test_json_preview_apply_and_undo_with_rules_in_target_directory(self):
        rules = self.root / "rules.json"
        rules.write_text('{"资料": ["json", ".abc"]}', encoding="utf-8")
        original = self.root / "one.ABC"
        original.write_bytes(b"sample")
        target = "资料/one.ABC"

        def check(mode, source, destination, *args):
            result = json.loads(self.run_cli("--json", *args).stdout)
            self.assertEqual(result["mode"], mode)
            self.assertEqual(result["errors"], [])
            self.assertEqual(result["items"], [{"source": source, "target": destination}])
            self.assertTrue(rules.exists())

        check("preview", original.name, target, "--rules", rules)
        self.assertTrue(original.exists())
        check("apply", original.name, target, "--apply", "--rules", rules)
        self.assertFalse(original.exists())
        self.assertTrue((self.root / target).exists())
        check("undo", target, original.name, "--undo")
        self.assertFalse((self.root / target).exists())
        self.assertEqual(original.read_bytes(), b"sample")

    def test_bad_rules_report_json_error_before_moving_files(self):
        rules = self.root / "broken.json"
        rules.write_text("{", encoding="utf-8")
        source = self.root / "test.png"
        source.touch()
        proc = self.run_cli("--apply", "--rules", rules, "--json", status=1)
        self.assertTrue(json.loads(proc.stdout)["errors"])
        self.assertTrue(source.exists())

    def test_empty_undo_does_not_create_history(self):
        proc = self.run_cli("--undo", "--json")
        self.assertEqual(json.loads(proc.stdout)["items"], [])
        self.assertFalse(list(self.root.iterdir()))

    def test_reject_conflicts_and_abbreviated_write_options(self):
        for args in (("--apply", "--undo"), ("--undo", "--rules", "test.json"), ("--app",)):
            with self.subTest(args=args):
                self.run_cli(*args, status=2)
        self.assertFalse(list(self.root.iterdir()))

    def test_terminal_controls_are_escaped(self):
        self.assertEqual(cli._printable("图\n\x1b[2J\u202e.png"), r"图\n\x1b[2J\u202e.png")
