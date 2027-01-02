"""常驻 VPS 的 Colab 全功能管理菜单。只有预先绑定的个人私聊可操作，独立于 GPU 和 Hermes。"""

from collections import deque
from concurrent.futures import ThreadPoolExecutor
import argparse
from dataclasses import dataclass
import fcntl
import getpass
import http.client
import io
import json
import os
from pathlib import Path
import re
import secrets
import signal
import socket
import stat
import subprocess
import sys
import tempfile
from textwrap import dedent
import threading
import time
from types import SimpleNamespace
import urllib.error
from urllib.parse import urlparse
import urllib.request

import alloc
import kernel_gateway
from kernel_gateway import kernel_states
from telegram_roles import LANGUAGES, localized, uptime_message, validate
import vm_models

CONFIG = Path.home() / ".config/google-colab/manager.json"
GPU_OPTIONS = (("T4", False), ("T4", True), ("L4", False), ("G4", False),
               ("A100", False), ("A100", True), ("H100", False))
CONFIRM_SECONDS = 90
INPUT_SECONDS = 300
DRIVE_AUTH_SECONDS = 180
TOKEN_RE = re.compile(r"[1-9][0-9]{0,15}:[A-Za-z0-9_-]+")
# 后台启动后，setup.sh 下载的临时目录可能已删除。提前读入本次安装包的全部脚本。
VM_SCRIPT = Path(vm_models.__file__).read_text(encoding="utf-8")
OLLAMA_INIT = Path(__file__).with_name("remote-init.sh").read_text(encoding="utf-8")
AGENT_BUNDLE = {
    name: Path(__file__).with_name(name).read_text(encoding="utf-8")
    for name in ("hermes.sh", "hermes_colab.py", "hermes_drive.py", "telegram_roles.py", "menu.py", "remote-init.sh")
}


class TelegramError(Exception):
    """只保留错误码。请求地址包含令牌。"""


class Telegram:
    def __init__(self, token):
        self._token = token

    def __call__(self, method, **data):
        request = urllib.request.Request(
            f"https://api.telegram.org/bot{self._token}/{method}",
            data=json.dumps(data).encode(),
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=data.get("timeout", 0) + 15) as response:
                reply = json.load(response)
            if not reply.get("ok"):
                raise TelegramError(reply.get("error_code"))
            return reply["result"]
        except urllib.error.HTTPError as exc:
            raise TelegramError(exc.code) from None
        except (OSError, ValueError, KeyError, http.client.HTTPException) as exc:
            raise TelegramError(type(exc).__name__) from None


def _preserve_optional_settings(saved, target, admin_str):
    """仅保留已配置的扩展项，保持初始绑定结构精简且兼容旧配置。"""
    proxy = saved.get("proxy", "")
    if isinstance(proxy, str) and proxy.strip():
        try:
            target["proxy"] = alloc.validate_proxy_url(proxy)
        except ValueError:
            pass
    if saved.get("ipv4_only") is True:
        target["ipv4_only"] = True
    chat_token = saved.get("chat_token", "")
    if isinstance(chat_token, str) and TOKEN_RE.fullmatch(chat_token) and chat_token != target["token"]:
        target["chat_token"] = chat_token
        uname = saved.get("chat_bot_username", "")
        if isinstance(uname, str) and re.fullmatch(r"[A-Za-z0-9_]{3,64}", uname):
            target["chat_bot_username"] = uname
    users = saved.get("chat_users", "")
    groups = saved.get("chat_groups", "")
    if (isinstance(users, str) and users) or (isinstance(groups, str) and groups):
        try:
            roles = validate(admin_str, users if isinstance(users, str) else "",
                             groups if isinstance(groups, str) else "")
            if roles["users"]:
                target["chat_users"] = roles["users"]
            if roles["groups"]:
                target["chat_groups"] = roles["groups"]
        except (TypeError, ValueError):
            pass
    profile = saved.get("chat_profile", "")
    if isinstance(profile, str) and profile and profile != "default" and vm_models.PROFILE_RE.fullmatch(profile):
        target["chat_profile"] = profile


def config_for(args):
    saved = {}
    if CONFIG.exists():
        if CONFIG.is_symlink() or CONFIG.stat().st_mode & 0o077:
            raise SystemExit("请保护配置文件权限 / Check permissions: chmod 600 " + str(CONFIG))
        saved = json.loads(CONFIG.read_text(encoding="utf-8"))
    if not saved and not args.setup:
        raise SystemExit("请先绑定 / Bind first: colab-setup --manager-setup")
    token = saved.get("token", "")
    admin = str(saved.get("admin", ""))
    if args.setup:
        def tr(zh, en):
            return localized(args.lang, zh, en)

        print(tr("用 @BotFather 新建独立的管理机器人，不能与 Hermes 共用令牌。",
                 "Create a dedicated manager bot with @BotFather. Keep its token separate from Hermes."))
        hint = tr("（回车沿用）", " (Enter to keep)") if token else ""
        token = getpass.getpass(f"Bot token{hint} > ").strip() or token
        admin = input(tr("管理员个人数字 ID", "Admin user ID") + f" [{admin}] > ").strip() or admin
    lang = args.telegram_lang or saved.get("lang", args.lang)
    if lang not in LANGUAGES or not TOKEN_RE.fullmatch(token):
        raise SystemExit("请检查令牌和语言 / Check the bot token and language.")
    try:
        validate(admin, "", "")
    except (TypeError, ValueError):
        raise SystemExit("请输入一位管理员的个人数字 ID / Enter one numeric Telegram user ID.") from None
    result = {"admin": int(admin), "token": token, "lang": lang}
    _preserve_optional_settings(saved, result, str(int(admin)))
    return result


def save_config(config):
    CONFIG.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile(mode="w", dir=CONFIG.parent, delete=False, encoding="utf-8") as tmp:
        os.fchmod(tmp.fileno(), 0o600)
        json.dump(config, tmp)
    os.replace(tmp.name, CONFIG)


def apply_runtime_network(config):
    env_proxy = os.environ.get("COLAB_PROXY", "").strip()
    proxy = config.get("proxy", "") or env_proxy
    ipv4_only = bool(config.get("ipv4_only")) or os.environ.get("COLAB_FORCE_IPV4", "").strip() in ("1", "true", "yes")
    try:
        if proxy or ipv4_only or "proxy" in config or "ipv4_only" in config:
            alloc.apply_network_settings(proxy, ipv4_only)
    except ValueError:
        pass


def check_google_login(backend, lang):
    """只在首次连接期间引导 CLI 读授权码。链接生成、换取凭据和保存均由 CLI 完成。"""
    from colab_cli import auth
    from oauthlib.oauth2 import InvalidGrantError

    def tr(zh, en):
        return localized(lang, zh, en)

    original = vars(auth).get("input")

    def read_code(prompt):
        if "authorization code" not in prompt.lower():
            return (original or input)(prompt)
        if not sys.stdin.isatty():
            raise SystemExit(tr("请在 VPS 交互终端完成 Google 授权。", "Sign in from an interactive terminal."))
        print(tr("在浏览器打开上面的链接，用有 Colab 权益的账号授权，复制网页显示的授权码。",
                 "Open the link in a browser, sign in with the account that has your Colab benefits and copy the code."))
        while True:
            code = getpass.getpass(tr("粘贴 Google 授权码（输入隐藏，q 取消） > ",
                                      "Paste the Google authorization code (hidden, q to cancel) > ")).strip()
            if code.lower() == "q":
                raise SystemExit(tr("已取消授权。", "Sign-in cancelled."))
            if re.search(r"https?://|accounts\.google\.com", code, re.IGNORECASE):
                print(tr("你粘贴了网址。请在浏览器里打开它，再把网页给出的授权码粘到这里。",
                         "That is a URL. Open it in a browser, then paste the code displayed after approval."))
            elif not code or any(c.isspace() for c in code):
                print(tr("请只粘贴一行授权码。", "Paste only the code on one line."))
            else:
                return code

    # CLI 0.8.1 在 auth 模块内调用 input()。限定在该模块和启动线程，避免改全局 input。
    auth.input = read_code
    try:
        while True:
            try:
                backend.sessions()
                if os.environ.get("PYTHON_KEYRING_BACKEND") == "colab_keyring.ColabKeyring":
                    import keyring

                    if not keyring.get_password("google-colab-cli", "oauth_token"):
                        raise SystemExit(tr("无法保存 Colab 登录，请检查 VPS 用户目录权限。",
                                            "Could not persist sign-in. Check home directory permissions."))
                    print(tr("已登录 Colab · 当前 VPS 用户可复用加密凭据。",
                             "Signed in to Colab · encrypted credentials available for this VPS user."))
                return
            except InvalidGrantError:
                if not sys.stdin.isatty():
                    raise SystemExit(tr("Google 授权失败，请在终端重新授权。", "Sign in again in a terminal.")) from None
                retry = input(tr("授权码无效、已使用或已过期。按回车获取新链接，q 取消 > ",
                                 "Invalid, used or expired code. Enter for a new link, q to cancel > "))
                if retry.strip().lower() == "q":
                    raise SystemExit(tr("已取消授权。", "Sign-in cancelled.")) from None
    finally:
        if original is None:
            del auth.input
        else:
            auth.input = original


@dataclass(frozen=True)
class Machine:
    name: str
    endpoint: str
    gpu: str
    high: bool

    @property
    def registered(self):
        return bool(re.fullmatch(r"[A-Za-z0-9_.-]{1,40}", self.name)) and self.name != "?"

    @property
    def label(self):
        name = self.name if self.registered else "?"
        return f"{name} · {self.gpu}" + (" High-RAM" if self.high else "")

    @property
    def supports_models(self):
        return any(self.gpu == gpu for gpu, _ in GPU_OPTIONS)


def model_cell(tag, prefix, timeout):
    # 传给实例的只有固定脚本和白名单标签。运行时限也在实例端执行。
    return dedent(f"""\
        import subprocess, sys
        try:
            result = subprocess.run(
                [sys.executable, "-I", "-c", {VM_SCRIPT!r}, {tag!r}, {str(time.time() + 60)!r}],
                input={OLLAMA_INIT if tag else ''!r}, text=True, timeout={timeout},
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True,
            )
            print({prefix!r} + result.stdout.strip(), flush=True)
        except subprocess.TimeoutExpired:
            print({prefix!r} + '{{"status":"timeout"}}', flush=True)
        """)


def action_cell(action, prefix, payload, timeout):
    encoded = json.dumps(payload)
    return dedent(f"""\
        import subprocess, sys
        try:
            result = subprocess.run(
                [sys.executable, "-I", "-c", {VM_SCRIPT!r}, "--action", {action!r}, {str(time.time() + 60)!r}],
                input={encoded!r}, text=True, timeout={timeout},
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True,
            )
            print({prefix!r} + result.stdout.strip(), flush=True)
        except subprocess.TimeoutExpired:
            print({prefix!r} + '{{"status":"timeout"}}', flush=True)
        """)


def _execute_in_temp_kernel(proxy, code, limit):
    from colab_cli.runtime import ColabRuntime

    # 不接管聊天网关、SSH 或笔记本的内核，也不创建新的 Colab 实例。
    previous = kernel_states(proxy)
    runtime = ColabRuntime(proxy.url, proxy.token)
    owned = False
    try:
        _ = runtime.kernel_client
        if not runtime.kernel_id or runtime.kernel_id in previous:
            return None, {"status": "busy"}
        owned = True
        outputs = runtime.execute_code(code, timeout=limit + 30)
        return outputs, None
    finally:
        runtime.stop(shutdown_kernel=owned)


def model_task(proxy, tag):
    prefix = secrets.token_hex(16) + ":"
    limit = vm_models.INSTALL_SECONDS if tag else 30
    outputs, err = _execute_in_temp_kernel(proxy, model_cell(tag, prefix, limit), limit)
    if err is not None:
        return err
    for output in outputs or ():
        if output.get("output_type") != "stream":
            continue
        for line in output.get("text", "").splitlines():
            if line.startswith(prefix):
                return json.loads(line[len(prefix):])
    return {"status": "unknown"}


def vm_action_task(proxy, action, payload, limit=60):
    prefix = secrets.token_hex(16) + ":"
    outputs, err = _execute_in_temp_kernel(proxy, action_cell(action, prefix, payload, limit), limit)
    if err is not None:
        return err
    for output in outputs or ():
        if output.get("output_type") != "stream":
            continue
        for line in output.get("text", "").splitlines():
            if line.startswith(prefix):
                return json.loads(line[len(prefix):])
    return {"status": "unknown"}


def _parse_propagation_json(text):
    raw = (text or "").strip()
    for candidate in (raw, raw.split("\n", 1)[-1], raw.rsplit("\n", 1)[-1]):
        candidate = candidate.strip()
        if not candidate:
            continue
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                return parsed
        except ValueError:
            continue
    return {}


class Colab:
    """只使用登录时创建的 CLI 客户端，避免机器列表、用户令牌和启动响应进入 Telegram。"""

    def __init__(self, state):
        state.use_public_api = False
        self.state = state
        self.started_machine = None
        self.last_diagnosis = {}

    def sessions(self, client=None):
        return self._machines((client or self.state.client).list_assignments())

    def _machines(self, active):
        # CLI 的 sync_sessions 会缓存会话名。长期运行时每次都重新匹配服务器和本机记录。
        names = {s.endpoint: s.name for s in self.state.store.list().values()}
        return [
            Machine(names.get(a.endpoint, "?"), a.endpoint,
                    "CPU" if a.accelerator.value == "NONE" else a.accelerator.value,
                    a.machine_shape.name == "HIGH_RAM")
            for a in active
        ]

    def _resolve_proxy(self, target):
        if not target.endpoint:
            return None
        active = self.state.client.list_assignments()
        for machine, assignment in zip(self._machines(active), active):
            if machine != target:
                continue
            proxy = assignment.runtime_proxy_info
            if not proxy or not proxy.url.startswith("https://") or not proxy.token or proxy.token_expires_in_seconds <= 0:
                return "unready"
            return proxy
        return None

    def models(self, target, tag=""):
        if not target.supports_models or (tag and tag not in vm_models.MODELS):
            return {"status": "invalid"}
        proxy = self._resolve_proxy(target)
        if proxy is None:
            return {"status": "changed"}
        if proxy == "unready":
            return {"status": "unknown"}
        return model_task(proxy, tag)

    def vm_action(self, target, action, payload=None, limit=60):
        if not target.supports_models and action in ("install_custom", "delete_model", "hermes_run"):
            return {"status": "invalid"}
        proxy = self._resolve_proxy(target)
        if proxy is None:
            return {"status": "changed"}
        if proxy == "unready":
            return {"status": "unknown"}
        return vm_action_task(proxy, action, payload or {}, limit=limit)

    def attach_machine(self, target):
        if not target.endpoint:
            return None
        if target.registered:
            return target
        machines = self.sessions()
        if not any(m.endpoint == target.endpoint for m in machines):
            return None
        taken = {m.name for m in machines if m.registered}
        name = alloc.suggest_session_name(target.gpu, taken, target.endpoint)
        if alloc.attach(target.endpoint, name, "en", client=self.state.client) != 0:
            return None
        return next((m for m in self.sessions() if m.endpoint == target.endpoint and m.registered), None)

    def restart_kernel(self, target):
        from colab_cli.runtime import ColabRuntime

        proxy = self._resolve_proxy(target)
        if proxy is None:
            return "changed"
        if proxy == "unready":
            return "unknown"
        states = kernel_states(proxy)
        if not states:
            return "idle"
        for kid in list(states):
            rt = ColabRuntime(proxy.url, proxy.token, kernel_id=kid)
            try:
                rt.restart(timeout=30)
            finally:
                rt.stop(shutdown_kernel=False)
        return "restarted"

    def launch_hermes(self, target, model_tag, *, with_gateway=False, use_drive=False,
                      chat_cfg=None, lang="zh", tg_lang="zh"):
        from colab_cli.runtime import ColabRuntime

        if not target.supports_models or (model_tag and not vm_models.model_name(model_tag)):
            return {"status": "invalid"}
        current = target
        if not current.registered:
            attached = self.attach_machine(current)
            if attached is None:
                return {"status": "attach_failed"}
            current = attached
        ui_lang = "en" if lang == "en" else "zh"
        profile = (chat_cfg or {}).get("chat_profile") or "default"
        if not vm_models.PROFILE_RE.fullmatch(profile):
            profile = "default"
        args = ["--lang", ui_lang, "--profile", profile]
        if model_tag:
            args.extend(["--model", model_tag])
        if use_drive:
            args.append("--drive")
        extra_env = {}
        if with_gateway:
            token = (chat_cfg or {}).get("chat_token", "")
            admin = str((chat_cfg or {}).get("admin", ""))
            if not TOKEN_RE.fullmatch(token) or not admin.isdigit():
                return {"status": "missing_chat_token"}
            args.extend(["--telegram", "--foreground", "--gateway-stage", "prepare", "--telegram-lang", tg_lang])
            extra_env = {
                "TG_BOT_TOKEN": token,
                "TG_ADMIN_ID": admin,
                "TG_USER_IDS": str((chat_cfg or {}).get("chat_users", "")),
                "TG_GROUP_IDS": str((chat_cfg or {}).get("chat_groups", "")),
            }
        else:
            args.append("--no-launch")
        prep = self.vm_action(
            current,
            "hermes_run",
            {
                "bundle": AGENT_BUNDLE,
                "args": args,
                "env": extra_env,
                "stop_gateway_first": bool(with_gateway),
            },
            limit=vm_models.INSTALL_SECONDS,
        )
        if prep.get("status") != "ok":
            return prep
        if not with_gateway:
            return {"status": "hermes_ready", "detail": prep.get("detail", "")}
        gw_args = SimpleNamespace(
            session=current.name,
            lang=ui_lang,
            profile=None if profile == "default" else profile,
            drive=bool(use_drive),
            check=False,
            switch_model=False,
        )
        # 临时配置内核刚关闭时，Jupyter 可能在约 1 秒内仍列出旧状态，等待其释放后再提交后台网关。
        session_obj = self.state.get_session(current.name)
        for _ in range(5):
            try:
                if "busy" not in kernel_states(session_obj).values():
                    break
            except Exception:  # noqa: BLE001
                break
            time.sleep(1)
        sink = io.StringIO()
        try:
            old_stdout = sys.stdout
            sys.stdout = sink
            try:
                kernel_gateway.execute(gw_args, self.state, ColabRuntime)
            finally:
                sys.stdout = old_stdout
        except kernel_gateway.GatewayError:
            return {"status": "gateway_failed"}
        return {"status": "gateway_ready"}

    def mount_drive(self, target, on_auth_url):
        from colab_cli.runtime import ColabRuntime

        proxy = self._resolve_proxy(target)
        if proxy is None:
            return {"status": "changed"}
        if proxy == "unready":
            return {"status": "connecting"}
        info = model_task(proxy, "")
        if info.get("drive_mounted"):
            return {"status": "drive_already_mounted"}
        outcome = {"state": "pending"}
        runtime = ColabRuntime(proxy.url, proxy.token)

        def send_reply(wsclient, msg, msg_id):
            reply = wsclient.session.msg("input_reply", {"value": {"type": "colab_reply", "colab_msg_id": msg_id}})
            if "header" in msg:
                reply["parent_header"] = msg["header"]
            wsclient.stdin_channel.send(reply)

        def drivefs_hook(deserialize_msg, wsclient):
            content = deserialize_msg.get("content") or {}
            if (content.get("request") or {}).get("authType") != "dfs_ephemeral":
                return False
            msg_id = (deserialize_msg.get("metadata") or {}).get("colab_msg_id")
            prop_url = f"{self.state.client.colab_domain.rstrip('/')}/tun/m/credentials-propagation/{target.endpoint}"
            params = {
                "authuser": "0",
                "authtype": "dfs_ephemeral",
                "version": "2",
                "dryrun": "true",
                "propagate": "true",
                "record": "false",
            }
            sess = self.state.client.session
            try:
                r1 = sess.request("GET", prop_url, params=params, timeout=30)
                xsrf = _parse_propagation_json(getattr(r1, "text", "")).get("token") if r1.status_code == 200 else None
                if not xsrf:
                    outcome["state"] = "auth_failed"
                    send_reply(wsclient, deserialize_msg, msg_id)
                    return True
                headers = {"x-goog-colab-token": xsrf}
                r2 = sess.request("POST", prop_url, params=params, headers=headers,
                                  files={"file_id": (None, "empty.ipynb")}, timeout=30)
                d2 = _parse_propagation_json(getattr(r2, "text", ""))
                if not d2.get("success"):
                    uri = d2.get("unauthorized_redirect_uri") or ""
                    if not uri.startswith("https://"):
                        outcome["state"] = "auth_failed"
                        send_reply(wsclient, deserialize_msg, msg_id)
                        return True
                    if not on_auth_url(uri):
                        outcome["state"] = "cancelled"
                        send_reply(wsclient, deserialize_msg, msg_id)
                        return True
                params["dryrun"] = "false"
                r3 = sess.request("POST", prop_url, params=params, headers=headers,
                                  files={"file_id": (None, "empty.ipynb")}, timeout=30)
                outcome["state"] = "propagated" if r3.status_code == 200 else "auth_failed"
            except Exception:  # noqa: BLE001
                outcome["state"] = "auth_failed"
            send_reply(wsclient, deserialize_msg, msg_id)
            return True

        owned = False
        try:
            previous = kernel_states(proxy)
            runtime.colab_request_hook = drivefs_hook
            _ = runtime.kernel_client
            if not runtime.kernel_id or runtime.kernel_id in previous:
                return {"status": "busy"}
            owned = True
            runtime.execute_code("from google.colab import drive\ndrive.mount('/content/drive')",
                                 allow_stdin=True, timeout=DRIVE_AUTH_SECONDS + 45)
        finally:
            runtime.stop(shutdown_kernel=owned)
        if outcome["state"] == "cancelled":
            return {"status": "cancelled"}
        if outcome["state"] == "auth_failed":
            return {"status": "drive_auth_failed"}
        check = model_task(proxy, "")
        if check.get("drive_mounted"):
            return {"status": "drive_mounted"}
        return {"status": "drive_failed"}

    def drive_snapshot(self, target, mode, profile="default"):
        flag = "--drive-backup" if mode == "backup" else "--drive-restore"
        if not vm_models.PROFILE_RE.fullmatch(profile):
            profile = "default"
        res = self.vm_action(
            target,
            "hermes_run",
            {"bundle": AGENT_BUNDLE, "args": ["--lang", "zh", "--profile", profile, flag], "env": {}},
            limit=180,
        )
        if res.get("status") == "ok":
            return {"status": "drive_backed_up" if mode == "backup" else "drive_restored",
                    "detail": res.get("detail", "")}
        return res

    def diagnose_network(self, config):
        family = "unknown"
        try:
            infos = socket.getaddrinfo("colab.research.google.com", 443, type=socket.SOCK_STREAM)
            if infos:
                has_v6 = any(item[0] == socket.AF_INET6 for item in infos)
                has_v4 = any(item[0] == socket.AF_INET for item in infos)
                if config.get("ipv4_only"):
                    family = "IPv4 (forced)"
                elif has_v6 and infos[0][0] == socket.AF_INET6:
                    family = "IPv6 preferred (dual-stack)" if has_v4 else "IPv6 only"
                else:
                    family = "IPv4"
        except OSError:
            family = "DNS error"
        started = time.monotonic()
        tunnel_ok = False
        balance = None
        active_count = 0
        try:
            balance, _, active_count = self.usage()
            tunnel_ok = True
        except Exception:  # noqa: BLE001
            tunnel_ok = False
        latency_ms = int((time.monotonic() - started) * 1000)
        proxy = config.get("proxy", "") or os.environ.get("HTTPS_PROXY", "") or os.environ.get("https_proxy", "")
        proxy_scheme = urlparse(proxy).scheme if proxy else ""
        return {
            "family": family,
            "ipv4_only": bool(config.get("ipv4_only")),
            "proxy_enabled": bool(proxy),
            "proxy_scheme": proxy_scheme,
            "tunnel_ok": tunnel_ok,
            "latency_ms": latency_ms,
            "balance": balance,
            "active_count": active_count,
            "last_diagnosis": dict(self.last_diagnosis) if isinstance(self.last_diagnosis, dict) else {},
        }

    def usage(self):
        info = self.state.client.get_consumption_user_info()
        return info.paid_compute_units_balance, info.consumption_rate_hourly, info.assignments_count

    def start(self, option):
        self.started_machine = None
        self.last_diagnosis = {}
        if option not in GPU_OPTIONS:
            raise ValueError("Invalid GPU")
        try:
            return self._start(option, alloc.allocation_client(self.state.client))
        except TimeoutError:
            self.last_diagnosis = {"kind": "timeout", "code": None, "outcome": None}
            return "timeout"

    def _start(self, option, client):
        gpu, high = option
        name = gpu.lower()
        if any(m.name == name or m.gpu == gpu for m in self.sessions(client)):
            return "existing"
        # 只复用开机逻辑。不开 SSH，不下载模型，不接收或执行用户输入的命令。
        status = alloc.create_personal(gpu, name, high, "en", client=client, diagnosis=self.last_diagnosis)
        if status == 124:
            return "timeout"
        if status:
            return "capacity" if status == 3 else "unknown"
        machines = self.sessions(client)
        exact = next(
            (m for m in machines if m.name == name and m.gpu == gpu and (gpu not in ("A100", "T4") or m.high == high)),
            None,
        )
        assigned = exact or next((m for m in machines if m.name == name), None)
        if assigned is not None:
            self.started_machine = assigned
            return "started"
        return "unknown"

    def stop(self, target):
        # 确认消息中的地址只能来自服务端。即便同名会话已重新开机，也不可关闭新机器。
        if not target.endpoint or target not in self.sessions():
            return "changed"
        self.state.client.unassign(target.endpoint)
        if any(m.endpoint == target.endpoint for m in self.sessions()):
            return "unknown"
        # 清理同一地址的本机登记。新会话与旧会话同名时要保留新记录。
        store = self.state.store
        with store._lock_exclusive() as handle:
            sessions = store._load_raw(handle)
            if target.name in sessions and sessions[target.name].endpoint == target.endpoint:
                del sessions[target.name]
                store._save_raw(handle, sessions)
        return "stopped"

    def stop_all(self):
        machines = list(self.sessions())
        stopped = 0
        for machine in machines:
            if self.stop(machine) == "stopped":
                stopped += 1
        return stopped, len(machines)


@dataclass
class Installation:
    target: Machine
    tag: str
    started: float
    status: str = ""
    kind: str = "model"
    detail: str = ""


@dataclass
class DriveAuthPrompt:
    approve_key: str
    cancel_key: str
    message_id: int
    event: threading.Event
    approved: bool = False


class Manager:
    def __init__(self, api, bot_id, config, colab):
        self.api = api
        self.bot_id = bot_id
        self.config = dict(config)
        self.admin = config["admin"]
        self.lang = config["lang"]
        self.colab = colab
        self.buttons = {}
        self.message_id = None
        self.expires = 0
        self.pending = None
        self.job = None
        self.awaiting = None
        self.drive_auth = None

    def tr(self, zh, en):
        return localized(self.lang, zh, en)

    def label(self, zh, en):
        return localized(self.lang, zh, en, sep=" / ")

    def persist_config(self):
        try:
            if CONFIG.parent.exists():
                save_config(self.config)
        except OSError:
            pass

    def home(self):
        rows = [
            [(self.label("🟢 选 GPU 开机", "Start GPU"), "gpus"),
             (self.label("运行中实例", "Sessions"), "list")],
            [(self.label("算力余额", "Usage"), "usage"),
             (self.label("🤖 Hermes 管理", "Hermes"), "hermes-list")],
            [(self.label("📦 安装模型", "Install model"), "install-list"),
             (self.label("☁️ Google Drive", "Drive"), "drive-list")],
            [(self.label("⚙️ 网络与设置", "Settings"), "settings"),
             (self.label("🔴 选择关机", "Stop VM"), "stops")],
        ]
        if self.job:
            rows.insert(-1, [(self.label("安装状态", "Install status"), "install-status")])
        return rows

    def model_result(self, status, detail=""):
        messages = {
            "installed": ("✅ 安装完成，已核对本地模型。", "✅ Installed and verified on the VM."),
            "present": ("已安装，跳过下载。", "Already installed. Download skipped."),
            "deleted": ("🗑 已删除所选模型并释放磁盘。", "🗑 Model deleted from the VM."),
            "missing": ("该模型不存在或已删除。", "Model not found on the VM."),
            "hermes_ready": ("✅ Hermes Agent 已安装并完成 64K 模型与工具调用验证。",
                             "✅ Hermes Agent installed and verified with 64K context & tool calls."),
            "gateway_ready": ("✅ Hermes 聊天机器人已在 Colab 内核后台启动，可直接私聊聊天机器人对话。",
                              "✅ Hermes chat gateway is running in the Colab kernel. You can DM your chat bot now."),
            "gateway_failed": ("聊天网关未能确认启动，请查看网关日志核对 Token 与权限。",
                               "Chat gateway did not confirm startup. Check gateway logs and token."),
            "missing_chat_token": ("请先在「Hermes 管理 → 聊天机器人配置」设置独立的聊天 Bot Token。",
                                   "Configure a separate Chat Bot Token in Hermes → Chat Bot Settings first."),
            "attach_failed": ("无法在本机登记该实例，请刷新运行中实例后重试。",
                              "Could not register this VM locally. Refresh Sessions and retry."),
            "drive_mounted": ("✅ Google Drive 挂载成功（/content/drive）。",
                              "✅ Google Drive mounted at /content/drive."),
            "drive_already_mounted": ("✅ Google Drive 已处于挂载状态。",
                                      "✅ Google Drive is already mounted."),
            "drive_auth_failed": ("Google Drive 授权传播失败，请确认授权所用的 Google 账号与 Colab 登录账号一致。",
                                  "Drive authorization failed. Ensure you approved with the same Google account."),
            "drive_failed": ("挂载结束但未检测到 MyDrive，请重试。",
                             "Mount finished without MyDrive. Please retry."),
            "drive_backed_up": ("✅ Hermes 配置与记忆已备份到 Google Drive。",
                                "✅ Hermes profile backed up to Google Drive."),
            "drive_restored": ("✅ 已从 Google Drive 恢复缺失的 Hermes 文件。",
                               "✅ Missing Hermes files restored from Google Drive."),
            "cancelled": ("已取消本次操作。", "Operation cancelled."),
            "stopped": ("✅ 已停止聊天网关（GPU 仍在运行）。", "✅ Chat gateway stopped (GPU stays running)."),
            "not_running": ("当前没有运行中的聊天网关。", "Chat gateway is not running."),
            "changed": ("实例已变化，请重新选择。", "Session changed. Select the VM again."),
            "busy": ("实例正在安装或内核忙，请稍后查看。", "Installer or kernel busy. Check again later."),
            "memory": ("当前显存不足，请选择更小的模型。", "Insufficient VRAM. Choose a smaller model."),
            "timeout": ("等待超时，未重试。请在「运行中实例」核对。", "Timed out. No retry. Check Sessions."),
            "expired": ("请求已过期，请重新选择。", "Request expired. Select the VM again."),
            "service": ("Ollama 未启动，请检查实例。", "Ollama did not start. Check the VM."),
            "connecting": ("暂时连不上这台实例。刚开机时请稍等再刷新。", "VM unavailable. Give a new GPU a moment, then refresh."),
            "invalid": ("请重新选择 GPU 和模型。", "Select the GPU and model again."),
            "failed": ("操作失败，请检查实例的网络、磁盘和日志。", "Operation failed. Check VM networking, disk and logs."),
        }
        base = self.tr(*messages.get(status, ("无法确认结果，请刷新「运行中实例」。",
                                              "Result unconfirmed. Refresh Sessions.")))
        if detail and status in ("failed", "drive_backed_up", "drive_restored", "hermes_ready"):
            safe = vm_models.redact_text(detail).strip()[:240]
            if safe:
                base += f"\n{safe}"
        return base

    def _format_instance_summary(self, machine, info):
        memory, disk = info["memory"], info["disk"]
        installed = [tag for tag in info["models"] if vm_models.model_name(tag)]
        summary = ", ".join(installed[:16]) or self.label("无", "None")
        if len(installed) > 16:
            summary += " …"
        used = info.get("memory_used")
        if isinstance(used, int) and 0 <= used <= memory:
            vram_zh = f"显存 {used / 1024:.1f} / {memory / 1024:.1f} GiB"
            vram_en = f"VRAM {used / 1024:.1f} / {memory / 1024:.1f} GiB"
        else:
            vram_zh = f"显存 {memory / 1024:.1f} GiB"
            vram_en = f"VRAM {memory / 1024:.1f} GiB"
        lines = [
            machine.label,
            self.tr(f"{vram_zh} · 可用磁盘 {disk} GiB", f"{vram_en} · Free disk {disk} GiB"),
            self.label("已安装", "Installed") + " · " + summary,
        ]
        uptime = info.get("uptime")
        if isinstance(uptime, int) and uptime >= 0:
            hours, mins = divmod(uptime // 60, 60)
            lines.append(self.tr(f"已运行 {hours} 小时 {mins} 分钟", f"Uptime {hours}h {mins}m"))
        if not info["ollama"]:
            lines.append(self.tr("首次安装会自动准备 Ollama。", "First install will set up Ollama."))
        if info.get("hermes_installed") or info.get("gateway_running") or info.get("drive_mounted"):
            h_state = (
                self.tr("聊天网关运行中", "Gateway ON")
                if info.get("gateway_running")
                else (self.tr("已安装", "Installed") if info.get("hermes_installed") else self.tr("未安装", "Not installed"))
            )
            h_model = info.get("hermes_model")
            if h_model:
                h_state += f" ({h_model})"
            d_state = self.tr("已挂载", "Mounted") if info.get("drive_mounted") else self.tr("未挂载", "Unmounted")
            lines.append(f"Hermes · {h_state}  |  Drive · {d_state}")
        return "\n".join(lines), installed

    def model_menu(self, machine, info, choose):
        status = info.get("status")
        if status != "info":
            rows = None
            if status in ("busy", "connecting", "timeout", "failed", "unknown"):
                rows = [[(self.label("刷新", "Refresh"), "models" if choose else "instance", machine)],
                        [(self.label("返回实例列表", "Sessions"), "list"), (self.label("主菜单", "Menu"), "home")]]
            self.show(machine.label + "\n" + self.model_result(status), rows)
            return
        memory, disk = info["memory"], info["disk"]
        if type(memory) is not int or type(disk) is not int or not (0 < memory < 10**7 and 0 <= disk < 10**7):
            self.show(self.model_result("unknown"))
            return
        text, installed = self._format_instance_summary(machine, info)
        if choose:
            tags = [tag for tag in vm_models.choices(memory) if tag not in installed]
            rows = [[(tag, "install?", (machine, tag))] for tag in tags]
            rows.append([(self.label("✏️ 输入其他模型标签", "Custom Ollama tag"), "custom-model-input", machine)])
            if tags:
                text += "\n\n" + self.tr("按显存筛选，请选择要安装的模型。", "Choose a model that fits this GPU.")
            else:
                text += "\n\n" + self.tr("没有可新增的适配模型，也可输入自定义标签。",
                                         "No additional preset models. You can enter a custom tag.")
        else:
            rows = []
            if not machine.registered:
                rows.append([(self.label("🔗 登记本机会话名", "Register session name"), "attach", machine)])
            model_row = [(self.label("📦 安装模型", "Install model"), "choose", (machine, info))]
            if installed:
                model_row.append((self.label("🗑 删除模型", "Delete model"), "delete-list", (machine, installed)))
            rows.append(model_row)
            rows.append([
                (self.label("🤖 Hermes 管理", "Hermes"), "hermes-vm", (machine, info)),
                (self.label("☁️ Drive 挂载/备份", "Drive"), "drive-vm", (machine, info)),
            ])
            rows.append([
                (self.label("📄 查看日志", "Logs"), "logs-menu", machine),
                (self.label("🔄 重启内核", "Restart kernel"), "restart-kernel?", machine),
            ])
            rows.append([
                (self.label("刷新", "Refresh"), "instance", machine),
                (self.label("关机", "Stop VM"), "stop?", machine),
            ])
        rows.append([(self.label("返回实例列表", "Sessions"), "list"), (self.label("主菜单", "Menu"), "home")])
        self.show(text, rows)

    def job_text(self, job):
        header = f"{job.target.label} · {job.tag}\n"
        if job.status:
            return header + self.model_result(job.status, job.detail)
        seconds = int(time.monotonic() - job.started)
        return header + self.tr(f"正在安装，已等待 {seconds} 秒。完成后会私聊通知，可继续使用菜单。",
                                f"Installing · {seconds}s elapsed. Keep using the menu. You’ll get a DM when done.")

    def _run_background_job(self, job, task_fn):
        try:
            res = task_fn() or {}
            status = res.get("status") if isinstance(res, dict) else ""
            job.status = status if isinstance(status, str) and status else "unknown"
            job.detail = str(res.get("detail") or "") if isinstance(res, dict) else ""
        except TimeoutError:
            job.status = "timeout"
        except Exception:  # noqa: BLE001
            job.status = "unknown"
        try:
            self.api("sendMessage", chat_id=self.admin, text=self.job_text(job) + "\n/menu")
        except TelegramError:
            print("安装通知发送失败 / Check install status in /menu.", flush=True)

    def install_worker(self, job):
        # 后台下载独立于菜单线程，不编辑用户正在操作的菜单或替换其确认按钮。
        self._run_background_job(job, lambda: self.colab.models(job.target, job.tag))

    def start_install(self, target, tag):
        if self.job and not self.job.status:
            self.show(self.job_text(self.job))
            return
        if tag not in vm_models.MODELS or not target.supports_models:
            self.show(self.model_result("invalid"))
            return
        job = Installation(target, tag, time.monotonic())
        self.job = job
        try:
            self.show(self.job_text(job))
            threading.Thread(target=self.install_worker, args=(job,), daemon=True).start()
        except Exception:
            job.status = "unknown"
            raise

    def start_custom_job(self, target, label_tag, kind, task_fn):
        if self.job and not self.job.status:
            self.show(self.job_text(self.job))
            return
        job = Installation(target, label_tag, time.monotonic(), kind=kind)
        self.job = job
        try:
            self.show(self.job_text(job))
            threading.Thread(target=self._run_background_job, args=(job, task_fn), daemon=True).start()
        except Exception:
            job.status = "unknown"
            raise

    def prompt_drive_auth(self, uri):
        approve_key = "drive-ok:" + secrets.token_urlsafe(10)
        cancel_key = "drive-no:" + secrets.token_urlsafe(10)
        event = threading.Event()
        text = self.tr(
            "☁️ 需要 Google Drive 挂载授权\n"
            "1. 在浏览器打开下方链接，使用与 Colab 相同的 Google 账号同意授权；\n"
            "2. 网页提示完成后，回到这里点击「我已完成授权，继续挂载」（3 分钟内有效）。\n\n",
            "☁️ Google Drive authorization required\n"
            "1. Open the link below and approve with the same Google account;\n"
            "2. Return here and tap 'Authorized, continue mount' within 3 minutes.\n\n",
        ) + uri
        keyboard = [[
            {"text": self.label("✅ 我已完成授权，继续挂载", "Authorized, continue"), "callback_data": approve_key},
            {"text": self.label("取消", "Cancel"), "callback_data": cancel_key},
        ]]
        try:
            msg = self.api("sendMessage", chat_id=self.admin, text=text, reply_markup={"inline_keyboard": keyboard})
        except TelegramError:
            return False
        prompt = DriveAuthPrompt(approve_key, cancel_key, msg["message_id"], event)
        self.drive_auth = prompt
        event.wait(timeout=DRIVE_AUTH_SECONDS)
        if self.drive_auth is prompt:
            self.drive_auth = None
        return prompt.approved

    def show(self, text, rows=None, *, confirm=False):
        actions = {}
        keyboard = []
        for row in self.home() if rows is None else rows:
            buttons = []
            for title, *action in row:
                key = secrets.token_urlsafe(12)
                actions[key] = action
                buttons.append({"text": title, "callback_data": key})
            keyboard.append(buttons)
        data = {"chat_id": self.admin, "text": text, "reply_markup": {"inline_keyboard": keyboard}}
        if self.message_id is None:
            message = self.api("sendMessage", **data)
            self.message_id = message["message_id"]
        else:
            self.api("editMessageText", message_id=self.message_id, **data)
        self.buttons = actions
        self.expires = time.monotonic() + (CONFIRM_SECONDS if confirm else 3600)

    def _handle_drive_auth_callback(self, query):
        prompt = self.drive_auth
        data = query.get("data")
        if not prompt or data not in (prompt.approve_key, prompt.cancel_key):
            return False
        self.drive_auth = None
        prompt.approved = data == prompt.approve_key
        prompt.event.set()
        note = (
            self.tr("正在向虚拟机同步授权并完成挂载…", "Propagating credentials and completing mount…")
            if prompt.approved
            else self.tr("已取消 Google Drive 挂载。", "Google Drive mount cancelled.")
        )
        try:
            self.api("answerCallbackQuery", callback_query_id=query["id"], text=note[:180])
            self.api("editMessageText", chat_id=self.admin, message_id=prompt.message_id, text=note)
        except TelegramError:
            pass
        return True

    def handle(self, update, executor):
        query = update.get("callback_query")
        message = (query or update).get("message") or {}
        chat = message.get("chat") or {}
        sender = (query or message).get("from") or {}
        if (chat.get("type") != "private" or chat.get("id") != self.admin
                or sender.get("id") != self.admin or sender.get("is_bot")
                or message.get("sender_chat") or message.get("forward_origin")):
            return
        if query:
            if (message.get("from") or {}).get("id") != self.bot_id:
                return
            if self._handle_drive_auth_callback(query):
                return
        else:
            raw_text = (message.get("text") or "").strip()
            lowered = raw_text.lower()
            if lowered in ("/start", "/menu", "/help", "/usage", "/sessions") or lowered == "/lang" or lowered.startswith("/lang "):
                self.awaiting = None
            elif self.awaiting and time.monotonic() < self.awaiting[2] and raw_text:
                pass
            else:
                self.awaiting = None
                return

        busy = self.pending is not None and not self.pending.done()
        if busy:
            text = self.tr("正在处理，请稍等。", "Working. Please wait.")
            if query:
                self.api("answerCallbackQuery", callback_query_id=query["id"], text=text)
            else:
                self.api("sendMessage", chat_id=self.admin, text=text)
            return
        if query:
            self.awaiting = None
            action = self.buttons.get(query.get("data"))
            if not action or message.get("message_id") != self.message_id or time.monotonic() >= self.expires:
                self.api("answerCallbackQuery", callback_query_id=query["id"],
                         text=self.tr("菜单已失效，请发送 /menu。", "Expired. Send /menu."))
                return
            self.api("answerCallbackQuery", callback_query_id=query["id"])
        else:
            raw_text = (message.get("text") or "").strip()
            lowered = raw_text.lower()
            if lowered in ("/start", "/menu", "/help"):
                self.message_id = None
                action = ["home"]
            elif lowered == "/usage":
                self.message_id = None
                action = ["usage"]
            elif lowered == "/sessions":
                self.message_id = None
                action = ["list"]
            elif lowered == "/lang" or lowered.startswith("/lang "):
                self.message_id = None
                parts = lowered.split()
                action = ["set-lang", parts[1]] if len(parts) == 2 and parts[1] in LANGUAGES else ["settings"]
            else:
                kind, ctx, _ = self.awaiting
                self.awaiting = None
                self.message_id = None
                action = ["text-input", (kind, ctx, raw_text, message.get("message_id"))]
        # 先消费按钮，再交给唯一的工作线程。重复点击和进程重启前的旧按钮都无法执行。
        self.buttons.clear()
        self.pending = executor.submit(self.run, *action)

    def run(self, action, value=None):
        try:
            self.render(action, value)
        except TelegramError:
            print("Telegram 发送失败，请发 /menu 刷新 / Send /menu to refresh.", flush=True)
        except Exception as exc:  # noqa: BLE001
            # SDK 异常可能含有请求地址或代理凭据。
            print(f"Colab operation failed ({type(exc).__name__})", flush=True)
            self.message_id = None
            try:
                self.show(self.tr("未能确认结果。请先查看运行中会话，再检查 VPS 上的 Google 登录。",
                                  "Result unknown. Check sessions and Google sign-in on the VPS."))
            except TelegramError:
                pass

    def _explain_allocation_failure(self, result):
        diag = getattr(self.colab, "last_diagnosis", None)
        diag = diag if isinstance(diag, dict) else {}
        kind = diag.get("kind")
        code = diag.get("code")
        elapsed = diag.get("elapsed")
        if kind == "denylisted":
            return self.tr(
                "⛔ Google Colab 限制了本次申请（outcome=5：账号或当前 VPS 出口 IP/IPv6 触发了自动化限制）。\n"
                "建议：\n1. 不要连续重试；\n2. 到「⚙️ 网络与设置」开启「强制 IPv4」或设置代理；\n"
                "3. 或在浏览器打开 https://colab.research.google.com/ 连接显卡后，在「运行中实例」一键接管。",
                "⛔ Google Colab blocked this request (outcome=5: account or VPS exit IP/IPv6 restricted).\n"
                "Stop retrying, enable Force IPv4 or set a proxy in Settings, or start a GPU at "
                "https://colab.research.google.com/ and attach it in Sessions.",
            )
        if kind == "tos":
            return self.tr(
                "⚠️ 需先同意服务条款：请在浏览器登录同一账号打开 https://colab.research.google.com/ 确认一次条款后再试。",
                "⚠️ Open https://colab.research.google.com/ in a browser once to accept the Colab Terms of Service.",
            )
        if kind == "entitlement":
            return self.tr(
                "❌ 当前账号无权申请该型号 GPU（HTTP 400）。请尝试改选 T4 标准版，或核对 Colab 订阅等级。",
                "❌ Account tier cannot request this GPU (HTTP 400). Try T4 Standard or check your Colab subscription.",
            )
        if kind == "auth_or_region":
            return self.tr(
                f"❌ Colab 拒绝访问（HTTP {code}）。可能是登录失效，或当前 VPS 所在地区（如香港）及 IPv6 不受 Colab 支持。\n"
                "请到「⚙️ 网络与设置」开启强制 IPv4 或配置支持地区的代理。",
                f"❌ Access denied (HTTP {code}). Check sign-in, or enable Force IPv4 / proxy in Settings if this VPS region is unsupported.",
            )
        if kind == "limit":
            return self.tr(
                "⚠️ 运行中的会话数量已达账号上限（HTTP 412）。请先在「运行中实例」查看或关闭旧实例。",
                "⚠️ Active session limit reached (HTTP 412). Check or stop existing VMs in Sessions first.",
            )
        if result == "capacity":
            hint = ""
            if kind == "fast_503":
                hint = self.tr(
                    f"\n💡 诊断：请求在 {elapsed}s 内被快速返回 HTTP {code}。若连 T4 也无法在 VPS 开出（而电脑/网页能开），"
                    "通常是当前 VPS 机房 IP 或 IPv6 被 Colab 限制：请到「⚙️ 网络与设置」开启「强制 IPv4」或配置代理，"
                    "也可在网页开好机器后回「运行中实例」一键接管。\n",
                    f"\n💡 Diagnosis: Instant HTTP {code} ({elapsed}s). If even T4 fails on this VPS while working in a browser, "
                    "enable Force IPv4 or set a proxy in Settings, or start in browser and attach in Sessions.\n",
                )
            return (
                self.tr("请先查运行中的会话。若没有目标 GPU，可在 Colab 网页选卡，再用 VPS 控制台连接。",
                        "Check running sessions first. You can also select a GPU in Colab and connect from the VPS.")
                + hint
                + "\nhttps://colab.research.google.com/"
            )
        return self.tr("未确认开机成功，请先查看运行中的会话。", "Startup unconfirmed. Check running sessions.")

    def _chat_settings_summary(self):
        has_token = bool(self.config.get("chat_token"))
        uname = self.config.get("chat_bot_username", "")
        token_text = (f"@{uname}" if uname else self.tr("已配置", "Configured")) if has_token else self.tr("未配置", "Not set")
        profile = self.config.get("chat_profile") or "default"
        users = self.config.get("chat_users") or self.label("无", "None")
        groups = self.config.get("chat_groups") or self.label("无", "None")
        return self.tr(
            f"聊天机器人 · {token_text}\n管理员 ID · {self.admin}\n智能体 Profile · {profile}\n"
            f"私聊问答用户 · {users}\n开放群 ID · {groups}",
            f"Chat Bot · {token_text}\nAdmin ID · {self.admin}\nProfile · {profile}\n"
            f"Chat-only users · {users}\nEnabled groups · {groups}",
        )

    def _render_hermes_vm(self, machine, info=None):
        back = [(self.label("返回实例", "Back to VM"), "instance", machine), (self.label("主菜单", "Menu"), "home")]
        if not machine.supports_models:
            self.show(machine.label + "\n" + self.tr("该实例不支持运行本地 GPU 模型与 Hermes。",
                                                     "This VM does not support GPU models and Hermes."), [back])
            return
        if info is None:
            self.show(machine.label + "\n" + self.tr("正在读取 Hermes 与网关状态…", "Checking Hermes and gateway status…"), [])
            try:
                info = self.colab.models(machine)
            except (OSError, RuntimeError):
                info = {"status": "connecting"}
        if info.get("status") != "info":
            self.show(machine.label + "\n" + self.model_result(info.get("status")),
                      [[(self.label("刷新", "Refresh"), "hermes-vm", (machine, None))], back])
            return
        h_inst = self.tr("已安装", "Installed") if info.get("hermes_installed") else self.tr("未安装", "Not installed")
        h_model = info.get("hermes_model") or self.label("自动推荐", "Auto")
        gw = (
            self.tr(f"运行中（PID {info.get('gateway_pid')}）", f"Running (PID {info.get('gateway_pid')})")
            if info.get("gateway_running")
            else self.tr("未运行", "Stopped")
        )
        drive_note = self.tr("已挂载", "Mounted") if info.get("drive_mounted") else self.tr("未挂载", "Not mounted")
        text = (
            f"{machine.label}\n🤖 Hermes · {h_inst}\n"
            + self.tr(f"模型 · {h_model}\n聊天网关 · {gw}\nGoogle Drive · {drive_note}\n\n",
                      f"Model · {h_model}\nChat gateway · {gw}\nGoogle Drive · {drive_note}\n\n")
            + self._chat_settings_summary()
        )
        rows = [
            [(self.label("🚀 安装/更新 Hermes Agent", "Install/Update Hermes"), "hermes-models", (machine, info, False))],
            [(self.label("💬 启动/切换内核聊天机器人", "Start/Switch Chat Bot"), "hermes-models", (machine, info, True))],
        ]
        if not info.get("drive_mounted"):
            rows.append([(self.label("☁️ 先挂载 Google Drive（开启记忆备份）", "Mount Google Drive first"),
                          "drive-vm", (machine, info))])
        if info.get("gateway_running"):
            rows.append([(self.label("⏹ 停止聊天网关", "Stop gateway"), "gateway-stop?", machine),
                         (self.label("📄 网关日志", "Gateway logs"), "view-log", (machine, "gateway"))])
        else:
            rows.append([(self.label("📄 网关日志", "Gateway logs"), "view-log", (machine, "gateway"))])
        rows.append([(self.label("🔑 聊天机器人配置", "Chat Bot settings"), "chat-config", machine),
                     (self.label("刷新", "Refresh"), "hermes-vm", (machine, None))])
        rows.append(back)
        self.show(text, rows)

    def _render_hermes_models(self, machine, info, with_gateway):
        if with_gateway and not self.config.get("chat_token"):
            self._render_chat_config(machine, need_token_notice=True)
            return
        memory = info.get("memory", 16000)
        installed = [t for t in info.get("models", []) if vm_models.model_name(t)]
        rec = "qwen3.5:35b" if memory >= 35000 else "qwen3.5:9b"
        candidates = list(dict.fromkeys([
            *( [info["hermes_model"]] if info.get("hermes_model") else [] ),
            *installed,
            rec,
            *[t for t in ("gemma4:26b", "mistral-small3.2:24b", "devstral:24b", "llama3.1:70b",
                          "qwen3.5:9b", "gemma4:12b", "llama3.1:8b")
              if vm_models.MODELS.get(t, 14000) <= memory],
        ]))
        drive_mounted = bool(info.get("drive_mounted"))
        rows = []
        for tag in candidates[:8]:
            mark = " ✓" if tag in installed else ""
            rows.append([(f"{tag}{mark}", "hermes-confirm?", (machine, tag, with_gateway, drive_mounted))])
        rows.append([(self.label("✏️ 输入其他模型标签", "Custom model tag"),
                      "hermes-custom-input", (machine, with_gateway, drive_mounted))])
        rows.append([(self.label("返回 Hermes", "Back"), "hermes-vm", (machine, info)),
                     (self.label("主菜单", "Menu"), "home")])
        mode_title = (
            self.tr("选择聊天机器人使用的 Hermes 模型（自动配置 64K 上下文并在内核后台启动网关）",
                    "Choose a Hermes model for the kernel chat bot (64K context verified)")
            if with_gateway
            else self.tr("选择要为 Hermes 配置并验证的模型（64K 上下文 + 工具调用测试）",
                         "Choose a model to install and verify for Hermes (64K context + tool calls)")
        )
        self.show(f"{machine.label}\n{mode_title}", rows)

    def _render_chat_config(self, machine=None, need_token_notice=False):
        prefix = (
            self.tr("⚠️ 启动聊天机器人前，请先设置一枚独立的聊天 Bot Token（不能与当前管理机器人共用）。\n\n",
                    "⚠️ Set a dedicated Chat Bot Token first (must be separate from this manager bot).\n\n")
            if need_token_notice
            else ""
        )
        text = prefix + self._chat_settings_summary()
        rows = [
            [(self.label("🔑 设置聊天 Bot Token", "Set Chat Bot Token"), "ask-input", ("chat_token", machine))],
            [(self.label("👤 设置私聊问答用户 ID", "Set DM chat user IDs"), "ask-input", ("chat_users", machine)),
             (self.label("👥 设置开放群 ID", "Set group IDs"), "ask-input", ("chat_groups", machine))],
            [(self.label("🗂 设置智能体 Profile 名", "Set profile name"), "ask-input", ("chat_profile", machine))],
        ]
        if machine is not None:
            rows.append([(self.label("返回实例 Hermes", "Back to Hermes"), "hermes-vm", (machine, None)),
                         (self.label("主菜单", "Menu"), "home")])
        else:
            rows.append([(self.label("返回", "Back"), "hermes-list"), (self.label("主菜单", "Menu"), "home")])
        self.show(text, rows)

    def _render_drive_vm(self, machine, info=None):
        back = [(self.label("返回实例", "Back to VM"), "instance", machine), (self.label("主菜单", "Menu"), "home")]
        if info is None:
            self.show(machine.label + "\n" + self.tr("正在检查 Google Drive 状态…", "Checking Google Drive status…"), [])
            try:
                info = self.colab.models(machine)
            except (OSError, RuntimeError):
                info = {"status": "connecting"}
        if info.get("status") != "info":
            self.show(machine.label + "\n" + self.model_result(info.get("status")),
                      [[(self.label("刷新", "Refresh"), "drive-vm", (machine, None))], back])
            return
        mounted = bool(info.get("drive_mounted"))
        profile = self.config.get("chat_profile") or info.get("hermes_profile") or "default"
        snaps = info.get("drive_snapshots", 0)
        profs = ", ".join(info.get("drive_profiles") or ()) or self.label("无", "None")
        state_line = self.tr("已挂载 (/content/drive)", "Mounted (/content/drive)") if mounted else self.tr("未挂载", "Not mounted")
        text = (
            f"{machine.label}\n☁️ Google Drive · {state_line}\n"
            + self.tr(f"当前 Profile · {profile}（快照 {snaps} 份）\n网盘已有备份 Profile · {profs}",
                      f"Current profile · {profile} ({snaps} snapshots)\nArchived profiles · {profs}")
        )
        rows = []
        if not mounted:
            rows.append([(self.label("🔗 挂载 Google Drive（手机网页授权）", "Mount Google Drive"), "drive-mount?", machine)])
        else:
            rows.append([
                (self.label("⬆️ 立即备份 Hermes", "Back up Hermes"), "drive-snap?", (machine, "backup", profile)),
                (self.label("⬇️ 从网盘恢复 Hermes", "Restore Hermes"), "drive-snap?", (machine, "restore", profile)),
            ])
        rows.append([(self.label("📄 备份日志", "Drive logs"), "view-log", (machine, "drive")),
                     (self.label("刷新", "Refresh"), "drive-vm", (machine, None))])
        rows.append(back)
        self.show(text, rows)

    def _render_settings(self, notice=""):
        ipv4_state = self.tr("已开启", "ON") if self.config.get("ipv4_only") else self.tr("未开启（系统默认）", "OFF (default)")
        proxy_val = self.config.get("proxy", "")
        if proxy_val:
            parsed = urlparse(proxy_val)
            proxy_state = f"{parsed.scheme}://{parsed.hostname}:{parsed.port}"
        else:
            proxy_state = self.tr("未设置（直连）", "None (direct)")
        lang_names = {"zh": "中文", "en": "English", "both": "中文 + English"}
        header = (notice + "\n\n") if notice else ""
        text = header + self.tr(
            "⚙️ VPS 网络与管理设置\n"
            f"强制 IPv4 · {ipv4_state}\n"
            f"出站代理 · {proxy_state}\n"
            f"菜单语言 · {lang_names.get(self.lang, self.lang)}\n\n"
            "💡 若 VPS 一直提示无法创建 GPU（含 T4），建议先点「连通性诊断」并尝试开启「强制 IPv4」或配置支持地区的代理。",
            "⚙️ VPS Network & Manager Settings\n"
            f"Force IPv4 · {ipv4_state}\n"
            f"Outbound proxy · {proxy_state}\n"
            f"Language · {lang_names.get(self.lang, self.lang)}\n\n"
            "💡 If GPU creation (even T4) always fails on this VPS, run Diagnostics and try enabling Force IPv4 or a proxy.",
        )
        toggle_ipv4 = self.label("关闭强制 IPv4", "Disable Force IPv4") if self.config.get("ipv4_only") else self.label("🌐 开启强制 IPv4", "Enable Force IPv4")
        rows = [
            [(self.label("🔍 VPS 开卡连通性诊断", "Run Colab Diagnostics"), "diagnose")],
            [(toggle_ipv4, "toggle-ipv4"),
             (self.label("🔌 设置代理", "Set proxy"), "ask-input", ("proxy", None))],
        ]
        if proxy_val:
            rows.append([(self.label("🧹 清除代理", "Clear proxy"), "clear-proxy")])
        rows.append([
            ("中文", "set-lang", "zh"),
            ("English", "set-lang", "en"),
            ("中+EN", "set-lang", "both"),
        ])
        rows.append([(self.label("🔑 聊天机器人配置", "Chat Bot settings"), "chat-config", None),
                     (self.label("返回", "Back"), "home")])
        self.show(text, rows)

    def _handle_text_input(self, kind, ctx, raw_text, user_msg_id):
        if raw_text.lower() in ("/cancel", "cancel", "q", "取消"):
            self.render("home", None)
            return
        if kind == "custom_model":
            machine = ctx
            if not vm_models.model_name(raw_text):
                self.show(self.tr("模型标签格式无效（仅支持本地 Ollama 标签，如 qwen3:8b）。",
                                  "Invalid local Ollama model tag (example: qwen3:8b)."))
                return
            tag = raw_text if ":" in raw_text.rsplit("/", 1)[-1] else raw_text + ":latest"
            self.render("install-custom?", (machine, tag))
            return
        if kind == "hermes_custom_model":
            machine, with_gateway, use_drive = ctx
            if not vm_models.model_name(raw_text):
                self.show(self.tr("模型标签格式无效（仅支持本地 Ollama 标签，如 qwen3.5:9b）。",
                                  "Invalid local Ollama model tag (example: qwen3.5:9b)."))
                return
            tag = raw_text if ":" in raw_text.rsplit("/", 1)[-1] else raw_text + ":latest"
            self.render("hermes-confirm?", (machine, tag, with_gateway, use_drive))
            return
        if kind == "chat_token":
            if user_msg_id:
                try:
                    self.api("deleteMessage", chat_id=self.admin, message_id=user_msg_id)
                except TelegramError:
                    pass
            if raw_text == "-":
                self.config.pop("chat_token", None)
                self.config.pop("chat_bot_username", None)
                self.persist_config()
                self._render_chat_config(ctx)
                return
            if not TOKEN_RE.fullmatch(raw_text) or raw_text == self.config.get("token"):
                self.show(self.tr("Token 无效，或与当前管理机器人相同。请使用 @BotFather 创建另一枚独立的聊天机器人 Token。",
                                  "Invalid token or identical to the manager bot. Use a separate bot token from @BotFather."))
                return
            uname = ""
            try:
                chat_api = Telegram(raw_text)
                me = chat_api("getMe")
                if chat_api("getWebhookInfo").get("url"):
                    self.show(self.tr("该机器人绑定了 Webhook，请使用未绑定 Webhook 的机器人。",
                                      "That bot has an active webhook. Use a bot without a webhook."))
                    return
                uname = str(me.get("username") or "")
            except TelegramError:
                self.show(self.tr("无法验证该聊天机器人 Token，请核对后重试。",
                                  "Could not verify that bot token with Telegram. Check and retry."))
                return
            self.config["chat_token"] = raw_text
            if re.fullmatch(r"[A-Za-z0-9_]{3,64}", uname):
                self.config["chat_bot_username"] = uname
            self.persist_config()
            self._render_chat_config(ctx)
            return
        if kind in ("chat_users", "chat_groups"):
            cleared = "" if raw_text == "-" else raw_text
            users = cleared if kind == "chat_users" else self.config.get("chat_users", "")
            groups = cleared if kind == "chat_groups" else self.config.get("chat_groups", "")
            try:
                roles = validate(str(self.admin), users, groups)
            except (TypeError, ValueError):
                self.show(self.tr("ID 格式有误：普通私聊用户填正整数（不含管理员自己），群 ID 填负整数，多个用英文逗号分隔，输入 - 清空。",
                                  "Invalid IDs: use positive user IDs (excluding admin), negative group IDs, comma-separated, or - to clear."))
                return
            if roles["users"]:
                self.config["chat_users"] = roles["users"]
            else:
                self.config.pop("chat_users", None)
            if roles["groups"]:
                self.config["chat_groups"] = roles["groups"]
            else:
                self.config.pop("chat_groups", None)
            self.persist_config()
            self._render_chat_config(ctx)
            return
        if kind == "chat_profile":
            profile = "default" if raw_text == "-" else raw_text.lower()
            if not vm_models.PROFILE_RE.fullmatch(profile):
                self.show(self.tr("Profile 名称仅支持小写字母、数字、下划线和短横线（如 default 或 coder）。",
                                  "Profile name must match [a-z0-9][a-z0-9_-]{0,63} (e.g. default or coder)."))
                return
            if profile == "default":
                self.config.pop("chat_profile", None)
            else:
                self.config["chat_profile"] = profile
            self.persist_config()
            self._render_chat_config(ctx)
            return
        if kind == "proxy":
            if raw_text == "-":
                self.config.pop("proxy", None)
                alloc.apply_network_settings("", bool(self.config.get("ipv4_only")))
                self.persist_config()
                self._render_settings(self.tr("✅ 已清除代理设置。", "✅ Proxy cleared."))
                return
            try:
                clean = alloc.validate_proxy_url(raw_text)
            except ValueError:
                self.show(self.tr("代理格式无效。示例：http://127.0.0.1:7890 或 socks5h://127.0.0.1:1080（发送 - 清除）。",
                                  "Invalid proxy URL. Example: http://127.0.0.1:7890 or socks5h://127.0.0.1:1080 (- to clear)."))
                return
            self.config["proxy"] = clean
            alloc.apply_network_settings(clean, bool(self.config.get("ipv4_only")))
            self.persist_config()
            self._render_settings(self.tr("✅ 代理已保存并立即生效。", "✅ Proxy saved and applied."))

    def render(self, action, value):
        tr = self.tr
        back = [(self.label("返回", "Back"), "home")]
        cancel = (self.label("取消", "Cancel"), "home")
        if action == "home":
            self.show(tr("个人 Colab · 全功能管理菜单\n使用当前 Google 账号的 Colab 额度。",
                         "Personal Colab · Full Manager\nUses the signed-in account’s Colab allowance."))
        elif action == "text-input":
            self._handle_text_input(*value)
        elif action == "ask-input":
            kind, ctx = value
            prompts = {
                "chat_token": tr(
                    "请直接发送独立聊天机器人的 Token（由 @BotFather 创建，不能与本管理机器人相同）。\n"
                    "收到后会自动尝试删除消息并验证。发送 - 可清除，发送 /menu 取消。",
                    "Send the dedicated Chat Bot Token from @BotFather (must differ from this manager bot).\n"
                    "Send - to clear or /menu to cancel.",
                ),
                "chat_users": tr(
                    "请发送允许私聊文字问答的普通用户数字 ID（多个用英文逗号分隔，不要填管理员 ID；发送 - 清空）。",
                    "Send comma-separated numeric user IDs for chat-only DM Q&A (excluding admin; send - to clear).",
                ),
                "chat_groups": tr(
                    "请发送允许开启问答与管理员任务的 Telegram 群 ID（负数，如 -1001234567890，多个用逗号分隔；发送 - 清空）。",
                    "Send comma-separated negative Telegram group IDs (e.g. -1001234567890; send - to clear).",
                ),
                "chat_profile": tr(
                    "请发送 Hermes 智能体 Profile 名称（如 default 或 coder；发送 - 恢复 default）。",
                    "Send the Hermes profile name (e.g. default or coder; send - for default).",
                ),
                "proxy": tr(
                    "请发送 VPS 访问 Google 使用的代理地址（如 http://127.0.0.1:7890 或 socks5h://127.0.0.1:1080；发送 - 清除代理）。",
                    "Send the outbound proxy URL for Google requests (e.g. http://127.0.0.1:7890 or socks5h://127.0.0.1:1080; - to clear).",
                ),
            }
            self.awaiting = (kind, ctx, time.monotonic() + INPUT_SECONDS)
            self.show(prompts[kind], [back])
        elif action == "custom-model-input":
            self.awaiting = ("custom_model", value, time.monotonic() + INPUT_SECONDS)
            self.show(
                f"{value.label}\n" + tr("请直接发送要安装的本地 Ollama 模型标签（例如 qwen3:8b 或 codellama:13b），发送 /menu 取消。",
                                        "Send the local Ollama model tag to install (e.g. qwen3:8b), or /menu to cancel."),
                [[(self.label("返回实例", "Back to VM"), "instance", value)]],
            )
        elif action == "hermes-custom-input":
            machine, with_gw, use_drive = value
            self.awaiting = ("hermes_custom_model", (machine, with_gw, use_drive), time.monotonic() + INPUT_SECONDS)
            self.show(
                f"{machine.label}\n" + tr("请直接发送用于 Hermes 的本地 Ollama 模型标签（需支持工具调用与 64K 上下文，如 qwen3.5:9b）。",
                                          "Send a local Ollama model tag supporting tool calls & 64K context (e.g. qwen3.5:9b)."),
                [[(self.label("返回 Hermes", "Back"), "hermes-vm", (machine, None))]],
            )
        elif action == "gpus":
            choices = [(gpu + (" High-RAM" if high else ""), "start?", (gpu, high)) for gpu, high in GPU_OPTIONS]
            self.show(tr("选择个人 Colab GPU。High-RAM 增加系统内存，显存以实际分配为准。",
                         "Choose a personal Colab GPU. High-RAM increases system RAM. GPU memory varies."),
                      [choices[i:i + 2] for i in range(0, len(choices), 2)] + [back])
        elif action in ("list", "install-list", "stops", "hermes-list", "drive-list"):
            machines = self.colab.sessions()
            if not machines:
                if action == "hermes-list":
                    self.show(tr("当前没有运行中的机器。可先配置聊天机器人参数，或先选 GPU 开机。",
                                 "No running VMs. You can pre-configure Chat Bot settings or start a GPU first."),
                              [[(self.label("🔑 聊天机器人配置", "Chat Bot settings"), "chat-config", None)],
                               [(self.label("🟢 选 GPU 开机", "Start GPU"), "gpus")], back])
                    return
                self.show(tr("当前没有运行中的机器。", "No running VMs."))
                return
            labels = [f"{i}. {m.label}" for i, m in enumerate(machines, 1)]
            if action == "list":
                rows = [[(label, "instance", m)] for label, m in zip(labels, machines)]
                self.show(tr("点选运行中的实例查看详情、模型、Hermes 或网盘。", "Select a running VM for details, models, Hermes or Drive.")
                          + "\n" + "\n".join(labels), rows + self.home())
            elif action == "install-list":
                rows = [[(label, "models", m)] for label, m in zip(labels, machines) if m.supports_models]
                if rows:
                    self.show(tr("选择安装模型的 GPU 实例。", "Choose a GPU for the model."), rows + [back])
                else:
                    self.show(tr("当前没有可安装模型的 GPU 实例。", "No supported GPU running."))
            elif action == "hermes-list":
                rows = [[(label, "hermes-vm", (m, None))] for label, m in zip(labels, machines) if m.supports_models]
                extra = [[(self.label("🔑 聊天机器人配置", "Chat Bot settings"), "chat-config", None)], back]
                if rows:
                    self.show(tr("选择要管理 Hermes / 聊天机器人的 GPU 实例。", "Choose a GPU VM for Hermes / Chat Bot."),
                              rows + extra)
                else:
                    self.show(tr("当前没有支持 Hermes 的 GPU 实例。", "No supported GPU running."), extra)
            elif action == "drive-list":
                rows = [[(label, "drive-vm", (m, None))] for label, m in zip(labels, machines)]
                self.show(tr("选择要挂载 Google Drive 或备份/恢复 Hermes 的实例。",
                             "Choose a VM for Google Drive mount, backup or restore."), rows + [back])
            else:
                rows = [[(label, "stop?", m)] for label, m in zip(labels, machines)]
                if len(machines) > 1:
                    rows.append([(self.label("🔴 全部关机", "Stop ALL VMs"), "stop-all?", len(machines))])
                self.show(tr("选择要停止的机器。下一步需确认。", "Choose one VM to stop, then confirm."), rows + [back])
        elif action == "attach":
            attached = self.colab.attach_machine(value)
            if attached is None:
                self.show(tr("未能登记该实例，可能实例已变化或存在同名会话。",
                             "Could not register this VM. Refresh Sessions and check for duplicate names."))
                return
            self.render("instance", attached)
        elif action in ("instance", "models"):
            if not value.supports_models:
                extra_rows = []
                if not value.registered:
                    extra_rows.append([(self.label("🔗 登记本机会话名", "Register session name"), "attach", value)])
                extra_rows.extend([[(self.label("关机", "Stop VM"), "stop?", value)], back])
                self.show(value.label + "\n" + tr("该机型不支持菜单安装模型。", "Model install unavailable on this VM."),
                          extra_rows)
                return
            self.show(value.label + "\n" + tr("正在读取显存和本地模型…", "Checking VRAM and local models…"), [])
            try:
                info = self.colab.models(value)
            except (OSError, RuntimeError):
                info = {"status": "connecting"}
            self.model_menu(value, info, action == "models")
        elif action == "choose":
            self.model_menu(*value, choose=True)
        elif action == "delete-list":
            machine, installed = value
            rows = [[(f"🗑 {tag}", "delete-model?", (machine, tag))] for tag in installed[:16]]
            rows.append([(self.label("返回实例", "Back to VM"), "instance", machine), (self.label("主菜单", "Menu"), "home")])
            self.show(f"{machine.label}\n" + tr("选择要从实例磁盘删除的本地模型：", "Choose a local model to delete:"), rows)
        elif action == "delete-model?":
            machine, tag = value
            self.show(f"{machine.label}\n🗑 {tag}\n" + tr("确认删除该本地模型并释放磁盘？90 秒内确认。",
                                                          "Delete this local model from the VM? Confirm within 90 seconds."),
                      [[(self.label("确认删除", "Confirm delete"), "delete-model", value), cancel]], confirm=True)
        elif action == "delete-model":
            machine, tag = value
            self.show(f"{machine.label}\n" + tr(f"正在删除 {tag}…", f"Deleting {tag}…"), [])
            res = self.colab.vm_action(machine, "delete_model", {"tag": tag}, limit=45)
            self.show(f"{machine.label} · {tag}\n" + self.model_result(res.get("status")),
                      [[(self.label("返回实例", "Back to VM"), "instance", machine)], back])
        elif action == "install?":
            if self.job and not self.job.status:
                self.show(self.job_text(self.job))
                return
            machine, tag = value
            self.show(f"{machine.label}\n📦 {tag}\n" + tr(
                "下载到这台实例的临时磁盘，不切换 Hermes。运行消耗 Colab 额度，安装限时 20 分钟。90 秒内确认。",
                "Downloads to this VM’s temporary disk. Keeps the current Hermes model. Uses Colab units. "
                "20-minute install limit. Confirm within 90 seconds."),
                [[(self.label("确认安装", "Confirm install"), "install", value), cancel]], confirm=True)
        elif action == "install-custom?":
            if self.job and not self.job.status:
                self.show(self.job_text(self.job))
                return
            machine, tag = value
            self.show(f"{machine.label}\n📦 {tag}\n" + tr(
                "安装自定义本地 Ollama 模型标签，不切换 Hermes。限时 20 分钟，90 秒内确认。",
                "Install custom local Ollama model tag without switching Hermes. 20-min limit. Confirm within 90s."),
                [[(self.label("确认安装", "Confirm install"), "install-custom", value), cancel]], confirm=True)
        elif action == "install":
            self.start_install(*value)
        elif action == "install-custom":
            machine, tag = value
            self.start_custom_job(
                machine,
                tag,
                "custom_model",
                lambda: self.colab.vm_action(machine, "install_custom", {"tag": tag, "installer": OLLAMA_INIT},
                                             limit=vm_models.INSTALL_SECONDS),
            )
        elif action == "hermes-vm":
            self._render_hermes_vm(*value)
        elif action == "hermes-models":
            self._render_hermes_models(*value)
        elif action == "chat-config":
            self._render_chat_config(value)
        elif action == "hermes-confirm?":
            if self.job and not self.job.status:
                self.show(self.job_text(self.job))
                return
            machine, tag, with_gw, use_drive = value
            mode_desc = (
                tr("将安装/复用 Hermes，验证 64K 上下文与工具调用，并在 Colab 内核后台启动聊天机器人网关。",
                   "Installs/reuses Hermes, verifies 64K context & tool calls, and starts the chat gateway in the Colab kernel.")
                if with_gw
                else tr("将安装/复用 Hermes，并下载与验证所选 64K 上下文模型（不启动聊天网关）。",
                        "Installs/reuses Hermes and verifies the selected 64K context model (without starting chat gateway).")
            )
            drive_desc = (
                tr("\n☁️ 已检测到 Google Drive 挂载，将自动恢复并开启备份。", "\n☁️ Drive mounted: will restore and back up profile.")
                if use_drive
                else ""
            )
            self.show(f"{machine.label}\n🤖 Hermes · {tag}\n{mode_desc}{drive_desc}\n"
                      + tr("限时 20 分钟，90 秒内确认。", "20-minute limit. Confirm within 90 seconds."),
                      [[(self.label("确认执行", "Confirm"), "hermes-run", value), cancel]], confirm=True)
        elif action == "hermes-run":
            machine, tag, with_gw, use_drive = value
            label_tag = f"Hermes ({tag})" + (" + Bot" if with_gw else "")
            cfg_snapshot = dict(self.config)
            self.start_custom_job(
                machine,
                label_tag,
                "hermes",
                lambda: self.colab.launch_hermes(
                    machine,
                    tag,
                    with_gateway=with_gw,
                    use_drive=use_drive,
                    chat_cfg=cfg_snapshot,
                    lang=self.lang,
                    tg_lang=self.lang,
                ),
            )
        elif action == "gateway-stop?":
            self.show(f"{value.label}\n" + tr("确认停止这台实例上的 Hermes 聊天网关？（不会关闭 GPU）",
                                              "Stop the Hermes chat gateway on this VM? (GPU stays running)"),
                      [[(self.label("确认停止网关", "Confirm stop gateway"), "gateway-stop", value), cancel]], confirm=True)
        elif action == "gateway-stop":
            self.show(f"{value.label}\n" + tr("正在停止聊天网关…", "Stopping chat gateway…"), [])
            res = self.colab.vm_action(value, "gateway_stop", {}, limit=45)
            self.show(f"{value.label}\n" + self.model_result(res.get("status")),
                      [[(self.label("返回 Hermes", "Back to Hermes"), "hermes-vm", (value, None))], back])
        elif action == "drive-vm":
            self._render_drive_vm(*value)
        elif action == "drive-mount?":
            if self.job and not self.job.status:
                self.show(self.job_text(self.job))
                return
            self.show(
                f"{value.label}\n" + tr(
                    "☁️ 挂载 Google Drive 到 /content/drive\n挂载后虚拟机上的程序可访问你的网盘文件。若需要授权，稍后会在私聊发送授权链接与确认按钮。90 秒内确认。",
                    "☁️ Mount Google Drive at /content/drive\nPrograms on the VM can access Drive files. If consent is required, you will receive an auth link and button in DM. Confirm within 90s.",
                ),
                [[(self.label("确认挂载", "Confirm mount"), "drive-mount", value), cancel]],
                confirm=True,
            )
        elif action == "drive-mount":
            self.start_custom_job(
                value,
                "Google Drive",
                "drive",
                lambda: self.colab.mount_drive(value, self.prompt_drive_auth),
            )
        elif action == "drive-snap?":
            machine, mode, profile = value
            desc = (
                tr(f"立即将智能体 {profile} 的记忆、人设与技能备份到 Google Drive？",
                   f"Back up Hermes profile '{profile}' to Google Drive now?")
                if mode == "backup"
                else tr(f"从 Google Drive 最新备份恢复智能体 {profile} 缺少的文件？",
                        f"Restore missing files for Hermes profile '{profile}' from Google Drive?")
            )
            self.show(f"{machine.label}\n☁️ {desc}",
                      [[(self.label("确认", "Confirm"), "drive-snap", value), cancel]], confirm=True)
        elif action == "drive-snap":
            machine, mode, profile = value
            self.show(f"{machine.label}\n" + tr("正在同步 Google Drive…", "Syncing with Google Drive…"), [])
            res = self.colab.drive_snapshot(machine, mode, profile)
            self.show(f"{machine.label}\n" + self.model_result(res.get("status"), res.get("detail", "")),
                      [[(self.label("返回 Drive", "Back to Drive"), "drive-vm", (machine, None))], back])
        elif action == "logs-menu":
            rows = [
                [(self.label("聊天网关日志", "Gateway logs"), "view-log", (value, "gateway")),
                 (self.label("Ollama 日志", "Ollama logs"), "view-log", (value, "ollama"))],
                [(self.label("Drive 备份日志", "Drive logs"), "view-log", (value, "drive"))],
                [(self.label("返回实例", "Back to VM"), "instance", value), (self.label("主菜单", "Menu"), "home")],
            ]
            self.show(f"{value.label}\n" + tr("选择要查看的日志（已自动脱敏凭据）：", "Choose logs to view (secrets redacted):"), rows)
        elif action == "view-log":
            machine, source = value
            self.show(f"{machine.label}\n" + tr("正在读取日志…", "Reading logs…"), [])
            res = self.colab.vm_action(machine, "logs", {"source": source}, limit=30)
            lines = (res.get("lines") or "").strip() if res.get("status") == "logs" else ""
            body = lines if lines else tr("暂无对应日志内容。", "No log entries found.")
            self.show(f"{machine.label} · {source}\n\n{body[:3500]}",
                      [[(self.label("刷新日志", "Refresh"), "view-log", value),
                        (self.label("返回实例", "Back to VM"), "instance", machine)], back])
        elif action == "restart-kernel?":
            self.show(f"{value.label}\n" + tr("确认重启该实例的 Jupyter 内核？正在内核中运行的聊天网关会停止，磁盘文件与已下载模型会保留。",
                                              "Restart Jupyter kernels on this VM? Any running kernel gateway will stop; disk and models stay intact."),
                      [[(self.label("确认重启内核", "Confirm restart"), "restart-kernel", value), cancel]], confirm=True)
        elif action == "restart-kernel":
            self.show(f"{value.label}\n" + tr("正在重启内核…", "Restarting kernel…"), [])
            outcome = self.colab.restart_kernel(value)
            msg = {
                "restarted": tr("✅ 内核已重启。", "✅ Kernel restarted."),
                "idle": tr("当前没有活动的内核，无需重启。", "No active kernels to restart."),
                "changed": tr("实例已变化，请重新选择。", "Session changed."),
            }.get(outcome, tr("未能确认内核状态。", "Kernel status unconfirmed."))
            self.show(f"{value.label}\n{msg}", [[(self.label("返回实例", "Back to VM"), "instance", value)], back])
        elif action == "settings":
            self._render_settings()
        elif action == "toggle-ipv4":
            enabled = not bool(self.config.get("ipv4_only"))
            if enabled:
                self.config["ipv4_only"] = True
            else:
                self.config.pop("ipv4_only", None)
            alloc.apply_network_settings(self.config.get("proxy", ""), enabled)
            self.persist_config()
            note = tr("✅ 已开启强制 IPv4（避免 VPS IPv6 段被 Colab 拒绝）。", "✅ Force IPv4 enabled.") if enabled else tr("已恢复默认双栈网络。", "Restored default network stack.")
            self._render_settings(note)
        elif action == "clear-proxy":
            self.config.pop("proxy", None)
            alloc.apply_network_settings("", bool(self.config.get("ipv4_only")))
            self.persist_config()
            self._render_settings(tr("✅ 已清除代理设置。", "✅ Proxy cleared."))
        elif action == "set-lang":
            if value in LANGUAGES:
                self.lang = value
                self.config["lang"] = value
                self.persist_config()
            self._render_settings(tr("✅ 语言已更新。", "✅ Language updated."))
        elif action == "diagnose":
            self.show(tr("正在检测 VPS 到 Google Colab 的网络与账号状态…", "Checking VPS connectivity to Google Colab…"), [])
            rep = self.colab.diagnose_network(self.config)
            tun = tr("正常", "OK") if rep["tunnel_ok"] else tr("连接失败", "FAILED")
            bal = f"{rep['balance']:.2f} CCU" if isinstance(rep["balance"], (int, float)) else "—"
            p_text = f"{rep['proxy_scheme'].upper()}" if rep["proxy_enabled"] else tr("直连（无代理）", "Direct (no proxy)")
            last = rep.get("last_diagnosis") or {}
            last_line = (
                f"{last.get('kind')} (HTTP {last.get('code') or '—'}, outcome={last.get('outcome')}, {last.get('elapsed', '—')}s)"
                if last
                else tr("暂无失败记录", "None")
            )
            advice = []
            if "IPv6" in rep["family"] and not rep["ipv4_only"]:
                advice.append(tr("• 当前 VPS 默认优先走 IPv6，大量 VPS 的 IPv6 段会被 Colab 拒绝分配 GPU，强烈建议点击开启「强制 IPv4」！",
                                 "• IPv6 is preferred on this VPS. Many VPS IPv6 ranges are rejected by Colab—enable Force IPv4!"))
            if not rep["proxy_enabled"]:
                advice.append(tr("• 当前 VPS 为机房 IP 直连：若开启强制 IPv4 后连 T4 仍秒报 HTTP 503，说明该 VPS 机房段或所在地区（如香港）受 Colab 限制，请设置支持地区的代理，或在网页端开卡后用本菜单一键接管。",
                                 "• Direct datacenter IP: if even T4 returns instant HTTP 503 with Force IPv4 ON, set a supported regional proxy or start the GPU in your browser and attach it here."))
            text = (
                tr("🔍 VPS · Colab 诊断报告\n", "🔍 VPS · Colab Diagnostics\n")
                + tr(f"网络协议栈 · {rep['family']}\n", f"Network stack · {rep['family']}\n")
                + tr(f"出站通道 · {p_text}\n", f"Outbound · {p_text}\n")
                + tr(f"Colab 会话接口 · {tun}（{rep['latency_ms']} ms）\n", f"Tunnel API · {tun} ({rep['latency_ms']} ms)\n")
                + tr(f"账号算力余额 · {bal}（运行中 {rep['active_count']} 台）\n", f"Balance · {bal} ({rep['active_count']} active)\n")
                + tr(f"最近一次开卡记录 · {last_line}", f"Last allocation error · {last_line}")
            )
            if advice:
                text += "\n\n" + "\n".join(advice)
            self.show(text, [[(self.label("返回设置", "Back to Settings"), "settings")], back])
        elif action == "install-status":
            if self.job:
                self.show(self.job_text(self.job))
            else:
                self.show(tr("当前没有后台安装任务。", "No active installation task."))
        elif action == "usage":
            balance, rate, count = self.colab.usage()
            self.show(tr(f"剩余 {balance:.2f} 个计算单元\n当前每小时消耗 {rate:.2f}\n运行中 {count} 台",
                         f"{balance:.2f} units left\nUsage {rate:.2f}/hr\n{count} active VMs"))
        elif action == "start?":
            gpu, high = value
            label = gpu + (" High-RAM" if high else "")
            balance, _, _ = self.colab.usage()
            self.show(label + "\n" + tr(
                f"个人 Colab · 余额 {balance:.2f} 个计算单元\n运行会消耗 Colab 额度。仅开机，不安装模型。90 秒内确认。",
                f"Personal Colab · {balance:.2f} compute units left\nUses Colab allowance. No model install. Confirm within 90 seconds."),
                      [[(self.label("确认开机", "Confirm start"), "start", value), cancel]], confirm=True)
        elif action == "stop?":
            warning = ""
            if self.job and not self.job.status and self.job.target.endpoint == value.endpoint:
                warning = tr("这台机器正在安装模型，关机会中断安装。", "Stopping will interrupt this install.") + "\n"
            profile = self.config.get("chat_profile") or "default"
            rows = [
                [(self.label("确认关机", "Confirm stop"), "stop", value), cancel],
                [(self.label("☁️ 先备份 Hermes 到 Drive 再关机", "Back up Hermes then stop"), "backup-stop", (value, profile))],
            ]
            self.show(value.label + "\n" + warning + tr("关机会清空虚拟机磁盘，未备份的文件将丢失。90 秒内确认。",
                                                         "Stopping erases the VM disk. Unsaved data will be lost. Confirm within 90 seconds."),
                      rows, confirm=True)
        elif action == "backup-stop":
            machine, profile = value
            self.show(machine.label + "\n" + tr("正在备份 Hermes 到 Google Drive，备份成功后再关机…",
                                                "Backing up Hermes to Google Drive before stopping…"), [])
            snap = self.colab.drive_snapshot(machine, "backup", profile)
            if snap.get("status") != "drive_backed_up":
                self.show(machine.label + "\n" + tr("⚠️ 备份未成功，已取消关机以保护数据。\n",
                                                    "⚠️ Backup failed. Stop aborted to protect data.\n")
                          + self.model_result(snap.get("status"), snap.get("detail", "")),
                          [[(self.label("返回实例", "Back to VM"), "instance", machine)], back])
                return
            result = self.colab.stop(machine)
            if result == "stopped":
                self.show(tr("✅ 已备份到 Google Drive 并安全关机", "✅ Backed up to Drive and stopped") + " · " + machine.label)
            else:
                self.show(tr("备份已完成，但关机尚未确认，请刷新会话。", "Backup complete, but stop unconfirmed. Refresh Sessions."))
        elif action == "stop-all?":
            self.show(tr(f"确认停止全部 {value} 台运行中的机器？所有实例的临时磁盘都会清空。90 秒内确认。",
                         f"Stop ALL {value} running VMs? Their temporary disks will be erased. Confirm within 90s."),
                      [[(self.label("确认全部关机", "Confirm stop all"), "stop-all", None), cancel]], confirm=True)
        elif action == "stop-all":
            self.show(tr("正在停止全部运行中的实例…", "Stopping all running VMs…"), [])
            stopped, total = self.colab.stop_all()
            self.show(tr(f"已停止 {stopped}/{total} 台实例。", f"Stopped {stopped}/{total} VMs."))
        elif action == "start":
            self.show(tr("正在申请 GPU，本次最多等待 90 秒，不自动重试。",
                         "Requesting a GPU. Waiting up to 90 seconds. No automatic retry."), [])
            result = self.colab.start(value)
            if result == "started":
                machine = self.colab.started_machine
                name = machine.name if isinstance(machine, Machine) and machine.registered else value[0].lower()
                shape_note = ""
                if isinstance(machine, Machine) and value[0] in ("A100", "T4") and machine.high != value[1]:
                    actual = "High-RAM" if machine.high else "Standard"
                    shape_note = "\n" + tr(f"⚠️ 注意：实际分配规格为 {actual}。", f"⚠️ Note: Assigned shape is {actual}.")
                self.show(tr(f"已开机 · {name}{shape_note}\n可直接点下方按钮安装模型、部署 Hermes 或挂载网盘。",
                             f"VM ready · {name}{shape_note}\nUse the buttons below to install models, deploy Hermes or mount Drive.")
                          + f"\ncolab-setup --session {name} --telegram-setup --foreground --drive --telegram-lang {self.lang}",
                          [[(self.label(f"📦 为 {name} 安装模型", f"Install model on {name}"), "models", machine)],
                           [(self.label(f"🤖 为 {name} 部署 Hermes", f"Hermes on {name}"), "hermes-vm", (machine, None)),
                            (self.label("☁️ 挂载 Drive", "Mount Drive"), "drive-vm", (machine, None))],
                           back])
            elif result == "existing":
                self.show(tr("同名或同型号机器已在运行，未重复开机。", "Name or GPU already running. No new VM requested."))
            elif result == "timeout":
                self.show(tr("申请超时，未重试。Google 可能已经收到申请，请先点「运行中实例」核对。",
                             "Request timed out. No retry. Check Sessions first because Google may have received it."))
            else:
                self.show(
                    self._explain_allocation_failure(result),
                    [[(self.label("⚙️ 网络与设置（强制 IPv4 / 诊断）", "Settings (Force IPv4 / Diagnostics)"), "settings")],
                     *self.home()],
                )
        elif action == "stop":
            self.show(tr("正在核对并停止机器…", "Checking and stopping the VM…"), [])
            result = self.colab.stop(value)
            if result == "changed":
                self.show(tr("会话已变化，未执行关机。", "Session changed. No stop requested."))
            elif result == "stopped":
                self.show(tr("已关机", "Stopped") + " · " + value.label)
            else:
                self.show(tr("关机尚未确认，请刷新会话。", "Stop unconfirmed. Check running sessions."))


def poll(manager):
    offset = 0
    with ThreadPoolExecutor(max_workers=1) as pool:
        while True:
            try:
                updates = manager.api("getUpdates", offset=offset, timeout=40, allowed_updates=["message", "callback_query"])
                for update in updates:
                    offset = update["update_id"] + 1
                    manager.handle(update, pool)
            except TelegramError as exc:
                if exc.args[0] in (401, 404, 409):
                    raise
                print(f"Telegram 暂时不可用 / Retrying Telegram ({exc})", flush=True)
                time.sleep(5)


def launch_background():
    """子进程先使用原终端完成授权，成功脱离终端后才通知调用者。"""
    reader, writer = os.pipe()
    with os.fdopen(reader, "rb") as ready:
        try:
            command = [sys.executable, "-u", __file__, *sys.argv[1:], "--ready-fd", str(writer)]
            worker = subprocess.Popen(command, pass_fds=(writer,))
        finally:
            os.close(writer)
        if ready.read(1) != b"1":
            raise SystemExit(worker.wait() or 1)
    print(f"管理机器人已转入后台 / Manager running in background (PID {worker.pid})", flush=True)


def detach():
    # 在登录后再 setsid，输入 Token 和授权码时仍有可用的控制终端。
    sys.stdout.flush()
    sys.stderr.flush()
    os.setsid()
    os.chdir(CONFIG.parent)
    log = os.open(CONFIG.with_suffix(".log"), os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        os.fchmod(log, 0o600)
        with open(os.devnull, "rb") as null:
            os.dup2(null.fileno(), 0)
        os.dup2(log, 1)
        os.dup2(log, 2)
    finally:
        os.close(log)


def listen_for_stop():
    # 令当前进程自己退出，避免给 PID 已被复用的其他程序发信号。
    fifo = CONFIG.with_suffix(".fifo")
    if fifo.exists() and stat.S_ISFIFO(fifo.lstat().st_mode):
        fifo.unlink()
    os.mkfifo(fifo, 0o600)
    fd = os.open(fifo, os.O_RDWR | os.O_NOFOLLOW)

    def wait_for_stop():
        while os.read(fd, 1) != b"q":
            pass
        os.kill(os.getpid(), signal.SIGINT)

    signal.signal(signal.SIGINT, signal.default_int_handler)
    threading.Thread(target=wait_for_stop, daemon=True).start()
    return fd


def control_manager(lock, stop):
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        pass
    else:
        return "stopped"
    try:
        fd = os.open(CONFIG.with_suffix(".fifo"), os.O_WRONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    except OSError:
        return "busy"
    try:
        if not stat.S_ISFIFO(os.fstat(fd).st_mode):
            raise SystemExit("管理通道异常 / Invalid manager control pipe.")
        if not stop:
            return "running"
        os.write(fd, b"q")
    finally:
        os.close(fd)
    for _ in range(50):
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            time.sleep(0.1)
        else:
            return "ended"
    return "stopping"


STATUS = {
    "unbound": ("未绑定", "Not configured"),
    "stopped": ("已绑定 · 未运行", "Configured · Stopped"),
    "running": ("运行中", "Running"),
    "busy": ("正在启动或旧版进程占用", "Starting or running an older version"),
}


def manager_state():
    """打开面板只检查本机锁和控制管道，不读取令牌或访问网络。"""
    try:
        with CONFIG.with_suffix(".lock").open("r") as lock:
            state = control_manager(lock, False)
    except FileNotFoundError:
        state = "stopped"
    return "unbound" if state == "stopped" and not CONFIG.is_file() else state


def manager_panel(lang):
    from menu import choose

    def tr(zh, en):
        return localized(lang, zh, en)

    def launch(*flags):
        # 复用命令行安装、授权和进程管理流程。UI 语言不覆盖管理机器人保存的语言。
        return subprocess.run(["bash", str(Path(__file__).with_name("setup.sh")), *flags],
                              env=dict(os.environ, UI_LANG=lang), check=False).returncode == 0

    title = tr("Telegram 管理机器人", "Telegram manager")
    while True:
        state = manager_state()
        info = tr(*STATUS[state]) + "  ·  " + tr("仅管理员私聊 /menu", "Admin DM only · /menu")
        options = []
        if state == "unbound":
            options.append(("bind", tr("绑定并后台启动", "Bind and start in background")))
        elif state == "stopped":
            options.extend([("start", tr("沿用配置后台启动", "Start with saved settings")),
                            ("bind", tr("修改绑定并后台启动", "Reconfigure and start"))])
        options.extend([("refresh", tr("刷新状态", "Refresh status")),
                        ("logs", tr("查看最近 30 行日志", "Show last 30 log lines"))])
        if state == "running":
            info += "\n" + tr("修改绑定前请先停止管理机器人。", "Stop the manager before reconfiguring it.")
            options.extend([("restart", tr("重启管理机器人", "Restart manager")),
                            ("stop", tr("停止管理机器人", "Stop manager"))])
        options.append(("back", tr("返回控制台", "Back to control panel")))
        index = choose(title, info, [label for _, label in options], lang)
        if index < 0 or options[index][0] == "back":
            return
        action, label = options[index]
        if action == "refresh":
            continue
        if action == "logs":
            log = CONFIG.with_suffix(".log")
            if log.is_file() and not log.is_symlink():
                with log.open(encoding="utf-8", errors="replace") as handle:
                    for line in deque(handle, 30):
                        print("".join(c for c in line if c.isprintable()))
            else:
                print(tr("暂无后台日志。", "No background log yet."))
        elif action == "bind":
            choice = choose(tr("管理菜单语言", "Manager language"),
                            tr("请准备专用机器人 Token 和个人数字 ID。绑定不会开机。",
                               "Have a dedicated bot token and your user ID ready. No GPU will start."),
                            ["中文", "English", "中文 + English"], lang)
            if choice < 0:
                continue
            launch("--manager-setup", "--background", "--telegram-lang", LANGUAGES[choice])
        elif action == "start":
            launch("--manager", "--background")
        elif action in ("stop", "restart"):
            confirmed = choose(label, tr("手机管理菜单会中断，GPU 和聊天机器人不受影响。",
                                         "This interrupts the menu only. GPUs and chat bots stay running."),
                               [tr("取消", "Cancel"), tr("确认", "Confirm")], lang)
            if confirmed != 1:
                continue
            if launch("--manager-stop") and action == "restart" and manager_state() == "stopped":
                launch("--manager", "--background")
        input(tr("按回车返回管理菜单 ", "Press Enter to return to the manager menu "))


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--setup", action="store_true")
    mode.add_argument("--status", action="store_true")
    mode.add_argument("--stop", action="store_true")
    mode.add_argument("--panel", action="store_true")
    mode.add_argument("--summary", action="store_true")
    mode.add_argument("--login", action="store_true")
    parser.add_argument("--background", action="store_true")
    parser.add_argument("--ready-fd", type=int, help=argparse.SUPPRESS)
    parser.add_argument("--lang", choices=("zh", "en"), default="zh")
    parser.add_argument("--telegram-lang", choices=LANGUAGES)
    args = parser.parse_args()
    os.umask(0o077)
    if args.summary:
        return print(localized(args.lang, *STATUS[manager_state()]))
    if args.panel:
        return manager_panel(args.lang)
    if args.login:
        if CONFIG.is_file() and not CONFIG.is_symlink() and not (CONFIG.stat().st_mode & 0o077):
            try:
                apply_runtime_network(json.loads(CONFIG.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                pass
        from colab_cli.common import state

        return check_google_login(Colab(state), args.lang)
    CONFIG.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if args.background and args.ready_fd is None:
        return launch_background()
    with CONFIG.with_suffix(".lock").open("a") as lock:
        if args.status or args.stop:
            outcome = control_manager(lock, args.stop)
            print({
                "stopped": "管理机器人未运行 / Manager is not running.",
                "busy": "管理进程正在启动或为旧版，请查看原终端 / Manager starting or running an older version.",
                "running": "管理机器人正在运行 / Manager is running.",
                "ended": "管理机器人已停止，未关闭 GPU / Manager stopped. GPU unchanged.",
                "stopping": "正在等待当前操作结束，请稍后查看状态 / Stopping after the current operation. Check status later.",
            }[outcome])
            return
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("管理机器人已在运行 / Manager already running.") from None
        config = config_for(args)
        apply_runtime_network(config)
        api = Telegram(config["token"])
        me = api("getMe")
        if api("getWebhookInfo").get("url"):
            raise SystemExit("请使用未绑定 Webhook 的独立机器人 / Use a dedicated bot without a webhook.")
        from colab_cli.common import state

        backend = Colab(state)
        print("正在检查 Colab 登录… / Checking Colab sign-in…", flush=True)
        check_google_login(backend, args.lang)
        if args.setup:
            save_config(config)
        manager = Manager(api, me["id"], config, backend)
        if args.background:
            # 先检查轮询冲突，已有 Webhook 或其他客户端时不返回成功。
            api("getUpdates", timeout=0, limit=1, allowed_updates=["message", "callback_query"])
            print(f"@{me['username']} · 私聊发送 /start / Send /start in DM.", flush=True)
            detach()
        fd = listen_for_stop()
        try:
            print(f"@{me['username']} · 管理菜单已启动，私聊发送 /start / Manager ready. Send /start in DM.", flush=True)
            if args.background:
                os.write(args.ready_fd, b"1")
                os.close(args.ready_fd)
            poll(manager)
        finally:
            os.close(fd)
            CONFIG.with_suffix(".fifo").unlink(missing_ok=True)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except TelegramError as error:
        sys.exit(f"Telegram ({error}) 请检查令牌、网络和是否有其他进程在使用此机器人。"
                 " Check the token, network and conflicting bot processes.")
    except Exception as error:  # noqa: BLE001
        sys.exit(f"管理器启动失败 / Manager failed ({type(error).__name__}). "
                 "请检查 VPS 登录与配置 / Check VPS sign-in and configuration.")
