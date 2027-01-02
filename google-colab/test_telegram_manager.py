"""Offline management bot tests. No Telegram requests or real Colab allocations."""

import io
import json
import os
import tempfile
import threading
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
        self.backend.started_machine = VM
        self.backend.models.return_value = {"status": "info", "memory": 40536, "disk": 95,
                                            "models": ["qwen3:14b"], "ollama": True}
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

    def test_fresh_start_goes_directly_to_verified_machine(self):
        self.backend.start.return_value = "started"
        self.dispatch(message())
        for label in ("选 GPU", "A100 High-RAM", "确认开机", "安装模型"):
            self.click(label)
        self.backend.models.assert_called_once_with(VM)
        self.assertIn("39.6 GiB", self.api.call_args.kwargs["text"])
        self.assertNotIn("llama3.1:70b", str(self.api.call_args.kwargs))
        self.click("qwen3.5:35b")
        self.assertIn("不切换 Hermes", self.api.call_args.kwargs["text"])
        confirm = self.button("Confirm install")
        with patch("telegram_manager.time.monotonic", return_value=self.manager.expires + 1):
            self.dispatch(confirm)
        self.click("取消")
        self.dispatch(confirm)
        self.backend.models.assert_called_once_with(VM)
        self.backend.start.assert_called_once_with(("A100", True))

    def test_select_second_session_install_once_and_receive_private_result(self):
        t4 = tm.Machine("second", "other-endpoint", "T4", False)
        self.backend.sessions.return_value = [VM, t4]
        self.backend.models.return_value.update(memory=15360, models=["qwen3:14b", "bad token\n", "xyz:cloud"])
        self.dispatch(message("/menu"))
        self.click("运行中实例")
        self.click("second")
        self.assertIn("15.0 GiB", self.api.call_args.kwargs["text"])
        self.assertIn("qwen3:14b", self.api.call_args.kwargs["text"])
        self.click("安装模型")
        markup = str(self.api.call_args.kwargs["reply_markup"])
        self.assertNotIn("qwen3:14b", markup)
        self.assertNotIn("qwen3:32b", markup)
        self.click("llama3.1:8b")
        self.assertIn(t4.label, self.api.call_args.kwargs["text"])
        self.backend.models.assert_called_once_with(t4)
        entered, release, notified = threading.Event(), threading.Event(), threading.Event()

        def download(target, tag):
            entered.set()
            release.wait(5)
            return {"status": "installed"}

        def notify(method, **data):
            if method == "sendMessage" and "安装完成" in data.get("text", ""):
                notified.set()
            return {"message_id": 11}

        self.api.side_effect = notify
        self.backend.models.side_effect = download
        confirm = self.button("确认安装")
        try:
            self.dispatch(confirm)
            self.assertTrue(entered.wait(2))
            self.dispatch(confirm)
            self.click("安装状态")
            self.assertIn("正在安装", self.api.call_args.kwargs["text"])
            self.click("算力余额")
            self.backend.usage.assert_called_once()
            self.click("选择关机")
            self.click("second")
            self.assertIn("中断安装", self.api.call_args.kwargs["text"])
        finally:
            release.set()
        self.assertTrue(notified.wait(2))
        self.assertEqual(self.api.call_args.kwargs["chat_id"], 123)
        self.assertEqual(self.backend.models.call_count, 2)
        self.backend.models.assert_called_with(t4, "llama3.1:8b")
        self.click("取消")  # 安装通知不能破坏正在显示的菜单。
        self.click("安装状态")
        self.assertIn("Installed and verified", self.api.call_args.kwargs["text"])
        for secret in (t4.endpoint, VM.endpoint, "bad token", "xyz:cloud"):
            self.assertNotIn(secret, str(self.api.call_args_list))
        self.backend.start.assert_not_called()
        self.backend.stop.assert_not_called()

    def test_install_menu_does_not_allocate_or_offer_cpu(self):
        self.dispatch(message())
        self.backend.sessions.return_value = []
        self.click("安装模型")
        self.assertIn("No running VMs", self.api.call_args.kwargs["text"])
        cpu = tm.Machine("cpu", "private", "CPU", False)
        self.backend.sessions.return_value = [cpu]
        self.click("安装模型")
        self.assertIn("No supported GPU", self.api.call_args.kwargs["text"])
        self.backend.sessions.return_value = [cpu, VM]
        self.click("安装模型")
        self.assertNotIn("cpu", str(self.api.call_args.kwargs))
        self.backend.models.return_value = {"status": "changed"}
        self.click("a100")
        self.assertIn("实例已变化", self.api.call_args.kwargs["text"])
        self.backend.start.assert_not_called()

    def test_install_error_does_not_expose_remote_details(self):
        job = tm.Installation(VM, "qwen3:14b", 0)
        for error, text in ((RuntimeError("sensitive Google URL"), "无法确认"), (TimeoutError(), "等待超时")):
            self.backend.models.side_effect = error
            self.manager.install_worker(job)
            self.assertIn(text, self.api.call_args.kwargs["text"])
            self.assertNotIn("sensitive", str(self.api.call_args_list))

    def test_unready_vm_manual_refresh_does_not_request_a_new_gpu(self):
        self.backend.models.side_effect = [RuntimeError("private proxy details"), self.backend.models.return_value]
        self.dispatch(message())
        self.click("安装模型")
        self.click("a100")
        self.assertIn("刚开机", self.api.call_args.kwargs["text"])
        self.assertNotIn("private proxy", str(self.api.call_args_list))
        self.backend.models.assert_called_once_with(VM)
        self.click("刷新")
        self.assertIn("qwen3:32b", str(self.api.call_args.kwargs["reply_markup"]))
        self.assertEqual(self.backend.models.call_count, 2)
        self.backend.start.assert_not_called()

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
            self.assertEqual(self.backend.started_machine, VM)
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

    def test_install_only_on_exact_assignment_with_fresh_proxy(self):
        proxy = self.server.runtime_proxy_info = SimpleNamespace(
            url="https://vm.invalid/", token="token", token_expires_in_seconds=900)
        with patch("telegram_manager.model_task", return_value={"status": "installed"}) as task:
            self.assertEqual(self.backend.models(VM, "qwen3:14b;whoami")["status"], "invalid")
            self.server.endpoint = "new"
            self.store.list.return_value = {"a100": tm.Machine("a100", "new", "A100", True)}
            self.assertEqual(self.backend.models(VM, "qwen3:14b")["status"], "changed")
            self.server.endpoint = VM.endpoint
            self.store.list.return_value = {"a100": VM}
            proxy.token_expires_in_seconds = 0
            self.assertEqual(self.backend.models(VM)["status"], "unknown")
            task.assert_not_called()
            proxy.token_expires_in_seconds = 90
            self.assertEqual(self.backend.models(VM, "qwen3:14b")["status"], "installed")
            task.assert_called_once_with(proxy, "qwen3:14b")
        self.state.client.unassign.assert_not_called()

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


class FullFeatureMenuTests(unittest.TestCase):
    def setUp(self):
        self.backend = Mock()
        self.backend.usage.return_value = (88.0, 9.59, 1)
        self.backend.sessions.return_value = [VM]
        self.backend.started_machine = VM
        self.backend.last_diagnosis = {}
        self.backend.models.return_value = {
            "status": "info",
            "memory": 40536,
            "memory_used": 10240,
            "disk": 75,
            "models": ["qwen3.5:35b"],
            "ollama": True,
            "uptime": 3720,
            "hermes_installed": True,
            "hermes_model": "qwen3.5:35b",
            "hermes_profile": "default",
            "gateway_running": True,
            "gateway_pid": 4321,
            "drive_mounted": True,
            "drive_snapshots": 2,
            "drive_profiles": ["default"],
        }
        self.api = Mock(return_value={"message_id": 11})
        self.manager = tm.Manager(self.api, 99, dict(CONFIG), self.backend)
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
        return {"callback_query": {"id": "cb", "from": {"id": 123}, "data": data,
                                   "message": {"message_id": 11, "from": {"id": 99},
                                               "chat": {"type": "private", "id": 123}}}}

    def click(self, title):
        self.dispatch(self.button(title))

    def test_hermes_chat_bot_setup_and_kernel_launch_from_telegram(self):
        self.dispatch(message("/menu"))
        self.click("Hermes")
        self.click("a100")
        self.assertIn("PID 4321", self.api.call_args.kwargs["text"])
        # 启动聊天机器人前未配置 chat_token，自动引导配置并校验不能与管理 Bot 相同。
        self.click("启动/切换内核聊天机器人")
        self.assertIn("独立的聊天 Bot Token", self.api.call_args.kwargs["text"])
        self.click("设置聊天 Bot Token")
        self.dispatch(message(CONFIG["token"]))
        self.assertIn("与当前管理机器人相同", self.api.call_args.kwargs["text"])
        # 重新输入合法的独立聊天 Bot Token，自动删除明文消息并保存。
        self.dispatch(message("/menu"))
        self.click("Hermes")
        self.click("聊天机器人配置")
        self.click("设置聊天 Bot Token")
        fake_chat_bot = Mock(side_effect=lambda m, **kw: {"username": "hermes_chat_bot"} if m == "getMe" else {})
        with patch.object(tm, "Telegram", return_value=fake_chat_bot):
            self.dispatch(message("777:separate_chat_secret_token"))
        self.assertTrue(any(c.args[0] == "deleteMessage" for c in self.api.call_args_list))
        self.assertIn("@hermes_chat_bot", self.api.call_args.kwargs["text"])
        self.assertNotIn("separate_chat_secret_token", str(self.api.call_args_list))

        # 触发 Hermes + 内核聊天网关后台部署。
        done = threading.Event()
        self.backend.launch_hermes.return_value = {"status": "gateway_ready"}

        def notify(method, **data):
            if method == "sendMessage" and "已在 Colab 内核后台启动" in data.get("text", ""):
                done.set()
            return {"message_id": 11}

        self.api.side_effect = notify
        self.dispatch(message("/menu"))
        self.click("Hermes")
        self.click("a100")
        self.click("启动/切换内核聊天机器人")
        self.click("qwen3.5:35b")
        self.click("确认执行")
        self.assertTrue(done.wait(2))
        self.backend.launch_hermes.assert_called_once()
        self.assertTrue(self.backend.launch_hermes.call_args.kwargs["with_gateway"])

    def test_drive_backup_before_stop_aborts_if_backup_fails(self):
        self.dispatch(message("/menu"))
        self.click("选择关机")
        self.click("a100")
        self.backend.drive_snapshot.return_value = {"status": "failed", "detail": "Drive offline"}
        self.click("先备份 Hermes")
        self.backend.stop.assert_not_called()
        self.assertIn("取消关机", self.api.call_args.kwargs["text"])

        self.dispatch(message("/menu"))
        self.click("选择关机")
        self.click("a100")
        self.backend.drive_snapshot.return_value = {"status": "drive_backed_up"}
        self.backend.stop.return_value = "stopped"
        self.click("先备份 Hermes")
        self.backend.stop.assert_called_once_with(VM)
        self.assertIn("安全关机", self.api.call_args.kwargs["text"])

    def test_drive_interactive_mount_approval_via_telegram_button(self):
        self.backend.models.return_value["drive_mounted"] = False
        prompted = threading.Event()
        finished = threading.Event()

        def fake_mount(target, on_auth_url):
            approved = on_auth_url("https://accounts.google.com/o/oauth2/auth?client_id=test")
            return {"status": "drive_mounted" if approved else "cancelled"}

        def api_hook(method, **data):
            text = data.get("text", "")
            if method == "sendMessage" and "accounts.google.com" in text:
                prompted.set()
                return {"message_id": 55}
            if method == "sendMessage" and "挂载成功" in text:
                finished.set()
            return {"message_id": 11}

        self.api.side_effect = api_hook
        self.backend.mount_drive.side_effect = fake_mount
        self.dispatch(message("/menu"))
        self.click("Google Drive")
        self.click("a100")
        self.click("挂载 Google Drive")
        self.click("确认挂载")
        self.assertTrue(prompted.wait(2))
        auth_call = next(c for c in reversed(self.api.call_args_list)
                         if "accounts.google.com" in c.kwargs.get("text", ""))
        approve_data = auth_call.kwargs["reply_markup"]["inline_keyboard"][0][0]["callback_data"]
        self.manager.handle({"callback_query": {
            "id": "auth-cb",
            "from": {"id": 123},
            "data": approve_data,
            "message": {"message_id": 55, "from": {"id": 99}, "chat": {"type": "private", "id": 123}},
        }}, self.pool)
        self.assertTrue(finished.wait(2))

    def test_settings_ipv4_diagnostics_attach_and_denylisted_notice(self):
        unnamed = tm.Machine("?", "hidden-ep", "A100", False)
        named = tm.Machine("a100", "hidden-ep", "A100", False)
        self.backend.sessions.return_value = [unnamed]
        self.backend.attach_machine.return_value = named
        self.dispatch(message("/sessions"))
        self.click("? · A100")
        self.click("登记本机会话名")
        self.backend.attach_machine.assert_called_once_with(unnamed)

        self.backend.diagnose_network.return_value = {
            "family": "IPv6 preferred (dual-stack)",
            "ipv4_only": False,
            "proxy_enabled": False,
            "proxy_scheme": "",
            "tunnel_ok": True,
            "latency_ms": 120,
            "balance": 88.0,
            "active_count": 1,
            "last_diagnosis": {"kind": "fast_503", "code": 503, "outcome": None, "elapsed": 0.9},
        }
        self.dispatch(message("/menu"))
        self.click("网络与设置")
        self.click("连通性诊断")
        self.assertIn("IPv6", self.api.call_args.kwargs["text"])
        self.click("返回设置")
        with patch.object(tm.alloc, "apply_network_settings") as apply_net:
            self.click("开启强制 IPv4")
            apply_net.assert_called_once_with("", True)
        self.assertTrue(self.manager.config.get("ipv4_only"))

        # Denylisted outcome=5 allocation surfaces explicit guidance instead of generic unknown.
        self.backend.start.return_value = "unknown"
        self.backend.last_diagnosis = {"kind": "denylisted", "code": 503, "outcome": 5, "elapsed": 0.5}
        self.dispatch(message("/menu"))
        self.click("选 GPU")
        self.click("T4")
        self.click("确认开机")
        self.assertIn("outcome=5", self.api.call_args.kwargs["text"])
        self.assertNotIn("hidden-ep", str(self.api.call_args_list))


if __name__ == "__main__":
    unittest.main()
