"""Offline checks for Colab allocation and local registration."""

import io
import os
import sys
import threading
import time
import unittest
from contextlib import nullcontext, redirect_stderr, redirect_stdout
from types import SimpleNamespace
from unittest.mock import Mock, patch

import alloc


class DeadlineTests(unittest.TestCase):
    def test_slow_request_and_late_post_are_bounded(self):
        release = threading.Event()
        session = Mock()
        session.request.side_effect = lambda *a, **kw: release.wait(3)
        limited = alloc.AllocationSession(session, time.monotonic() + 0.15)
        try:
            with self.assertRaises(TimeoutError):
                limited.request("GET", "test", timeout=60)
            with self.assertRaises(TimeoutError):
                limited.request("POST", "test")
        finally:
            release.set()
        self.assertEqual(session.request.call_count, 1)
        self.assertLessEqual(session.request.call_args.kwargs["timeout"], 0.15)

    def test_socket_timeout_does_not_retry(self):
        from requests.exceptions import ReadTimeout

        session = Mock()
        session.request.side_effect = ReadTimeout()
        limited = alloc.AllocationSession(session, time.monotonic() + 5)
        with self.assertRaises(TimeoutError):
            limited.request("POST", "test")
        self.assertEqual(session.request.call_count, 1)


class AttachTests(unittest.TestCase):
    def setUp(self):
        self.proxy = SimpleNamespace(
            token="sensitive-token",
            url="https://example.org/runtime",
            token_expires_in_seconds=3600,
            expires_at=Mock(return_value="expiry"),
        )
        self.vm = SimpleNamespace(
            endpoint="web-123",
            runtime_proxy_info=self.proxy,
            accelerator=SimpleNamespace(value="A100"),
            variant=SimpleNamespace(name="GPU"),
            machine_shape=SimpleNamespace(name="HIGH_RAM"),
        )
        self.state = Mock()
        self.state.client.list_assignments.return_value = [self.vm]
        self.store = self.state.store
        self.store._lock_exclusive.return_value = nullcontext(io.StringIO())
        self.store._load_raw.return_value = {}

    def attach(self):
        output = io.StringIO()
        modules = {
            "colab_cli.common": SimpleNamespace(state=self.state),
            "colab_cli.state": SimpleNamespace(SessionState=SimpleNamespace),
        }
        with (
            patch.dict(sys.modules, modules),
            patch.object(sys, "argv", ["alloc.py", "attach", "--session", "a100", "--endpoint", "web-123"]),
            patch.object(alloc, "create_public") as public,
            patch.object(alloc, "create_personal") as create,
            patch.object(alloc, "delete_runtime") as delete,
            redirect_stdout(output),
            redirect_stderr(output),
        ):
            status = alloc.main()
        for operation in (public, create, delete):
            operation.assert_not_called()
        self.assertNotIn("sensitive-token", output.getvalue())
        self.assertNotIn("https://example.org", output.getvalue())
        return status

    def test_registers_exact_vm_and_preserves_existing_sessions(self):
        saved = {"l4": SimpleNamespace(endpoint="other")}
        self.store._load_raw.return_value = saved
        self.assertEqual(self.attach(), 0)
        self.store._save_raw.assert_called_once()
        self.assertEqual(saved["l4"].endpoint, "other")
        self.assertEqual(
            vars(saved["a100"]),
            {
                "endpoint": "web-123",
                "name": "a100",
                "token": self.proxy.token,
                "url": self.proxy.url,
                "token_expires_at": "expiry",
                "variant": "GPU",
                "accelerator": "A100",
                "machine_shape": "HIGH_RAM",
            },
        )
        self.assertEqual(self.attach(), 0)
        self.store._save_raw.assert_called_once()

    def test_stale_endpoint_and_missing_connection(self):
        self.vm.endpoint = "replacement"
        self.assertEqual(self.attach(), 1)
        self.vm.endpoint = "web-123"
        self.proxy.token_expires_in_seconds = 0
        self.assertEqual(self.attach(), 1)
        self.vm.runtime_proxy_info = None
        self.assertEqual(self.attach(), 1)
        self.state.client.list_assignments.side_effect = RuntimeError("sensitive-token")
        self.assertEqual(self.attach(), 1)
        self.store._save_raw.assert_not_called()

    def test_does_not_clobber_existing_names_endpoints_or_invalid_store(self):
        for name, endpoint in (("a100", "other"), ("running", "web-123")):
            self.store._load_raw.return_value = {name: SimpleNamespace(endpoint=endpoint)}
            self.assertEqual(self.attach(), 1)
        self.store._load_raw.return_value = {}
        self.store._lock_exclusive.return_value = nullcontext(io.StringIO("invalid data"))
        self.assertEqual(self.attach(), 1)
        self.store._save_raw.assert_not_called()

    def test_default_new_uses_personal_account_even_with_old_cloud_settings(self):
        options = Mock(return_value=("GPU", "A100", "HIGH_RAM"))
        modules = {
            "colab_cli.common": SimpleNamespace(state=self.state),
            "colab_cli.state": SimpleNamespace(SessionState=SimpleNamespace),
            "colab_cli.commands.session": SimpleNamespace(resolve_runtime_options=options),
            "colab_cli.client": SimpleNamespace(ColabRequestError=ValueError, TooManyAssignmentsError=RuntimeError),
            "colab_cli.utils": SimpleNamespace(get_status_code=lambda exc: 503),
        }
        self.state.client.assign.return_value = SimpleNamespace(endpoint=self.vm.endpoint)
        self.state.client.list_assignments.side_effect = [[], [self.vm]]
        self.store._load_raw.return_value = {"a100": SimpleNamespace(endpoint="reclaimed")}
        out = io.StringIO()
        with (
            patch.dict(sys.modules, modules),
            patch.dict(os.environ, COLAB_CLOUD_PROJECT="old-project", COLAB_CLI_PUBLIC_API="1"),
            patch.object(sys, "argv", ["alloc.py", "new", "--session", "a100", "--gpu", "A100", "--high-mem"]),
            patch.object(alloc, "create_public") as public,
            patch.object(alloc, "call") as api,
            patch("subprocess.run") as command,
            patch("time.sleep"),
            redirect_stdout(out),
        ):
            self.assertEqual(alloc.main(), 0)
            self.assertFalse(self.state.use_public_api)
            options.assert_called_once_with(gpu="A100", high_mem=True)
            self.assertEqual(self.state.client.assign.call_args.kwargs,
                             {"variant": "GPU", "accelerator": "A100", "shape": "HIGH_RAM"})
            self.assertEqual(self.store._save_raw.call_args.args[1]["a100"].endpoint, self.vm.endpoint)
            for failure, status in [(ValueError("sensitive-token"), 3), (RuntimeError(), 1), (TimeoutError(), 124)]:
                self.state.client.assign.side_effect = failure
                self.assertEqual(alloc.main(), status)
        self.assertEqual(self.state.client.assign.call_count, 4)
        self.assertIn("colab.research.google.com", out.getvalue())
        self.assertNotIn("sensitive-token", out.getvalue())
        for operation in (public, api, command, self.state.client.unassign):
            operation.assert_not_called()

    def test_new_does_not_replace_a_live_session_with_the_same_name(self):
        self.store._load_raw.return_value = {"a100": SimpleNamespace(endpoint="live")}
        self.state.client.list_assignments.return_value = [self.vm, SimpleNamespace(endpoint="live")]
        with (
            patch.dict(sys.modules, {
                "colab_cli.common": SimpleNamespace(state=self.state),
                "colab_cli.state": SimpleNamespace(SessionState=SimpleNamespace),
            }),
            redirect_stderr(io.StringIO()),
        ):
            self.assertEqual(alloc.attach(self.vm.endpoint, "a100", "zh", created=True), 1)
        self.store._save_raw.assert_not_called()
        self.state.client.unassign.assert_not_called()


class AllocationTests(unittest.TestCase):
    def allocate(self, responses, *, high_mem=True, lang="zh"):
        output = io.StringIO()
        with (
            patch.dict(sys.modules, {"colab_cli.common": Mock()}),
            patch.object(alloc, "call", side_effect=responses) as api,
            patch.object(alloc, "register_session") as register,
            patch.object(alloc, "delete_runtime") as delete,
            redirect_stdout(output),
        ):
            status = alloc.create_public("A100", "a100", high_mem, "test", lang)
        self.api = api
        self.register = register
        self.delete = delete
        self.output = output.getvalue()
        return status

    def test_request_shapes_and_register_actual_hardware(self):
        for high_mem, requested, assigned in (
            (False, "SHAPE_STANDARD", "SHAPE_STANDARD"),
            (True, "SHAPE_HIGHMEM", "SHAPE_HIGHMEM"),
            (True, "SHAPE_HIGHMEM", "SHAPE_STANDARD"),
        ):
            with self.subTest(requested=requested, assigned=assigned):
                runtime = {"runtimeSpec": {"accelerator": "A100", "shape": assigned}}
                self.assertEqual(self.allocate([{"done": True}, runtime], high_mem=high_mem), 0)
                post = self.api.call_args_list[0]
                self.assertEqual(post.args[2:], ("POST", "runtimes"))
                self.assertEqual(
                    post.kwargs["json"]["runtimeSpec"],
                    {"variant": "VARIANT_GPU", "accelerator": "A100", "shape": requested},
                )
                self.register.assert_called_once_with("a100", "A100", assigned == "SHAPE_HIGHMEM", {})
                self.delete.assert_not_called()

    def test_finished_no_runtimes_does_not_wait_again(self):
        error = {
            "code": 9,
            "message": "CreateAssignment: assignWithRetry: after 1 retries: context deadline exceeded",
            "details": [{"reason": "NO_RUNTIMES"}],
        }
        self.assertEqual(self.allocate([{"name": "operations/test"}, {"done": True, "error": error}]), 3)
        self.assertEqual(self.api.call_count, 2)
        self.assertEqual(self.api.call_args.args[2:], ("GET", "operations/test:wait"))
        self.assertIn("A100 High-RAM", self.output)
        self.assertIn("NO_RUNTIMES", self.output)
        self.assertNotIn("TOO_MANY", self.output)
        self.register.assert_not_called()
        self.delete.assert_called_once()
        self.assertEqual(self.delete.call_args.args[-1], self.api.call_args_list[0].kwargs["params"]["runtimeId"])

    def test_non_capacity_errors_preserve_reason(self):
        for reason in ("TOO_MANY_ACTIVE_RUNTIMES", "QUOTA_EXCEEDED"):
            error = {"message": "precondition failed", "details": [{"reason": reason}]}
            self.assertEqual(self.allocate([{"done": True, "error": error}]), 1)
            self.assertIn(reason, self.output)
            self.assertNotIn("NO_RUNTIMES", self.output)
            self.assertEqual("too many active sessions" in self.output, reason == "TOO_MANY_ACTIVE_RUNTIMES")

    def test_http_failures(self):
        self.assertEqual(self.allocate([alloc.ApiError(503, "busy")], high_mem=False, lang="en"), 3)
        self.assertIn("A100 Standard", self.output)
        self.assertIn("HTTP 503", self.output)
        self.assertEqual(self.allocate([alloc.ApiError(403, "denied", "PERMISSION_DENIED")]), 1)
        self.assertIn("HTTP 403 PERMISSION_DENIED", self.output)
        self.assertNotIn("gcloud services enable", self.output)
        self.delete.assert_not_called()
        with patch("subprocess.run") as command:
            self.assertEqual(self.allocate([alloc.ApiError(403, "disabled", "SERVICE_DISABLED")]), 1)
            self.assertEqual(self.api.call_count, 1)
            command.assert_not_called()


class DiagnosticsAndNetworkTests(unittest.TestCase):
    def test_proxy_validation_and_ipv4_toggle(self):
        self.assertEqual(alloc.validate_proxy_url("  socks5h://127.0.0.1:1080 "), "socks5h://127.0.0.1:1080")
        self.assertEqual(alloc.validate_proxy_url(""), "")
        for bad in ("ftp://127.0.0.1:8080", "http://127.0.0.1", "http://127.0.0.1:8080/path", "http://a b:80"):
            with self.assertRaises(ValueError):
                alloc.validate_proxy_url(bad)
        with patch.dict(os.environ, {}, clear=False):
            alloc.apply_network_settings("http://127.0.0.1:7890", ipv4_only=True)
            self.assertEqual(os.environ["HTTPS_PROXY"], "http://127.0.0.1:7890")
            import socket
            import urllib3.util.connection as urllib3_conn

            self.assertEqual(urllib3_conn.allowed_gai_family(), socket.AF_INET)
            alloc.apply_network_settings("", ipv4_only=False)
            self.assertNotIn("HTTPS_PROXY", os.environ)

    def test_suggest_session_name_avoids_collisions(self):
        self.assertEqual(alloc.suggest_session_name("A100", set(), "m-s-abcdef123456"), "a100")
        self.assertEqual(alloc.suggest_session_name("A100", {"a100"}, "m-s-abcdef123456"), "a100-ef123456")

    def test_denylisted_fast503_and_late_reconciliation(self):
        class FakeErr(Exception):
            def __init__(self, body=""):
                self.response_body = body

        err_5 = FakeErr(")]}'\n" + '{"outcome": 5, "token": "secret"}')
        d5 = alloc.diagnose_assign_error(err_5, code=503, elapsed=0.4)
        self.assertEqual(d5["kind"], "denylisted")
        self.assertEqual(d5["outcome"], 5)

        d_fast = alloc.diagnose_assign_error(FakeErr(""), code=503, elapsed=1.2)
        self.assertEqual(d_fast["kind"], "fast_503")
        d_slow = alloc.diagnose_assign_error(FakeErr(""), code=503, elapsed=30.3)
        self.assertEqual(d_slow["kind"], "capacity")

        class FakeValidationErr(Exception):
            @staticmethod
            def errors():
                return [{"input": {"outcome": 5, "secret": "hidden"}}]

        self.assertEqual(alloc.diagnose_unexpected_exception(FakeValidationErr())["kind"], "denylisted")

        # Late 503 after >=20s reconciles via _get_assignment with the same nbh without re-POSTing.
        proxy = SimpleNamespace(token="tok", url="https://vm.example/", token_expires_in_seconds=900,
                                expires_at=lambda: "exp")
        assigned = SimpleNamespace(
            endpoint="recovered-ep",
            runtime_proxy_info=proxy,
            accelerator=SimpleNamespace(value="T4"),
            variant=SimpleNamespace(name="GPU"),
            machine_shape=SimpleNamespace(name="STANDARD"),
        )
        client = Mock()
        client.assign.side_effect = FakeErr("gateway timeout")
        client._get_assignment.return_value = assigned
        client.list_assignments.return_value = [assigned]
        state = Mock(client=client)
        state.store._lock_exclusive.return_value = nullcontext(io.StringIO())
        state.store._load_raw.return_value = {}
        modules = {
            "colab_cli.common": SimpleNamespace(state=state),
            "colab_cli.state": SimpleNamespace(SessionState=SimpleNamespace),
            "colab_cli.commands.session": SimpleNamespace(resolve_runtime_options=lambda **kw: ("GPU", "T4", "STANDARD")),
            "colab_cli.client": SimpleNamespace(ColabRequestError=FakeErr, TooManyAssignmentsError=RuntimeError),
            "colab_cli.utils": SimpleNamespace(get_status_code=lambda exc: 503),
        }
        diag = {}
        clock = Mock(side_effect=[100.0, 130.5, 130.6])
        with (
            patch.dict(sys.modules, modules),
            patch.object(alloc.time, "monotonic", clock),
            redirect_stdout(io.StringIO()),
        ):
            status = alloc.create_personal("T4", "t4", False, "zh", client=client, diagnosis=diag)
        self.assertEqual(status, 0)
        self.assertEqual(diag["kind"], "ok")
        client._get_assignment.assert_called_once()
        self.assertEqual(client.assign.call_args.args[0], client._get_assignment.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
