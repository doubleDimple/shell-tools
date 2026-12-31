"""使用临时目录模拟两台 Colab 和同一个 Drive，不需要授权。"""

import contextlib
import hashlib
import io
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch

import yaml

import hermes_colab as agent
import hermes_drive as drive


class DriveTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.mount = self.base / "content" / "drive"
        self.disk = self.mount / "MyDrive"
        self.disk.mkdir(parents=True)
        self.home = self.base / "old"
        self.other = self.base / "new"
        self.add("memories/MEMORY.md", "第一台机器的记忆")
        self.add("memories/USER.md", "中文")
        self.add("SOUL.md", "人设")
        self.add(
            "config.yaml", "memory:\n  memory_enabled: true\n  api_key: secret\nmodel:\n  api_key: secret\n"
        )
        self.add("skills/demo/SKILL.md", "测试")
        self.add("skills/demo/scripts/run.sh", "echo ok").chmod(0o755)
        self.mounted = patch.object(Path, "is_mount", return_value=True)
        self.mounted.start()
        self.addCleanup(self.mounted.stop)
        self.backup = self.store(self.home)

    def add(self, name, content):
        path = self.home / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        return path

    def store(self, home, profile="default"):
        return drive.DriveBackup(self.mount, profile, home, yaml)

    def test_recycle_and_preserve_local_changes(self):
        for name in (
            ".env",
            "auth.json",
            "config.yaml.pre-colab",
            "state.db",
            "logs/secret.log",
            "skills/demo/.env",
            "skills/demo/credentials.json",
            "skills/demo/private.pem",
            "skills/demo/.git/config",
            "skills/demo/key.key",
            "skills/demo/__pycache__/cache.pyc",
        ):
            self.add(name, "secret")
        (self.home / "skills/demo/link").symlink_to(self.home / ".env")
        (self.home / "skills/demo/outside").symlink_to(self.home)
        path = self.backup.save()
        self.assertEqual(self.backup.save(), path)
        self.assertEqual(self.backup.history(), [path])
        with zipfile.ZipFile(path) as archive:
            self.assertEqual(len(archive.namelist()), 6)
            for name in archive.namelist():
                self.assertNotIn(b"secret", archive.read(name))
        new = self.store(self.other)
        self.other.mkdir()
        (self.other / "SOUL.md").write_text("保留本机人设")
        self.assertEqual(new.restore(), 5)
        self.assertEqual((self.other / "SOUL.md").read_text(), "保留本机人设")
        self.assertEqual((self.other / "memories/MEMORY.md").read_text(), "第一台机器的记忆")
        self.assertEqual((self.other / "skills/demo/scripts/run.sh").stat().st_mode & 0o777, 0o700)
        self.assertEqual(
            yaml.safe_load((self.other / "config.yaml").read_text()), {"memory": {"memory_enabled": True}}
        )
        (self.other / "memories/USER.md").unlink()
        self.assertEqual(new.restore(), 0)
        self.assertEqual(new.restore(explicit=True), 1)

    def test_independent_profiles_and_retention(self):
        private = self.store(self.home, "coder")
        first = private.save()
        for n in range(drive.KEEP + 2):
            self.add("memories/MEMORY.md", str(n))
            self.backup.save()
        self.assertEqual(drive.profiles(self.mount), ["coder", "default"])
        self.assertEqual(private.history(), [first])
        self.assertEqual(len(self.backup.history()), drive.KEEP)
        self.store(self.other).restore()
        self.assertEqual((self.other / "memories/MEMORY.md").read_text(), str(drive.KEEP + 1))

    def test_missing_mount_or_profile_stops_before_saving(self):
        with (
            patch.object(Path, "is_mount", return_value=False),
            self.assertRaisesRegex(ValueError, "drivemount"),
        ):
            self.backup.save()
        self.assertEqual(list(self.disk.iterdir()), [])
        self.disk.rename(self.mount / "My Drive")
        self.assertEqual(drive.drive_root(self.mount), self.mount / "My Drive/Colab-Hermes")
        with self.assertRaises(ValueError):
            self.store(self.other).restore(explicit=True)
        with self.assertRaises(ValueError):
            self.store(self.other, "../escape")
        self.assertFalse(self.other.exists())

    def test_failed_upload_and_corrupt_archive(self):
        first = self.backup.save()
        self.add("memories/USER.md", "change")
        with patch.object(Path, "replace", side_effect=OSError("Drive full")), self.assertRaises(OSError):
            self.backup.save()
        self.assertEqual(list(first.parent.iterdir()), [first])
        first.write_bytes(b"incomplete")
        with self.assertRaisesRegex(ValueError, "Corrupt"):
            self.store(self.other).restore()
        self.assertFalse(self.other.exists())

    def test_no_traversal_no_symlink_or_partial_restore(self):
        first = self.backup.save()
        self.other.mkdir()
        (self.other / "memories").symlink_to(self.base)
        with self.assertRaises(ValueError):
            self.store(self.other).restore()
        self.assertFalse((self.other / "SOUL.md").exists())
        self.assertFalse((self.base / "USER.md").exists())
        for bad in ("skills/x/../../../escape", ".env", "/tmp/extra", "skills/x/token.json"):
            with self.subTest(name=bad):
                buffer = io.BytesIO()
                with zipfile.ZipFile(buffer, "w") as archive:
                    archive.writestr("SOUL.md", "test")
                    archive.writestr(bad, "test")
                content = buffer.getvalue()
                digest = hashlib.sha256(content).hexdigest()
                path = first.with_name(f"hermes-20990101T000000000000Z-{digest}.zip")
                path.write_bytes(content)
                with self.assertRaisesRegex(ValueError, "Unexpected"):
                    self.store(self.other).restore()
                path.unlink()
                self.assertFalse((self.other / "SOUL.md").exists())

    def test_other_vm_changed_backup(self):
        self.backup.save()
        new = self.store(self.other)
        new.restore()
        self.add("memories/USER.md", "updated")
        self.backup.save()
        (self.other / "memories/USER.md").write_text("conflict")
        with self.assertRaisesRegex(ValueError, "another session"):
            new.save()
        self.assertEqual(len(self.backup.history()), 2)

    def test_new_backup_appears_while_model_is_loading(self):
        new = self.store(self.other)
        self.assertEqual(new.restore(), 0)
        self.backup.save()
        self.other.mkdir()
        (self.other / "config.yaml").write_text("{}")
        with self.assertRaisesRegex(ValueError, "another session"):
            new.save()
        self.assertEqual(len(self.backup.history()), 1)

    def test_manual_commands_do_not_require_inference_or_hermes(self):
        with (
            patch.object(agent, "WORKSPACE", self.mount.parent),
            patch.object(sys, "platform", "linux"),
            patch.object(agent, "ensure_ollama", side_effect=AssertionError),
            patch.object(agent, "install_hermes", side_effect=AssertionError),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            with (
                patch.object(agent, "ROOT", self.home),
                patch.object(sys, "argv", ["hermes.sh", "--drive-backup"]),
            ):
                agent.main()
            with (
                patch.object(agent, "ROOT", self.other),
                patch.object(sys, "argv", ["hermes.sh", "--drive-restore"]),
            ):
                agent.main()
        self.assertEqual((self.other / "memories/USER.md").read_text(), "中文")
        self.assertFalse((self.other / ".env").exists())

    def test_cli_retries_after_mount_failure_and_saves_on_exit(self):
        backup = Mock()
        backup.save.side_effect = [OSError("unmounted"), Path("final.zip")]
        with (
            patch.object(subprocess, "Popen") as launch,
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(io.StringIO()) as log,
            self.assertRaises(SystemExit) as exit_code,
        ):
            launch.return_value.wait.side_effect = [subprocess.TimeoutExpired("hermes", 60), 7]
            agent.run_cli_with_drive(["hermes"], backup)
        self.assertEqual(exit_code.exception.code, 7)
        self.assertEqual(backup.save.call_count, 2)
        self.assertIn("unmounted", log.getvalue())


if __name__ == "__main__":
    unittest.main()
