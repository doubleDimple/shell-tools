"""Offline management bot tests. No Telegram requests or real Colab allocations."""

import io
import json
import os
import tempfile
import unittest
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import nullcontext, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import telegram_manager as tm

CONFIG = {"admin": 123, "token": "99:example", "lang": "both"}
VM = tm.Machine("a100", "private-endpoint", "A100", True)


def message(text="/start", user=123):
    return {"message": {"message_id": 5, "text": text, "from": {"id": user},
                        "chat": {"type": "private", "id": user}}}


class MenuTests(unittest.TestCase):
    def setUp(self):
        self.backend = Mock()
        self.backend.usage.return_value = (123.45, 0.0, 0)
        self.backend.sessions.return_value = [VM]
        self.api = Mock(return_value={"message_id": 11})
        self.manager = tm.Manager(self.api, 99, CONFIG, self.backend)
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.addCleanup(self.pool.shutdown)

    def dispatch(self, update):
        self.manager.handle(update, self.pool)
        if self.manager.pending:
            self.manager.pending.result(timeout=2)

    def button(self, title):
        rows = next(call.kwargs["reply_markup"]["inline_keyboard"]
                    for call in reversed(self.api.call_args_list) if "reply_markup" in call.kwargs)
        data = next(b["callback_data"] for row in rows for b in row if title in b["text"])
        self.assertLessEqual(len(data.encode()), 64)
        return {"callback_query": {"id": "callback", "from": {"id": 123}, "data": data,
                                   "message": {"message_id": 11, "from": {"id": 99},
                                               "chat": {"type": "private", "id": 123}}}}

    def click(self, title):
        self.dispatch(self.button(title))

    def test_only_bound_user_in_private_chat(self):
        self.dispatch(message(user=456))
        self.dispatch(message("/stop a100"))
        for key, val in (("chat", {"id": -9, "type": "group"}), ("chat", {"id": 777, "type": "private"}),
                         ("from", {"id": 123, "is_bot": True}), ("sender_chat", {"id": -9}),
                         ("forward_origin", {"type": "user"})):
            update = message()
            update["message"][key] = val
            self.dispatch(update)
        self.api.assert_not_called()
        self.dispatch(message())
        for key, val in (("from", {"id": 456}), ("from", {"id": 123, "is_bot": True})):
            update = self.button("Start GPU")
            update["callback_query"][key] = val
            self.dispatch(update)
        for key, val in (("chat", {"id": -5, "type": "supergroup"}), ("from", {"id": 88})):
            update = self.button("Start GPU")
            update["callback_query"]["message"][key] = val
            self.dispatch(update)
        self.assertEqual(self.api.call_count, 1)
        self.assertFalse(self.backend.mock_calls)

    def test_select_gpu_requires_one_time_confirmation(self):
        self.dispatch(message())
        self.click("选 GPU")
        self.assertEqual(len(self.manager.buttons), 8)
        self.click("A100 High-RAM")
        self.backend.start.assert_not_called()
        self.assertIn("个人 Colab · 余额 123.45 个计算单元", self.api.call_args.kwargs["text"])
        self.backend.start.return_value = "started"
        confirm = self.button("Confirm start")
        self.dispatch(confirm)
        self.assertIn("--session a100 --telegram-setup", self.api.call_args.kwargs["text"])
        self.assertNotIn("--gpu", self.api.call_args.kwargs["text"])
        self.dispatch(confirm)
        self.backend.start.assert_called_once_with(("A100", True))
        self.assertIn("/menu", self.api.call_args.kwargs["text"])

    def test_timeout_returns_to_menu_without_another_submission(self):
        self.dispatch(message())
        self.click("选 GPU")
        self.click("A100 High-RAM")
        self.backend.start.return_value = "timeout"
        self.click("确认开机")
        self.assertIn("申请超时，未重试", self.api.call_args.kwargs["text"])
        self.click("运行中")
        self.backend.start.assert_called_once_with(("A100", True))
        self.backend.stop.assert_not_called()

    def test_stop_requires_selection_and_unique_fresh_button(self):
        self.dispatch(message("/menu"))
        self.click("Stop VM")
        self.click("a100")
        self.assertIn("磁盘", self.api.call_args.kwargs["text"])
        confirm = self.button("确认关机")
        self.assertNotIn(VM.endpoint, str(self.api.call_args_list))
        self.assertNotIn(VM.endpoint, str(confirm))
        self.assertNotIn(CONFIG["token"], str(self.api.call_args_list))
        confirm["callback_query"]["message"]["message_id"] = 33
        self.dispatch(confirm)
        confirm["callback_query"]["message"]["message_id"] = 11
        with patch("telegram_manager.time.monotonic", return_value=self.manager.expires + 1):
            self.dispatch(confirm)
        self.click("Cancel")
        self.dispatch(confirm)
        self.backend.stop.assert_not_called()
        self.click("选择关机")
        self.click("a100")
        self.backend.stop.return_value = "stopped"
        self.click("确认关机")
        self.backend.stop.assert_called_once_with(VM)
        self.assertIn("Stopped", self.api.call_args.kwargs["text"])

    def test_busy_and_forged_data_cannot_submit_jobs(self):
        self.dispatch(message())
        forged = self.button("Start GPU")
        forged["callback_query"]["data"] = "stop --all"
        self.dispatch(forged)
        self.manager.pending = Future()
        self.manager.handle(self.button("Start GPU"), self.pool)
        self.assertIn("Working", self.api.call_args.kwargs["text"])
        self.assertFalse(self.backend.mock_calls)

    def test_usage_and_listing_render_safe_fields_and_fail_closed(self):
        self.dispatch(message())
        self.click("Sessions")
        self.assertIn("a100 · A100 High-RAM", self.api.call_args.kwargs["text"])
        self.backend.usage.return_value = (27.5, 13.0, 1)
        self.click("算力余额")
        self.assertIn("27.50", self.api.call_args.kwargs["text"])
        self.backend.sessions.side_effect = RuntimeError("sensitive Google URL")
        output = io.StringIO()
        with redirect_stdout(output):
            self.click("Stop VM")
        self.assertIn("未能确认", self.api.call_args.kwargs["text"])
        self.assertNotIn("sensitive", str(self.api.call_args_list) + output.getvalue())
        self.backend.stop.assert_not_called()

    def test_gpu_choices_without_cloud_project_and_no_vms(self):
        self.backend.sessions.return_value = []
        self.dispatch(message("/help"))
        self.click("开机")
        self.assertIn("个人 Colab GPU", self.api.call_args.kwargs["text"])
        self.assertNotIn("Cloud", self.api.call_args.kwargs["text"])
        self.click("Back")
        self.click("Stop VM")
        self.assertIn("No running VMs", self.api.call_args.kwargs["text"])
        self.backend.stop.assert_not_called()
        self.backend.start.assert_not_called()


class ColabTests(unittest.TestCase):
    def setUp(self):
        self.state = Mock()
        self.backend = tm.Colab(self.state)
        self.assertFalse(self.state.use_public_api)
        self.server = SimpleNamespace(endpoint=VM.endpoint, accelerator=SimpleNamespace(value="A100"),
                                      machine_shape=SimpleNamespace(name="HIGH_RAM"))
        self.state.client.list_assignments.return_value = [self.server]
        self.store = self.state.store
        self.store.list.return_value = {"a100": VM}
        self.store._lock_exclusive.return_value = nullcontext(io.StringIO())
        self.store._load_raw.return_value = {"a100": VM}

    def test_duplicate_and_manual_gpu_options(self):
        with patch("telegram_manager.alloc.create_personal", return_value=0) as create:
            self.assertEqual(self.backend.start(("A100", False)), "existing")
            with self.assertRaises(ValueError):
                self.backend.start(("L4", True))
            create.assert_not_called()
            self.state.client.list_assignments.side_effect = [[], [self.server]]
            self.assertEqual(self.backend.start(("A100", True)), "started")
            create.assert_called_once()
            self.assertEqual(create.call_args.args, ("A100", "a100", True, "en"))
            self.assertIsInstance(create.call_args.kwargs["client"].session, tm.alloc.AllocationSession)

    def test_no_automatic_retry_or_stop_on_error(self):
        self.state.client.list_assignments.return_value = []
        with patch("telegram_manager.alloc.create_personal", return_value=3) as create:
            self.assertEqual(self.backend.start(("T4", False)), "capacity")
            self.assertEqual(create.call_count, 1)
        with patch("telegram_manager.alloc.create_personal", return_value=124) as create:
            self.assertEqual(self.backend.start(("T4", False)), "timeout")
            self.assertEqual(create.call_count, 1)
        self.state.client.unassign.assert_not_called()

    def test_session_lookup_timeout_stops_before_allocation(self):
        self.state.client.list_assignments.side_effect = TimeoutError
        with patch("telegram_manager.alloc.create_personal") as create:
            self.assertEqual(self.backend.start(("T4", False)), "timeout")
            create.assert_not_called()

    def test_same_name_different_machine_cannot_be_stopped(self):
        self.server.endpoint = "replacement"
        self.assertEqual(self.backend.stop(VM), "changed")
        self.state.client.unassign.assert_not_called()
        self.store._save_raw.assert_not_called()

    def test_stop_only_selected_endpoint_and_verify(self):
        self.state.client.list_assignments.side_effect = [[self.server], []]
        self.assertEqual(self.backend.stop(VM), "stopped")
        self.state.client.unassign.assert_called_once_with(VM.endpoint)
        self.assertEqual(self.store._save_raw.call_args.args[1], {})

    def test_missing_ack_does_not_delete_local_state(self):
        self.assertEqual(self.backend.stop(VM), "unknown")
        self.store._save_raw.assert_not_called()


class ConfigTests(unittest.TestCase):
    def test_bind_hidden_token_one_admin_and_private_file(self):
        args = SimpleNamespace(setup=True, lang="zh", telegram_lang="both")
        with (
            tempfile.TemporaryDirectory() as root,
            patch.object(tm, "CONFIG", Path(root) / "manager.json"),
            patch.object(tm.getpass, "getpass", return_value=CONFIG["token"]),
            patch("builtins.input", side_effect=["123", "-9"]),
            redirect_stdout(io.StringIO()) as output,
        ):
            config = tm.config_for(args)
            self.assertEqual(config, CONFIG)
            tm.save_config(config)
            self.assertEqual(os.stat(tm.CONFIG).st_mode & 0o777, 0o600)
            self.assertEqual(json.loads(tm.CONFIG.read_text()), CONFIG)
            self.assertNotIn(CONFIG["token"], output.getvalue())
            with self.assertRaises(SystemExit):
                tm.config_for(args)
            args.setup = False
            self.assertEqual(tm.config_for(args), config)

    def test_network_error_does_not_log_bot_token(self):
        api = tm.Telegram(CONFIG["token"])
        with (
            patch("urllib.request.urlopen", side_effect=OSError(CONFIG["token"])),
            self.assertRaises(tm.TelegramError) as exc,
        ):
            api("getMe")
        self.assertNotIn(CONFIG["token"], str(exc.exception))


if __name__ == "__main__":
    unittest.main()
