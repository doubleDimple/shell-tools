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

if os.environ.get('HEADLESS_TEST'):
    import keyring
    from keyring.backends.fail import Keyring
    if not os.environ.get('PYTHON_KEYRING_BACKEND'):
        keyring.set_keyring(Keyring())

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

class InvalidGrantError(Exception):
    pass

auth = types.SimpleNamespace()
sys.modules['colab_cli'] = types.SimpleNamespace(auth=auth)
sys.modules['oauthlib.oauth2'] = types.SimpleNamespace(InvalidGrantError=InvalidGrantError)

def sessions():
    if os.environ.get('HEADLESS_TEST'):
        if keyring.get_password('google-colab-cli', 'oauth_token') == 'mock-refresh-secret':
            return []
        if not os.environ.get('ASK_LOGIN'):
            raise AssertionError('Asked to log in again')
    if os.environ.get('ASK_LOGIN'):
        code = auth.input('Enter the authorization code: ')
        if code == 'expired':
            raise InvalidGrantError()
        if code != 'test-code':
            raise AssertionError("Unexpected code submitted")
        if os.environ.get('HEADLESS_TEST'):
            keyring.set_password('google-colab-cli', 'oauth_token', 'mock-refresh-secret')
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
                        PYTHON_KEYRING_BACKEND="keyring.backends.null.Keyring",
                        COLAB_CLOUD_PROJECT="test-project", COLAB=str(cli), TEST_PYTHON=sys.executable,
                        PATH=f"{bin_dir}:/usr/bin:/bin", TMPDIR=str(self.home), COLAB_SETUP_SNAPSHOT="")
        self.cmd = ["colab-setup"]
        self.addCleanup(self.run_cli, "--manager-stop")

    def run_cli(self, *args):
        return subprocess.run([*self.cmd, *args], env=self.env, stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, timeout=10, check=False)

    def panel(self, keys, *args):
        master, slave = pty.openpty()
        try:
            os.write(master, keys)
            result = subprocess.run([*self.cmd, *args], env=dict(self.env, TERM="dumb"), stdin=slave,
                                    capture_output=True, timeout=20, text=True, check=False)
            self.assertEqual(result.returncode, 0, result.stderr)
            return result.stderr + result.stdout
        finally:
            os.close(slave)
            os.close(master)

    def bind_in_terminal(self, panel=False):
        terminal, slave = pty.openpty()
        try:
            args = [] if panel else ["--manager-setup", "--background"]
            with subprocess.Popen([*self.cmd, *args], env=dict(self.env, ASK_LOGIN="1", TERM="dumb"),
                                  stdin=slave, stdout=slave, stderr=slave, start_new_session=True) as cmd:
                os.close(slave)
                output = b""
                steps = []
                if panel:
                    steps += [("管理机器人  ·  未绑定".encode(), b"1"),
                              ("绑定并后台启动".encode(), b"1"), ("管理菜单语言".encode(), b"3")]
                steps.extend([
                    (b"Bot token", b"33:fake-token"),
                    ("管理员个人数字 ID".encode(), b"123"),
                    ("输入隐藏，q 取消".encode(), b"https://example.invalid/sign-in"),
                    ("你粘贴了网址".encode(), None),
                    ("输入隐藏，q 取消".encode(), b"expired"),
                    ("按回车获取新链接".encode(), b""),
                    ("输入隐藏，q 取消".encode(), b"test-code"),
                    (b"running in background", None),
                ])
                if panel:
                    steps += [("按回车返回管理菜单".encode(), b""),
                              ("停止管理机器人".encode(), b"q"), ("Colab  /  控制台".encode(), b"q")]
                for prompt, reply in steps:
                    while prompt not in output:
                        if not select.select([terminal], [], [], 10)[0]:
                            cmd.kill()
                            self.fail(f"Missing {prompt!r}: {output!r}")
                        chunk = os.read(terminal, 4096)
                        if not chunk:
                            self.fail(f"Unexpected EOF before {prompt!r}")
                        output += chunk
                    self.assertNotIn(b"Google Cloud", output)
                    self.assertNotIn(b"fake-token", output)
                    self.assertNotIn(b"test-code", output)
                    self.assertNotIn(b"example.invalid", output)
                    output = output.split(prompt, 1)[1]
                    if reply is not None:
                        os.write(terminal, reply + b"\n")
                # macOS 等待最后一屏写完才释放终端，等待子进程期间也要读完输出。
                deadline = time.monotonic() + 8
                while cmd.poll() is None and time.monotonic() < deadline:
                    if select.select([terminal], [], [], 0.1)[0]:
                        try:
                            data = os.read(terminal, 4096)
                        except OSError:
                            break
                        if not data:
                            break
                        output += data
                if cmd.poll() is None and time.monotonic() >= deadline:
                    cmd.kill()
                self.assertEqual(cmd.wait(5), 0, output)
                self.assertNotIn(b"fake-token", output)
        finally:
            os.close(terminal)

    def test_headless_credentials_survive_restart_and_do_not_leak(self):
        self.env.pop("PYTHON_KEYRING_BACKEND")
        self.env["HEADLESS_TEST"] = "1"
        system = self.home / "bin/uname"
        system.write_text("#!/bin/sh\necho Linux\n")
        system.chmod(0o700)
        self.bind_in_terminal()
        token = self.home / ".config/google-colab/auth/colab.enc"
        key = self.home / ".local/share/google-colab-auth/key"
        for file in (token, key):
            self.assertEqual(file.stat().st_mode & 0o777, 0o600)
            self.assertEqual(file.parent.stat().st_mode & 0o777, 0o700)
            self.assertNotIn(b"mock-refresh-secret", file.read_bytes())
        self.assertIn("Manager stopped", self.run_cli("--manager-stop").stdout)
        started = self.run_cli("--manager", "--background")
        self.assertIn("running in background", started.stdout)
        self.assertNotIn("mock-refresh-secret", started.stdout + started.stderr)
        self.assertNotIn("mock-refresh-secret", (self.home / ".config/google-colab/manager.log").read_text())

    def test_panel_does_not_login_to_browse_or_cancel(self):
        text = self.panel(b"1\n1\nq\nq\nq\n", "--lang", "en")
        self.assertIn("Not configured", text)
        self.assertIn("Manager language", text)
        self.assertNotIn("Bot token", text)
        self.assertNotIn("test-cli", text)
        self.assertFalse((self.home / ".config").exists())
        self.assertFalse((self.home / ".ssh").exists())

    def test_panel_bind_logs_cancel_restart_stop_and_start(self):
        self.bind_in_terminal(panel=True)
        config = self.home / ".config/google-colab/manager.json"
        self.assertEqual(json.loads(config.read_text())["lang"], "both")
        log = self.panel(b"1\n2\n\n4\n1\nq\nq\n")
        self.assertIn("Manager ready", log)
        self.assertNotIn("fake-token", log)
        self.assertIn("Manager is running", self.run_cli("--manager-status").stdout)
        restart = self.panel(b"1\n3\n2\n\nq\nq\n")
        self.assertIn("Manager stopped", restart)
        self.assertIn("running in background", restart)
        stop = self.panel(b"1\n4\n2\n\nq\nq\n")
        self.assertIn("已绑定 · 未运行", stop)
        self.assertIn("not running", self.run_cli("--manager-status").stdout)
        start = self.panel(b"1\n1\n\nq\nq\n")
        self.assertIn("running in background", start)
        self.assertNotIn("Bot token", start)
        self.assertFalse((self.home / ".ssh").exists())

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
