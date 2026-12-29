from datetime import datetime
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tidy_desktop import __main__ as cli, profiles


class CommandLineTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "inbox"
        self.root.mkdir()
        config = Path(folder.name) / "config"
        self.env = dict(os.environ, LOCALAPPDATA=str(config), XDG_CONFIG_HOME=str(config))
        with patch.dict(os.environ, self.env):
            self.store = profiles.default_path()
        self.assertTrue(self.store.is_relative_to(config))

    def run_cli(self, *args, status=0, directory=True):
        command = [sys.executable, "-B", "-m", "tidy_desktop"]
        if directory:
            command.append(self.root)
        proc = subprocess.run(
            [*command, *args],
            cwd=Path(__file__).resolve().parents[1],
            env=self.env,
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

    def test_background_only_starts_gui(self):
        with patch.object(cli, "_launch_gui", return_value=0) as launch:
            self.assertEqual(cli.main(["--background"]), 0)
            launch.assert_called_once_with(background=True)
        self.run_cli("--background", "--apply", status=2)
        self.assertFalse(list(self.root.iterdir()))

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

    def test_list_profiles_needs_no_directory_and_lists_names_only(self):
        names = self.run_cli("--list-profiles", directory=False).stdout.splitlines()
        self.assertIn("默认分类", names)
        self.assertIn("年月归档", names)
        self.assertIn("票据归档", names)
        self.assertFalse(self.store.exists())
        profiles.save_profiles(self.store, [profiles.Profile("自定义", {"目录": (".abc",)})])
        result = json.loads(self.run_cli("--list-profiles", "--json").stdout)
        self.assertEqual(result["mode"], "list-profiles")
        self.assertEqual(result["profiles"], names + ["自定义"])
        self.assertEqual(result["errors"], [])
        self.assertFalse(list(self.root.iterdir()))

    def test_preset_routes_pdf_to_nested_folder_without_moving(self):
        invoice = self.root / "发票.pdf"
        invoice.touch()
        instant = datetime(2024, 3, 12, 12).timestamp()
        os.utime(invoice, (instant, instant))
        result = json.loads(self.run_cli("--profile", "票据归档", "--json").stdout)
        self.assertEqual(result["mode"], "preview")
        self.assertEqual(result["items"], [
            {"source": "发票.pdf", "target": "财务/票据/2024/03/发票.pdf"}
        ])
        self.assertEqual(list(self.root.iterdir()), [invoice])

    def test_apply_named_profile_and_undo_without_profile(self):
        profiles.save_profiles(self.store, [profiles.Profile("项目", {"归档": (".abc",)})])
        source = self.root / "one.abc"
        source.touch()
        self.run_cli("--profile", "项目", "--apply")
        self.assertTrue((self.root / "归档/one.abc").exists())
        self.run_cli("--undo")
        self.assertTrue(source.exists())

    def test_unknown_profile_and_bad_store_never_apply_defaults(self):
        source = self.root / "a.jpg"
        source.touch()
        proc = self.run_cli("--profile", "未保存", "--apply", "--json", status=1)
        self.assertTrue(json.loads(proc.stdout)["errors"])
        self.store.parent.mkdir(parents=True, exist_ok=True)
        self.store.write_text("{", encoding="utf-8")
        proc = self.run_cli("--list-profiles", "--json", status=1, directory=False)
        self.assertTrue(json.loads(proc.stdout)["errors"])
        self.run_cli("--profile", "项目", "--apply", status=1)
        self.assertEqual(list(self.root.iterdir()), [source])

    def test_empty_undo_does_not_create_history(self):
        proc = self.run_cli("--undo", "--json")
        self.assertEqual(json.loads(proc.stdout)["items"], [])
        self.assertFalse(list(self.root.iterdir()))

    def test_reject_conflicts_and_abbreviated_write_options(self):
        for args in (
            ("--apply", "--undo"), ("--undo", "--rules", "test.json"), ("--app",),
            ("--undo", "--profile", "默认分类"), ("--list-profiles", "--apply"),
            ("--profile", "默认分类", "--rules", "test.json"),
            ("--list-profiles", "--profile", "默认分类"),
        ):
            with self.subTest(args=args):
                self.run_cli(*args, status=2)
        self.run_cli("--apply", "--profile", "默认分类", status=2, directory=False)
        self.assertFalse(list(self.root.iterdir()))

    def test_terminal_controls_are_escaped(self):
        self.assertEqual(cli._printable("图\n\x1b[2J\u202e.png"), r"图\n\x1b[2J\u202e.png")
