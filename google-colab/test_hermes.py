"""Offline tests. No Colab account, model download or Telegram connection needed."""

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

import hermes_colab as agent


class ProgressTests(unittest.TestCase):
    def test_slow_request_reports_elapsed_time_and_stops_on_failure(self):
        tick = threading.Event()
        workers = []

        def record(line):
            if "已等待" in line:
                workers.append(threading.current_thread())
                tick.set()

        with (
            patch.object(agent, "info", side_effect=record) as output,
            self.assertRaises(agent.SetupError),
            agent.waiting("加载模型", interval=0.01),
        ):
            self.assertTrue(tick.wait(timeout=2))
            raise agent.SetupError("failed")
        self.assertEqual(output.call_args_list[0].args, ("加载模型",))
        self.assertFalse(workers[0].is_alive())

    def test_timeout_includes_diagnostics(self):
        with patch.object(agent.urllib.request, "build_opener") as opener:
            for error in (TimeoutError(), agent.urllib.error.URLError(TimeoutError())):
                opener.return_value.open.side_effect = error
                with self.assertRaisesRegex(agent.SetupError, "300.*ollama ps.*ollama.log"):
                    agent.api("/api/create", timeout=300)


class AgentTests(unittest.TestCase):
    def setUp(self):
        environment = patch.dict(os.environ, {})
        environment.start()
        self.addCleanup(environment.stop)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for key, value in (
            ("ROOT", self.root),
            ("BOT_ENV", self.root / "bot.env"),
            ("WORKSPACE", self.root / "content"),
        ):
            override = patch.object(agent, key, value)
            override.start()
            self.addCleanup(override.stop)
        agent.WORKSPACE.mkdir()
        self.metadata = {
            "qwen3:14b": {"capabilities": ["tools"], "model_info": {"qwen3.context_length": 40960}},
            "qwen3.5:35b": {"capabilities": ["tools"], "model_info": {"qwen35.context_length": 262144}},
            "chat:latest": {"capabilities": ["completion"]},
        }
        self.tags = dict.fromkeys(self.metadata, "abcdef1234567")
        self.tools = [{"function": {"name": "colab_check", "arguments": '{"value": 7}'}}]
        self.created = []
        self.serving_context = agent.CONTEXT
        fake = patch.object(agent, "api", side_effect=self.api)
        fake.start()
        self.addCleanup(fake.stop)

    def api(self, path, body=None, **kwargs):
        if path == "/api/tags":
            return {"models": [{"name": tag, "digest": value} for tag, value in self.tags.items()]}
        if path == "/api/show":
            return self.metadata[body["model"]]
        if path == "/api/create":
            self.created.append(body)
            self.tags[body["model"]] = "alias-digest"
            return {"status": "success"}
        if path == "/v1/chat/completions":
            self.current = body["model"]
            return {"choices": [{"message": {"tool_calls": self.tools}}]}
        if path == "/api/ps":
            return {"models": [{"name": self.current, "context_length": self.serving_context}]}
        self.fail(path)

    def run_agent(self, *args):
        with (
            patch.object(sys, "platform", "linux"),
            patch.object(sys, "argv", ["hermes.sh", "--no-launch", *args]),
            patch.object(agent, "gpu_info", return_value=("A100", 40536)),
            patch.object(agent, "install_hermes") as install,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            agent.main()
            install.assert_called_once()

    def test_reuse_compatible_only_and_preserve_configuration(self):
        self.tags["qwen3-14b-code:latest"] = "synthetic"
        self.tags["colab-hermes-prev:hash"] = "synthetic"
        config = self.root / "config.yaml"
        original = "model: old\nmemory:\n  enabled: true\nterminal:\n  timeout: 99\n"
        config.write_text(original)
        env = self.root / ".env"
        env.write_text("MY_KEY=kept\nGATEWAY_ALLOW_ALL_USERS=true\nTELEGRAM_ALLOW_ALL_USERS=true\n")
        with patch.dict(os.environ, {}, clear=False), patch.object(subprocess, "run") as run:
            self.run_agent()
            self.run_agent()
            run.assert_not_called()
        self.assertEqual(len(self.created), 1)
        self.assertEqual(self.created[0]["from"], "qwen3.5:35b")
        self.assertEqual(self.created[0]["parameters"], {"num_ctx": 64000})
        data = yaml.safe_load(config.read_text())
        self.assertEqual(data["model"]["default"], self.created[0]["model"])
        self.assertEqual(data["model"]["base_url"], "http://127.0.0.1:11434/v1")
        self.assertEqual(data["terminal"]["timeout"], 99)
        self.assertTrue(data["memory"]["enabled"])
        self.assertFalse(data["gateway"]["allow_all_users"])
        self.assertEqual((self.root / "config.yaml.pre-colab").read_text(), original)
        self.assertIn("MY_KEY=kept", env.read_text())
        self.assertNotIn("USERS=true", env.read_text())
        self.assertEqual(env.stat().st_mode & 0o777, 0o600)

    def test_invalid_model_and_tool_replies_do_not_overwrite_config(self):
        config = self.root / "config.yaml"
        config.write_text("model: old\n")
        for model in ["qwen3:14b", "chat", "x;false", "../bad", "bad:cloud"]:
            with self.subTest(model=model), self.assertRaises(agent.SetupError):
                self.run_agent("--model", model)
        self.serving_context = 8192
        with self.assertRaisesRegex(agent.SetupError, "8192"):
            self.run_agent()
        self.serving_context = agent.CONTEXT
        for tools in ([], [{"function": {"name": "colab_check", "arguments": "wrong"}}]):
            self.tools = tools
            with self.assertRaises(agent.SetupError):
                self.run_agent()
        self.assertEqual(config.read_text(), "model: old\n")
        self.assertFalse((self.root / ".env").exists())

    def test_profiles_and_telegram(self):
        home = self.root / "profiles" / "dev"
        home.mkdir(parents=True)
        (home / "config.yaml").write_text("model: old")
        (self.root / "active_profile").write_text("dev")
        self.assertEqual(agent.select_profile("", False), ("dev", home))
        with self.assertRaises(agent.SetupError):
            agent.select_profile("../dev", False)
        with patch.dict(os.environ, {}, clear=True), patch.object(sys.stdin, "isatty", return_value=False):
            settings = {"TG_BOT_TOKEN": "123:abc_DEF"}
            for ids in ("", "*", "-42", "1,bob", "42, 73"):
                settings["TG_ALLOWED_IDS"] = ids
                with self.assertRaises(agent.SetupError):
                    agent.telegram_settings(home, settings)
            settings.update(TG_ADMIN_ID="42", TG_USER_IDS="73", TG_GROUP_IDS="-10078")
            telegram = agent.telegram_settings(home, settings)
            agent.configure(home, "model", telegram)
            self.assertEqual(agent.telegram_settings(home, {}), telegram)
        self.assertFalse((self.root / ".env").exists())
        for folder in (home, self.root):
            config = yaml.safe_load((folder / "config.yaml").read_text())
            self.assertIn("colab-telegram-roles", config["plugins"]["enabled"])
            plugin = folder / "plugins" / "colab-telegram-roles"
            self.assertTrue((plugin / "__init__.py").is_file())
        self.assertNotIn("model", yaml.safe_load((self.root / "config.yaml").read_text()))
        env = agent.env_values(home / ".env")
        self.assertEqual(env["TELEGRAM_ALLOWED_USERS"], "42")
        self.assertEqual(env["TELEGRAM_ALLOWED_CHATS"], "42")
        self.assertEqual(env["TELEGRAM_GROUP_ALLOWED_USERS"], "")
        self.assertEqual(env["TELEGRAM_GROUP_ALLOWED_CHATS"], "")
        self.assertEqual(env["TELEGRAM_ALLOW_ALL_USERS"], "false")
        policy = self.root / "colab-telegram" / "123.json"
        self.assertEqual(policy.stat().st_mode & 0o777, 0o600)
        self.assertNotIn("abc_DEF", policy.read_text())
        self.assertNotIn("abc_DEF", (home / "config.yaml").read_text())

    def test_telegram_edit_and_revoke(self):
        settings = {"TG_BOT_TOKEN": "123:abc_DEF", "TG_ALLOWED_IDS": "42"}
        (self.root / "config.yaml").write_text(
            "telegram:\n  group_allowed_chats: ['*']\n  extra:\n    guest_mode: true\n    reactions: false\n"
        )
        with patch.dict(os.environ, {}, clear=True), patch.object(sys.stdin, "isatty", return_value=True):
            with patch("builtins.input", side_effect=["", "73, 74", "-1001,-1002"]):
                telegram = agent.telegram_settings(self.root, settings, True)
                agent.configure(self.root, "model", telegram)
            self.assertEqual(telegram["admin"], "42")
            self.assertEqual(telegram["users"], "73,74")
            with patch("builtins.input", side_effect=["99", "-", "-"]):
                telegram = agent.telegram_settings(self.root, settings, True)
                agent.configure(self.root, "model", telegram)
            current = agent.telegram_settings(self.root, settings)
            self.assertEqual((current["admin"], current["groups"], current["users"]), ("99", "", ""))
            config = yaml.safe_load((self.root / "config.yaml").read_text())
            self.assertEqual(config["telegram"], {"extra": {"reactions": False}})
            self.assertEqual(config["plugins"]["enabled"].count("colab-telegram-roles"), 1)
            self.assertEqual(agent.env_values(self.root / ".env")["TELEGRAM_ALLOWED_USERS"], "99")
            with patch.dict(os.environ, {"GATEWAY_ALLOWED_USERS": "1"}), self.assertRaises(agent.SetupError):
                agent.telegram_settings(self.root, {})
            (self.root / "pairing").mkdir()
            (self.root / "pairing" / "telegram-approved.json").write_text('{"42": {}}')
            with self.assertRaisesRegex(agent.SetupError, "pairing list"):
                agent.telegram_settings(self.root, {})

    def test_gateway_needs_a_live_connected_telegram(self):
        state = self.root / "gateway_state.json"
        settings = {"token": "123:fake"}
        ready = self.root / "colab-telegram" / "123.ready"
        ready.parent.mkdir()
        with patch.object(subprocess, "Popen") as launch, patch.object(agent.time, "sleep"):
            child = launch.return_value
            child.pid = 42
            child.poll.return_value = None
            state.write_text(
                json.dumps(
                    {"pid": 41, "gateway_state": "running", "platforms": {"telegram": {"state": "connected"}}}
                )
            )
            with self.assertRaises(agent.SetupError):
                agent.start_gateway("default", settings)
            child.terminate.assert_called_once()
            state.write_text(
                json.dumps(
                    {"pid": 42, "gateway_state": "running", "platforms": {"telegram": {"state": "connected"}}}
                )
            )
            ready.write_text("42")
            with self.assertRaisesRegex(agent.SetupError, "权限插件"):
                agent.start_gateway("default", settings)
            self.assertEqual(child.terminate.call_count, 2)
            child.poll.side_effect = lambda: ready.write_text("42") and None
            agent.start_gateway("default", settings)
            self.assertEqual(child.terminate.call_count, 2)
            self.assertTrue(launch.call_args.kwargs["start_new_session"])
            agent.start_gateway("default", settings, foreground=True)
            self.assertFalse(launch.call_args.kwargs["start_new_session"])

    def test_notice_preferences_survive_restart_only_with_same_admin(self):
        settings = {"token": "123:fake", "profile": "default", "admin": "42", "users": "", "groups": ""}
        path = agent.telegram_roles.policy_file(self.root, settings["token"])
        agent.configure(self.root, "model", settings)
        policy = json.loads(path.read_text())
        self.assertEqual(policy["idle_minutes"], 10)
        path.write_text(json.dumps({**policy, "idle_minutes": 25, "hourly": False}))
        agent.configure(self.root, "new-model", settings)
        self.assertEqual(json.loads(path.read_text())["idle_minutes"], 25)
        self.assertFalse(json.loads(path.read_text())["hourly"])
        agent.configure(self.root, "new-model", {**settings, "admin": "55"})
        self.assertEqual(json.loads(path.read_text())["idle_minutes"], 10)
        self.assertNotIn("hourly", json.loads(path.read_text()))

    def test_telegram_language_follows_setup_and_survives_model_changes(self):
        settings = {"token": "123:fake", "profile": "default", "admin": "42", "users": "", "groups": "-11"}
        path = agent.telegram_roles.policy_file(self.root, settings["token"])
        with patch.object(agent, "LANG", "en"):
            agent.configure(self.root, "model", settings)
        policy = json.loads(path.read_text())
        self.assertEqual(policy["lang"], "en")
        path.write_text(json.dumps({**policy, "lang": "both", "hourly": False}))
        with patch.object(agent, "LANG", "zh"):
            agent.configure(self.root, "new", settings)
            self.assertEqual(json.loads(path.read_text())["lang"], "both")
            agent.configure(self.root, "new", {**settings, "lang": "zh"})
            self.assertEqual(json.loads(path.read_text())["lang"], "zh")
            self.assertFalse(json.loads(path.read_text())["hourly"])
            agent.configure(self.root, "new", {**settings, "lang": "en"})
            agent.configure(self.root, "new", {**settings, "admin": "99"})
            self.assertEqual(json.loads(path.read_text())["lang"], "zh")

    def test_telegram_lang_is_saved_at_preparation_and_does_not_change_ui_language(self):
        args = [
            "hermes.sh", "--lang", "en", "--telegram", "--foreground",
            "--gateway-stage", "prepare", "--telegram-lang", "both",
        ]
        with (
            patch.object(sys, "platform", "linux"),
            patch.object(sys, "argv", args),
            patch.object(agent, "LANG", "zh"),
            patch.dict(os.environ, {"TG_BOT_TOKEN": "123:fake", "TG_ADMIN_ID": "42"}),
            patch.object(agent, "gpu_info", return_value=("A100", 40536)),
            patch.object(agent, "install_hermes"),
            patch.object(agent, "start_gateway") as start,
            contextlib.redirect_stdout(io.StringIO()) as output,
        ):
            agent.main()
            start.assert_not_called()
            self.assertIn("Telegram system language", output.getvalue())
            policy = json.loads((self.root / "colab-telegram/123.json").read_text())
            self.assertEqual(policy["lang"], "both")
            self.assertEqual(policy["admin"], "42")
            self.assertNotIn("123:fake", output.getvalue())

    def test_old_telegram_policy_gets_default_idle_but_explicit_off_survives_restarts(self):
        settings = {"token": "123:fake", "profile": "default", "admin": "42", "users": "73", "groups": "-11"}
        path = agent.telegram_roles.policy_file(self.root, settings["token"])
        path.parent.mkdir()
        old = {k: v for k, v in settings.items() if k != "token"}
        old.update(hourly=False, model="model")
        path.write_text(json.dumps(old))
        agent.configure(self.root, "model", settings)
        self.assertEqual(json.loads(path.read_text()), {**old, "idle_minutes": 10, "lang": "zh"})
        path.write_text(json.dumps({**old, "idle_minutes": 0}))
        for _ in range(2):
            agent.configure(self.root, "model", settings)
            self.assertEqual(json.loads(path.read_text()), {**old, "idle_minutes": 0, "lang": "zh"})

    def test_foreground_setup_and_kernel_share_only_saved_settings(self):
        args = ["hermes.sh", "--telegram", "--foreground", "--gateway-stage"]
        settings = {"TG_BOT_TOKEN": "123:secret", "TG_ADMIN_ID": "42", "TG_GROUP_IDS": "-10011"}
        with (
            patch.object(sys, "platform", "linux"),
            patch.object(agent, "gpu_info", return_value=("A100", 40536)),
            patch.object(agent, "install_hermes") as install,
            patch.object(agent, "start_gateway") as start,
            patch.object(agent, "watch_gateway") as watch,
            contextlib.redirect_stdout(io.StringIO()) as output,
        ):
            with patch.object(sys, "argv", [*args, "prepare"]), patch.dict(os.environ, settings):
                agent.main()
                start.assert_not_called()
            start.return_value.wait.return_value = 0
            with (
                patch.object(sys, "argv", [*args, "run"]),
                patch.dict(os.environ, {"TG_BOT_TOKEN": "456:wrong"}),
            ):
                agent.main()
                self.assertNotIn("TG_BOT_TOKEN", os.environ)
            install.assert_called_once()
            start.assert_called_once_with(
                "default",
                {"token": "123:secret", "profile": "default", "admin": "42", "users": "", "groups": "-10011"},
                foreground=True,
            )
            self.assertNotIn("123:secret", output.getvalue())
            start.return_value.wait.assert_called_once_with(timeout=None)
            watch.assert_not_called()
            (self.root / "colab-telegram" / "123.json").unlink()
            with (
                patch.object(sys, "argv", [*args, "run"]),
                self.assertRaisesRegex(agent.SetupError, "telegram-setup"),
            ):
                agent.main()
            self.assertEqual(start.call_count, 1)

    def test_foreground_stops_and_saves_drive_on_interrupt(self):
        with (
            patch.object(subprocess, "Popen") as launch,
            patch.object(agent, "periodic_backup") as periodic,
            patch.object(agent, "save_drive") as save,
            self.assertRaises(SystemExit) as exit_code,
        ):
            backup = object()
            child = launch.return_value
            child.wait.side_effect = [subprocess.TimeoutExpired("hermes", 60), KeyboardInterrupt, 0]
            agent.wait_in_foreground(child, backup, gateway=True)
        self.assertEqual(exit_code.exception.code, 130)
        child.terminate.assert_called_once()
        periodic.assert_called_once_with(backup)
        save.assert_called_once_with(backup)

    def test_background_kernel_acknowledges_verified_gateway_and_keeps_drive(self):
        (agent.WORKSPACE / "drive" / "MyDrive").mkdir(parents=True)
        settings = {"token": "123:private", "profile": "default", "admin": "42", "users": "", "groups": ""}
        agent.configure(self.root, "model", settings)
        args = ["hermes.sh", "--telegram", "--foreground", "--gateway-stage", "background", "--drive"]
        with (
            patch.object(sys, "platform", "linux"),
            patch.object(sys, "argv", args),
            patch.object(Path, "is_mount", return_value=True),
            patch.object(agent, "start_gateway") as start,
            patch.object(agent, "wait_in_foreground") as wait,
            patch.object(agent, "watch_gateway") as watch,
            contextlib.redirect_stdout(io.StringIO()) as output,
        ):
            start.side_effect = agent.SetupError("plugin not ready")
            with self.assertRaisesRegex(agent.SetupError, "plugin not ready"):
                agent.main()
            self.assertNotIn("COLAB_GATEWAY_READY", output.getvalue())

            def connected(child, backup, **kwargs):
                self.assertTrue(kwargs["gateway"])
                self.assertIs(child, start.return_value)
                self.assertIsInstance(backup, agent.hermes_drive.DriveBackup)
                self.assertIn("COLAB_GATEWAY_READY", output.getvalue())
                # 第二个内核不能替换仍在执行的同一台机器上的网关。
                with self.assertRaisesRegex(agent.SetupError, "已有内核"):
                    agent.main()

            start.side_effect = None
            wait.side_effect = connected
            agent.main()
            self.assertEqual(start.call_count, 2)
            start.assert_called_with("default", settings, foreground=True)
            wait.assert_called_once()
            watch.assert_not_called()
            self.assertEqual(output.getvalue().count("COLAB_GATEWAY_READY"), 1)
            self.assertNotIn("123:private", output.getvalue())

    def test_model_fallback(self):
        self.assertEqual(agent.recommended_model(40536), "qwen3.5:35b")
        self.assertEqual(agent.recommended_model(81200), "qwen3.5:35b")
        self.assertEqual(agent.recommended_model(23034), "qwen3.5:9b")
        self.assertEqual(agent.select_model({}, [], "small", False, "GPU"), "small")

    def test_model_menu_respects_vram_and_avoids_duplicates(self):
        preferred = ["qwen3.5:35b"]
        with patch.object(agent, "pick", return_value=0) as pick, contextlib.redirect_stdout(io.StringIO()):
            tag = agent.select_model(self.tags, preferred, preferred[0], True, "A100", 40536)
            self.assertEqual(tag, preferred[0])
            options = pick.call_args.args[2]
            self.assertIn("当前模型", options[0])
            self.assertEqual(sum("qwen3.5:35b" in opt for opt in options), 1)
            self.assertTrue(any("gemma4:26b" in opt for opt in options))
            self.assertTrue(any("devstral:24b" in opt for opt in options))
            self.assertFalse(any("llama3.1:70b" in opt or "chat:latest" in opt for opt in options))
            agent.select_model({}, [], "qwen3.5:9b", True, "T4", 15000)
            small = pick.call_args.args[2]
            self.assertTrue(any("llama3.1:8b" in opt for opt in small))
            self.assertFalse(any("gemma4:26b" in opt or "qwen3.5:35b" in opt for opt in small))
            self.assertIn("llama3.1:70b", agent.model_choices(81200))

    def test_telegram_setup_prompts_for_model_and_respects_explicit_tag(self):
        settings = {"token": "123:fake", "profile": "default", "admin": "42", "users": "", "groups": ""}
        self.metadata["llama3.1:8b"] = self.metadata["qwen3.5:35b"]
        self.tags["llama3.1:8b"] = "second-model"
        args = ["hermes.sh", "--telegram-setup", "--foreground", "--gateway-stage", "prepare"]
        with (
            patch.object(sys, "platform", "linux"),
            patch.object(sys, "argv", args),
            patch.object(sys.stdin, "isatty", return_value=True),
            patch.object(agent, "gpu_info", return_value=("A100", 40536)),
            patch.object(agent, "telegram_settings", return_value=settings),
            patch.object(agent, "install_hermes"),
            patch.object(agent, "choose", return_value=1) as menu,
            patch.object(agent, "start_gateway") as launch,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            agent.main()
            self.assertEqual(self.created[0]["from"], "llama3.1:8b")
            self.assertEqual(agent.env_values(self.root / ".env")["COLAB_BASE_MODEL"], "llama3.1:8b")
            self.assertEqual(menu.call_count, 1)
            with patch.object(sys, "argv", [*args, "--model", "qwen3.5:35b"]):
                agent.main()
            self.assertEqual(menu.call_count, 1)
            self.assertEqual(self.created[-1]["from"], "qwen3.5:35b")
            launch.assert_not_called()

    def test_invalid_custom_model_returns_to_menu_and_cancel_aborts_preparation(self):
        self.root.joinpath("config.yaml").write_text("model: previous\n")
        selections = iter(("custom", "cancel"))

        def select(title, description, items, lang):
            return len(items) - 1 if next(selections) == "custom" else -1

        with (
            patch.object(sys, "platform", "linux"),
            patch.object(sys, "argv", ["hermes.sh", "--choose-model", "--no-launch"]),
            patch.object(sys.stdin, "isatty", return_value=True),
            patch.object(agent, "gpu_info", return_value=("A100", 40536)),
            patch.object(agent, "choose", side_effect=select) as menu,
            patch("builtins.input", return_value="bad:cloud"),
            patch.object(agent, "install_hermes") as install,
            contextlib.redirect_stdout(io.StringIO()),
            self.assertRaises(SystemExit) as stopped,
        ):
            agent.main()
        self.assertEqual(stopped.exception.code, 130)
        self.assertEqual(menu.call_count, 2)
        install.assert_not_called()
        self.assertFalse(self.created)
        self.assertEqual((self.root / "config.yaml").read_text(), "model: previous\n")

    def test_model_switch_checks_kernel_owner_and_active_tasks(self):
        settings = {"token": "123:fake", "profile": "default", "admin": "42", "users": "", "groups": "-11"}
        agent.configure(self.root, "original", settings, "qwen3.5:35b")
        (self.root / "colab-telegram/123.ready").write_text("42")
        (self.root / "colab-gateway.pid").write_text("42")
        state = {"pid": 42, "gateway_state": "running", "active_agents": 0}
        state_path = self.root / "gateway_state.json"
        state_path.write_text(json.dumps(state))
        for pid, parent, argv in (
            (42, 41, ["hermes"]),
            (41, 40, ["python", "/agent/hermes_colab.py", "--gateway-stage", "background", "--drive"]),
            (40, 1, ["python", "-f", "/data/kernel-active.json"]),
        ):
            folder = self.root / "proc" / str(pid)
            folder.mkdir(parents=True)
            (folder / "stat").write_text(f"{pid} (test) S {parent} 0")
            (folder / "cmdline").write_bytes("\0".join(argv).encode())
        def paths(path):
            return self.root / "proc" if path == "/proc" else Path(path)

        with patch.object(agent, "Path", side_effect=paths), patch.object(agent.os, "kill") as stop:
            target = agent.switch_target("active", settings, "auto")
            self.assertEqual(target, (42, self.root / "proc" / "41"))
            with self.assertRaises(agent.SetupError):
                agent.switch_target("unrelated", settings, "auto")
            with self.assertRaises(agent.SetupError):
                agent.switch_target("active", settings, None)
            state_path.write_text(json.dumps({**state, "active_agents": 1}))
            with self.assertRaises(agent.SetupError):
                agent.stop_for_model_switch(target, "active", settings, "auto")
            state_path.write_text(json.dumps(state))
            with self.assertRaises(agent.SetupError):
                agent.stop_for_model_switch((12, target[1]), "active", settings, "auto")
            stop.assert_not_called()
            stop.side_effect = lambda *args: target[1].rename(self.root / "stopped")
            agent.stop_for_model_switch(target, "active", settings, "auto")
            stop.assert_called_once_with(42, agent.signal.SIGTERM)

    def test_switch_reloads_permissions_and_stops_only_after_probe(self):
        settings = {"token": "123:fake", "profile": "default", "admin": "42", "users": "", "groups": "-11"}
        agent.configure(self.root, "original", settings, "qwen3.5:35b")
        self.metadata["llama3.1:8b"] = self.metadata["qwen3.5:35b"]
        self.tags["llama3.1:8b"] = "second-model"
        args = [
            "hermes.sh", "--telegram", "--choose-model", "--foreground", "--gateway-stage", "prepare",
            "--switch-kernel", "active",
        ]
        events = []
        path = self.root / "colab-telegram/123.json"

        def probe(alias):
            events.append("probe")
            policy = json.loads(path.read_text())
            path.write_text(json.dumps({**policy, "groups": "-11,-22"}))

        with (
            patch.object(sys, "argv", args),
            patch.object(sys, "platform", "linux"),
            patch.object(sys.stdin, "isatty", return_value=True),
            patch.object(agent, "gpu_info", return_value=("A100", 40536)),
            patch.object(agent, "install_hermes"),
            patch.object(agent, "switch_target", return_value=(42, "parent")),
            patch.object(agent, "stop_for_model_switch", side_effect=lambda *args: events.append("stop")),
            patch.object(agent, "choose", side_effect=[1, -1, 1]),
            patch.object(agent, "probe_model", side_effect=[agent.SetupError("failed")]),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            with self.assertRaises(SystemExit) as result:
                agent.main()
            self.assertEqual(result.exception.code, 130)
            self.assertEqual(events, [])
            with patch.object(agent, "probe_model", side_effect=probe):
                agent.main()
        self.assertEqual(events, ["probe", "stop"])
        self.assertEqual(json.loads(path.read_text())["groups"], "-11,-22")
        self.assertEqual(agent.env_values(self.root / ".env")["COLAB_BASE_MODEL"], "llama3.1:8b")

    def test_drive_restores_named_agent_before_installing_on_new_vm(self):
        mount = agent.WORKSPACE / "drive"
        (mount / "MyDrive").mkdir(parents=True)
        old = self.root / "old"
        (old / "memories").mkdir(parents=True)
        (old / "memories/MEMORY.md").write_text("remember me")
        (old / "config.yaml").write_text("terminal:\n  timeout: 55\nmodel:\n  api_key: secret\n")
        (old / ".env").write_text("TELEGRAM_BOT_TOKEN=secret\n")
        with patch.object(Path, "is_mount", return_value=True):
            agent.hermes_drive.DriveBackup(mount, "coder", old, yaml).save()
            self.run_agent("--profile", "coder", "--drive")
            self.run_agent("--profile", "coder", "--drive")
        home = self.root / "profiles" / "coder"
        self.assertEqual((home / "memories/MEMORY.md").read_text(), "remember me")
        self.assertFalse((self.root / "config.yaml").exists())
        self.assertNotIn("secret", (home / ".env").read_text())
        config = yaml.safe_load((home / "config.yaml").read_text())
        self.assertEqual(config["terminal"]["timeout"], 55)
        self.assertEqual(config["model"]["default"], self.created[0]["model"])
        self.assertEqual(config["model"]["api_key"], "ollama")

    def test_official_empty_gateway_and_invalid_yaml(self):
        config = self.root / "config.yaml"
        config.write_text("gateway:\n  # defaults\nterminal:\n  backend: ssh\n  cwd: /repo\n")
        agent.configure(self.root, "alias", {})
        result = yaml.safe_load(config.read_text())
        self.assertFalse(result["gateway"]["allow_all_users"])
        self.assertEqual(result["terminal"], {"backend": "ssh", "cwd": "/repo"})
        for invalid in ("model: [", "gateway: wrong", "terminal: []"):
            config.write_text(invalid)
            with self.assertRaises(agent.SetupError):
                agent.configure(self.root, "alias", {})
            self.assertEqual(config.read_text(), invalid)

    def test_start_ollama_only_when_connection_refused(self):
        failure = agent.SetupError("offline")
        failure.__cause__ = agent.urllib.error.URLError(ConnectionRefusedError())
        with (
            patch.object(agent, "installed_models", side_effect=[failure, self.tags]),
            patch.object(subprocess, "run") as run,
        ):
            self.assertEqual(agent.ensure_ollama(), self.tags)
            self.assertIn("--ollama-only", run.call_args.args[0])
        with (
            patch.object(agent, "installed_models", side_effect=agent.SetupError("timeout")),
            patch.object(subprocess, "run") as run,
        ):
            with self.assertRaises(agent.SetupError):
                agent.ensure_ollama()
            run.assert_not_called()

    def test_fresh_hermes_and_model_download(self):
        del self.tags["qwen3.5:35b"]

        def run(cmd, **kwargs):
            if cmd[0] == "ollama":
                self.tags[cmd[2]] = "abcdef123456"
            elif cmd[0] == "bash":
                self.assertIn("--non-interactive", cmd)

        with (
            patch.object(subprocess, "run", side_effect=run) as runner,
            patch.object(agent.shutil, "which", side_effect=[None, "/bin/hermes"]),
            patch.object(sys, "platform", "linux"),
            patch.object(agent, "gpu_info", return_value=("A100", 40536)),
            patch.object(sys, "argv", ["hermes.sh", "--no-launch"]),
            contextlib.redirect_stdout(io.StringIO()) as output,
        ):
            agent.main()
            self.assertEqual(
                [item.args[0][0] for item in runner.call_args_list], ["ollama", "curl", "bash", "hermes"]
            )
            self.assertEqual(self.created[0]["from"], "qwen3.5:35b")
        self.assertRegex(
            output.getvalue(),
            r"(?s)下载完成.*创建 64000.*加载模型并测试工具调用.*验证通过.*用时.*\[3/4\]",
        )


if __name__ == "__main__":
    unittest.main()
