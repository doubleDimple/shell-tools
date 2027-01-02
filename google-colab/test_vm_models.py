"""Offline tests for the Colab cell and the fixed Ollama operations sent to it."""

import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

import telegram_manager as tm
import vm_models as vm

TAG = "qwen3:32b"


class ModelTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.lock = str(Path(folder.name) / "model.lock")
        lock = patch.object(vm, "LOCK_FILE", self.lock)
        lock.start()
        self.addCleanup(lock.stop)
        mem = patch.object(vm, "memory_mib", return_value=40960)
        self.gpu = mem.start()
        self.addCleanup(mem.stop)

    def test_actual_memory_and_allowlist_enforced_again_inside_vm(self):
        self.assertEqual(vm.run("qwen3:32b;whoami", "")["status"], "invalid")
        self.gpu.assert_not_called()
        self.gpu.return_value = 15360
        self.assertIn("llama3.1:8b", vm.choices(15360))
        self.assertNotIn("llama3.1:70b", vm.choices(40536))
        self.assertIn("llama3.1:70b", vm.choices(81000))
        self.assertEqual(vm.run(TAG, "")["status"], "memory")
        self.assertFalse(Path(self.lock).exists())

    def test_initial_setup_only_if_service_absent_then_verify(self):
        empty = {"models": []}
        with (patch.object(vm, "ollama", side_effect=[
                urllib.error.URLError(ConnectionRefusedError()), empty, {"status": "success"},
                {"models": [{"name": TAG}]}, {"details": {}},
        ]) as request, patch.object(vm.subprocess, "run") as setup):
            self.assertEqual(vm.run(TAG, "installer")["status"], "installed")
        self.assertEqual(setup.call_args.args[0], ["bash", "-s", "--", "--ollama-only", "--lang", "en"])
        self.assertEqual(setup.call_args.kwargs["input"], "installer")
        self.assertEqual(request.call_args_list, [
            call("tags"), call("tags"), call("pull", {"model": TAG, "stream": False}, timeout=1200),
            call("tags"), call("show", {"model": TAG}),
        ])

    def test_unconfirmed_or_remote_model_is_not_a_success(self):
        with patch.object(vm, "ollama", side_effect=[{"models": []}, {"status": "success"}, {"models": []}]):
            self.assertEqual(vm.run(TAG, "")["status"], "failed")
        with patch.object(vm, "ollama", side_effect=[{"models": [{"name": TAG}]}, {"remote_host": "cloud"}]):
            self.assertEqual(vm.run(TAG, "")["status"], "failed")

    def test_concurrent_install_and_expired_request_do_nothing(self):
        with open(self.lock, "w") as lock, patch.object(vm, "installed") as tags:
            vm.fcntl.flock(lock, vm.fcntl.LOCK_EX)
            self.assertEqual(vm.run(TAG, "")["status"], "busy")
            tags.assert_not_called()
        with patch.object(sys, "argv", ["vm_models.py", TAG, "0"]), redirect_stdout(io.StringIO()) as output:
            vm.main()
        self.assertEqual(json.loads(output.getvalue())["status"], "expired")


class CellTests(unittest.TestCase):
    def setUp(self):
        self.proxy = SimpleNamespace(url="https://test.invalid/", token="private-token")
        self.runtime = Mock(kernel_id="new")
        self.constructor = Mock(return_value=self.runtime)
        module = SimpleNamespace(ColabRuntime=self.constructor)
        for p in (patch.dict(sys.modules, {"colab_cli.runtime": module}),
                  patch.object(tm, "kernel_states", return_value={"gateway": "busy"})):
            p.start()
            self.addCleanup(p.stop)

    def test_existing_kernel_is_never_used_or_stopped(self):
        self.runtime.kernel_id = "gateway"
        self.assertEqual(tm.model_task(self.proxy, TAG)["status"], "busy")
        self.runtime.execute_code.assert_not_called()
        self.runtime.stop.assert_called_once_with(shutdown_kernel=False)

    def test_disconnect_closes_only_own_kernel_and_unrelated_output_cannot_confirm(self):
        self.runtime.execute_code.return_value = [{"output_type": "stream", "text": '{"status":"installed"}'}]
        self.assertEqual(tm.model_task(self.proxy, TAG)["status"], "unknown")
        self.runtime.execute_code.side_effect = RuntimeError("lost")
        with self.assertRaises(RuntimeError):
            tm.model_task(self.proxy, TAG)
        self.assertEqual(self.runtime.stop.call_args_list, [call(shutdown_kernel=True)] * 2)

    def execute(self, code, timeout):
        self.assertNotIn(self.proxy.token, code)
        with redirect_stdout(io.StringIO()) as stream:
            exec(code, {})  # noqa: S102 - execute only the locally generated test cell
        return [{"output_type": "stream", "text": stream.getvalue()}]

    def test_timeout_is_bounded_in_vm(self):
        self.runtime.execute_code.side_effect = self.execute
        with patch("subprocess.run", side_effect=subprocess.TimeoutExpired("install", 1200)) as execute:
            self.assertEqual(tm.model_task(self.proxy, TAG)["status"], "timeout")
        self.assertEqual(execute.call_args.kwargs["timeout"], 1200)
        self.assertEqual(execute.call_args.kwargs["input"], tm.OLLAMA_INIT)
        self.assertEqual(self.runtime.execute_code.call_args.kwargs["timeout"], 1230)

    def test_real_cell_with_fake_gpu_and_loopback_ollama(self):
        # Execute the generated kernel code and isolated Python subprocess, no Google or Telegram access.
        tags, requests = [], []

        class Ollama(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def respond(self, data):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(data).encode())

            def do_GET(self):
                requests.append(self.path)
                self.respond({"models": [{"name": tag} for tag in tags]})

            def do_POST(self):
                requests.append(self.path)
                data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path == "/api/pull":
                    tags.append(data["model"])
                self.respond({"status": "success"})

        with HTTPServer(("127.0.0.1", 0), Ollama) as server, tempfile.TemporaryDirectory() as folder:
            gpu = Path(folder) / "nvidia-smi"
            gpu.write_text("#!/bin/sh\necho 40536\n")
            gpu.chmod(0o700)
            script = tm.VM_SCRIPT.replace("127.0.0.1:11434", f"127.0.0.1:{server.server_port}")
            script = script.replace(vm.LOCK_FILE, str(Path(folder) / "model.lock"))
            self.runtime.execute_code.side_effect = self.execute
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                with (patch.object(tm, "VM_SCRIPT", script), patch.object(tm, "OLLAMA_INIT", "exit 1"),
                      patch.dict(os.environ, PATH=folder)):
                    self.assertEqual(tm.model_task(self.proxy, "")["memory"], 40536)
                    self.assertEqual(tm.model_task(self.proxy, TAG)["status"], "installed")
                    self.assertEqual(tm.model_task(self.proxy, TAG)["status"], "present")
                    self.assertEqual(tm.model_task(self.proxy, "")["models"], [TAG])
            finally:
                server.shutdown()
                worker.join()
        self.assertEqual(tags, [TAG])
        self.assertEqual(requests.count("/api/pull"), 1)
        self.assertEqual(requests.count("/api/show"), 2)
        self.constructor.assert_called_with(self.proxy.url, self.proxy.token)
        self.assertEqual(self.runtime.stop.call_args_list, [call(shutdown_kernel=True)] * 4)


class ActionTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        p = patch.object(vm, "LOCK_FILE", str(self.root / "action.lock"))
        p.start()
        self.addCleanup(p.stop)

    def test_redaction_strips_bot_and_proxy_tokens(self):
        raw = "url=https://api.telegram.org/bot123456:ABCDEF_secret_token_12345/getMe colab-runtime-proxy-token=xyz987"
        cleaned = vm.redact_text(raw)
        self.assertNotIn("ABCDEF_secret_token_12345", cleaned)
        self.assertNotIn("xyz987", cleaned)

    def test_custom_install_delete_and_hermes_bundle_validation(self):
        self.assertEqual(vm.run_action("install_custom", {"tag": "bad;rm -rf /"})["status"], "invalid")
        self.assertEqual(vm.run_action("install_custom", {"tag": "model:cloud"})["status"], "invalid")
        with patch.object(vm, "ollama", side_effect=[
            {"models": []},
            {"status": "success"},
            {"models": [{"name": "phi4:latest"}]},
            {"details": {}},
        ]):
            res = vm.run_action("install_custom", {"tag": "phi4"})
            self.assertEqual(res, {"status": "installed", "tag": "phi4:latest"})

        deleted = []
        with (
            patch.object(vm, "ollama", return_value={"models": [
                {"name": "phi4:latest"},
                {"name": "colab-hermes-phi4-latest-64k:abc123"},
            ]}),
            patch.object(vm, "_ollama_delete", side_effect=deleted.append),
        ):
            self.assertEqual(vm.run_action("delete_model", {"tag": "phi4:latest"})["status"], "deleted")
        self.assertEqual(deleted, ["phi4:latest", "colab-hermes-phi4-latest-64k:abc123"])

        with self.assertRaises(ValueError):
            vm._validate_hermes_args(["--unknown"])
        bundle = {name: "#!/bin/sh\nexit 0\n" for name in vm.ALLOWED_BUNDLE_FILES}
        with patch.dict(os.environ, HOME=str(self.root)):
            out = vm.run_action("hermes_run", {
                "bundle": bundle,
                "args": ["--lang", "zh", "--profile", "default", "--no-launch"],
                "env": {"TG_BOT_TOKEN": "888888:secret_bot_token_value_12345"},
            })
            self.assertEqual(out["status"], "ok")
            self.assertTrue((self.root / ".config/google-colab/agent/hermes.sh").is_file())


if __name__ == "__main__":
    unittest.main()
