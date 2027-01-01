"""Exercise the actual manager/terminal lifecycle with fake Telegram and Colab responses."""

import json
import os
import pty
import select
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent

# sitecustomize runs in both the initial process and its separate background worker.
# Block network traffic even if a test URL or client changes.
SIMULATE = """
import io, json, os, socket, sys, time, types, urllib.request
from pathlib import Path

def offline(*args, **kwargs):
    raise AssertionError('Unexpected network request')

socket.socket.connect = offline

def request(req, *args, **kwargs):
    method = req.full_url.split('/')[-1]
    payload = json.loads(req.data)
    if method == 'getMe':
        result = {'id': 33, 'username':'mock_bot'}
    elif method == 'getWebhookInfo':
        result = {}
    elif method == 'getUpdates':
        if payload.get('timeout'):
            Path(os.environ['HOME'], 'polling').write_text(str(os.getpid()))
            time.sleep(40)
        result = []
    else:
        raise AssertionError(method)
    return io.BytesIO(json.dumps({'ok':True, 'result':result}).encode())
urllib.request.urlopen = request

def sessions():
    if os.environ.get('ASK_LOGIN') and input('Google login > ') != 'test-code':
        raise ValueError('invalid login')
    return []

state = types.SimpleNamespace(client=types.SimpleNamespace(list_assignments=sessions),
                              store=types.SimpleNamespace(list=lambda: {}))
sys.modules['colab_cli.common'] = types.SimpleNamespace(state=state)
"""


class BackgroundTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)
        (self.home / "sitecustomize.py").write_text(SIMULATE)
        # 经软链接和 setup.sh 的临时快照启动。后台进程必须在快照清理后继续工作。
        bin_dir = self.home / "bin"
        bin_dir.mkdir()
        (bin_dir / "colab-setup").symlink_to(HERE / "setup.sh")
        cli = bin_dir / "colab"
        cli.write_text('#!/bin/sh\n[ "$1" = version ] || exit 9\necho test-cli\n')
        cli.chmod(0o700)
        interpreter = bin_dir / "python"
        interpreter.write_text('#!/bin/sh\nexec "$TEST_PYTHON" "$@"\n')
        interpreter.chmod(0o700)
        (bin_dir / "python3").symlink_to(interpreter)
        self.env = dict(os.environ, HOME=str(self.home), PYTHONPATH=str(self.home),
                        COLAB_CLOUD_PROJECT="test-project", COLAB=str(cli), TEST_PYTHON=sys.executable,
                        PATH=f"{bin_dir}:/usr/bin:/bin", TMPDIR=str(self.home), COLAB_SETUP_SNAPSHOT="")
        self.cmd = ["colab-setup"]
        self.addCleanup(self.run_cli, "--manager-stop")

    def run_cli(self, *args):
        return subprocess.run([*self.cmd, *args], env=self.env, stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, timeout=10, check=False)

    def bind_in_terminal(self):
        terminal, slave = pty.openpty()
        try:
            with subprocess.Popen([*self.cmd, "--manager-setup", "--background"], env=dict(self.env, ASK_LOGIN="1"),
                                  stdin=slave, stdout=slave, stderr=slave, start_new_session=True) as cmd:
                os.close(slave)
                output = b""
                for prompt, reply in [(b"Bot token", b"33:fake-token"), ("管理员个人数字 ID".encode(), b"123"),
                                      (b"Google Cloud", b""), (b"Google login", b"test-code"),
                                      (b"running in background", None)]:
                    while prompt not in output:
                        if not select.select([terminal], [], [], 10)[0]:
                            cmd.kill()
                            self.fail(f"Missing {prompt!r}: {output!r}")
                        chunk = os.read(terminal, 4096)
                        if not chunk:
                            self.fail(f"Unexpected EOF before {prompt!r}")
                        output += chunk
                    # The prompt has been printed, so getpass has already disabled echo.
                    if reply is not None:
                        os.write(terminal, reply + b"\n")
                self.assertEqual(cmd.wait(5), 0)
                self.assertNotIn(b"fake-token", output)
        finally:
            os.close(terminal)

    def test_background_survives_disconnect_and_stops_without_a_stale_pid(self):
        self.assertIn("not running", self.run_cli("--manager-status").stdout)
        self.bind_in_terminal()
        self.assertFalse(list(self.home.glob("google-colab-setup.*")))
        config = self.home / ".config/google-colab/manager.json"
        self.assertEqual(json.loads(config.read_text())["admin"], 123)
        for _ in range(50):
            if (self.home / "polling").exists():
                break
            time.sleep(.05)
        pid = int((self.home / "polling").read_text())
        self.assertEqual(os.getsid(pid), pid)
        os.kill(pid, 0)
        self.assertIn("Manager is running", self.run_cli("--manager-status").stdout)
        second = self.run_cli("--manager", "--background")
        self.assertNotEqual(second.returncode, 0)
        self.assertIn("already running", second.stderr)
        self.assertIn("Manager stopped", self.run_cli("--manager-stop").stdout)
        self.assertIn("not running", self.run_cli("--manager-status").stdout)
        self.assertTrue(config.exists())
        self.assertNotIn("fake-token", config.with_suffix(".log").read_text())
        self.assertEqual(config.with_suffix(".log").stat().st_mode & 0o777, 0o600)
        self.assertIn("running in background", self.run_cli("--manager", "--background").stdout)
        self.assertIn("Manager stopped", self.run_cli("--manager-stop").stdout)

    def test_failed_setup_does_not_report_success(self):
        missing = self.run_cli("--manager", "--background")
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn("Bind first", missing.stderr)
        self.assertNotIn("running in background", missing.stdout)
        self.assertIn("not running", self.run_cli("--manager-status").stdout)


if __name__ == "__main__":
    unittest.main()
