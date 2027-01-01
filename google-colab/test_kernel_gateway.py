"""Offline coverage for the local Colab kernel client and the submitted cell."""

import io
import os
import sys
import tempfile
import unittest
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from types import SimpleNamespace
from unittest.mock import Mock, PropertyMock, patch

import kernel_gateway as client


class KernelGatewayTests(unittest.TestCase):
    def setUp(self):
        self.session = SimpleNamespace(
            url="https://example.invalid/",
            token="secret-proxy-token",
            endpoint="original",
            kernel_id="current",
        )
        self.state = Mock()
        self.state.get_session.return_value = self.session
        self.state.store.get.return_value = self.session
        self.runtime = Mock()
        self.runtime.kernel_id = "current"
        self.factory = Mock(return_value=self.runtime)
        self.args = SimpleNamespace(session="a100", lang="zh", profile="coder", drive=True, check=False, switch_model=False)
        self.output = io.StringIO()
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(redirect_stdout(self.output))
        stack.enter_context(patch.object(client.time, "sleep"))

    def execute(self, *states):
        with patch.object(client, "kernel_states", side_effect=states):
            client.execute(self.args, self.state, self.factory)

    @staticmethod
    def acknowledge(code, *, output_hook, timeout):
        output_hook({"output_type": "stream", "text": "COLAB_GATEWAY_READY\n"})

    def test_busy_check_is_read_only_and_repeated_at_launch(self):
        self.args.check = True
        self.execute({"current": "idle"})
        for check in (True, False):
            self.args.check = check
            with self.assertRaisesRegex(client.GatewayError, "未重复"):
                self.execute({"current": "busy"})
        self.factory.assert_not_called()
        self.state.store.add.assert_not_called()

    def test_status_uses_the_configured_connection_timeout(self):
        requests = Mock()
        requests.get.return_value.json.return_value = []
        with patch.dict(sys.modules, requests=requests), patch.dict(os.environ, REQUEST_TIMEOUT="90"):
            self.assertEqual(client.kernel_states(self.session), {})
        self.assertEqual(requests.get.call_args.kwargs["timeout"], 90)

    def test_slow_connection_does_not_consume_start_request_lifetime(self):
        clock = Mock(return_value=1000)

        def connect():
            clock.return_value += 55

        self.runtime.execute_code.side_effect = self.acknowledge
        with (
            patch.object(type(self.runtime), "kernel_client", PropertyMock(side_effect=connect), create=True),
            patch.object(client.time, "time", clock),
        ):
            self.execute({"current": "idle"}, {"current": "busy"})
        code = self.runtime.execute_code.call_args.args[0]
        self.assertIn("if time.time() > 1115:", code)

    def test_switch_only_identifies_the_busy_target_before_ssh(self):
        self.args.check = self.args.switch_model = True
        self.execute({"current": "busy", "other": "busy"})
        self.assertEqual(self.output.getvalue(), "current\n")
        self.args.check = False
        with self.assertRaisesRegex(client.GatewayError, "未重复"):
            self.execute({"current": "busy"})
        self.factory.assert_not_called()

    def test_ready_closes_only_the_client_before_checking_the_same_kernel(self):
        order = []
        self.runtime.execute_code.side_effect = self.acknowledge
        self.runtime.stop.side_effect = lambda **kw: order.append("disconnect")

        def statuses(session):
            self.assertIs(session, self.session)
            order.append("query")
            return {"current": "idle" if len(order) == 1 else "busy"}

        with patch.object(client, "kernel_states", side_effect=statuses):
            client.execute(self.args, self.state, self.factory)
        self.assertEqual(order, ["query", "disconnect", "query"])
        self.runtime.stop.assert_called_once_with(shutdown_kernel=False)
        self.assertEqual(self.factory.call_args.kwargs["kernel_id"], "current")
        self.assertIn("可以关闭 Mac", self.output.getvalue())

    def test_first_kernel_is_saved_only_on_the_original_vm(self):
        self.session.kernel_id = None
        self.runtime.execute_code.side_effect = self.acknowledge

        def create(*args, **kwargs):
            self.assertIsNone(kwargs["kernel_id"])
            kwargs["on_kernel_started"]("current")
            return self.runtime

        self.factory.side_effect = create
        self.execute({}, {"current": "busy"})
        self.state.store.add.assert_called_once_with(self.session)
        self.assertEqual(self.session.kernel_id, "current")
        self.state.store.get.return_value = SimpleNamespace(endpoint="other")
        with self.assertRaisesRegex(client.GatewayError, "会话已变化"):
            self.execute({})
        self.assertEqual(self.state.store.add.call_count, 1)

    def test_no_false_success_on_early_exit_or_unrelated_output(self):
        def early_exit(code, *, output_hook, timeout):
            output_hook({"output_type": "error", "text": "COLAB_GATEWAY_READY"})
            output_hook({"output_type": "stream", "text": "still waiting"})

        self.runtime.execute_code.side_effect = early_exit
        with self.assertRaisesRegex(client.GatewayError, "提前结束"):
            self.execute({"current": "idle"})
        self.runtime.stop.assert_called_once_with(shutdown_kernel=False)
        self.assertNotIn("可以关闭", self.output.getvalue())

    def test_no_success_for_missing_idle_or_different_kernel_after_disconnect(self):
        self.runtime.execute_code.side_effect = self.acknowledge
        for after in ({}, {"other": "busy"}, {"current": "idle"}):
            with self.assertRaisesRegex(client.GatewayError, "断开后"):
                self.execute({"current": "idle"}, after)
        self.assertNotIn("可以关闭", self.output.getvalue())

    def test_timeout_does_not_resubmit_or_expose_credentials(self):
        self.runtime.execute_code.side_effect = TimeoutError(self.session.token)
        modules = {
            "colab_cli.common": SimpleNamespace(state=self.state),
            "colab_cli.runtime": SimpleNamespace(ColabRuntime=self.factory),
        }
        with (
            patch.dict(sys.modules, modules),
            patch.object(sys, "argv", ["kernel_gateway.py", "--session", "a100", "--lang", "en"]),
            patch.object(client, "kernel_states", return_value={"current": "idle"}),
            redirect_stderr(self.output),
        ):
            self.assertEqual(client.main(), 1)
        self.runtime.execute_code.assert_called_once()
        self.runtime.stop.assert_called_once_with(shutdown_kernel=False)
        self.assertIn("TimeoutError", self.output.getvalue())
        self.assertNotIn(self.session.token, self.output.getvalue())

    def test_cell_runs_the_real_gateway_and_forwards_only_readiness(self):
        with (
            tempfile.TemporaryDirectory() as home,
            patch.dict(os.environ, {"HOME": home, "TG_BOT_TOKEN": "123:secret"}),
            patch("subprocess.Popen") as launch,
        ):
            proc = launch.return_value.__enter__.return_value
            proc.stdout = ["123:secret\n", "COLAB_GATEWAY_READY\n"]
            proc.wait.return_value = 0
            code = client.kernel_code(self.args)
            self.assertNotIn("123:secret", code)
            exec(code, {})  # noqa: S102 - execute only the locally generated test cell
            command = launch.call_args.args[0]
            self.assertEqual(command[0], "bash")
            self.assertTrue(command[1].endswith("/.config/google-colab/agent/hermes.sh"))
            self.assertEqual(
                command[2:],
                [
                    "--lang",
                    "zh",
                    "--telegram",
                    "--foreground",
                    "--gateway-stage",
                    "background",
                    "--profile",
                    "coder",
                    "--drive",
                ],
            )
            proc.wait.assert_called_once()
            self.assertEqual(self.output.getvalue(), "COLAB_GATEWAY_READY\n")

    def test_expired_queued_cell_never_launches(self):
        self.args.drive = False
        self.args.profile = None
        code = client.kernel_code(self.args)
        self.assertNotIn("--drive", code)
        self.assertNotIn("--profile", code)
        with patch("subprocess.Popen") as launch, patch.object(client.time, "time", return_value=1e12):
            with self.assertRaises(TimeoutError):
                exec(code, {})  # noqa: S102 - verify expiration in the generated cell
            launch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
