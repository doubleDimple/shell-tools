"""常驻 VPS 的 Colab 管理菜单。只有预先绑定的个人私聊可操作，独立于 GPU 和 Hermes。"""

import argparse
import fcntl
import getpass
import http.client
import json
import os
import re
import secrets
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from textwrap import dedent

import alloc
import vm_models
from kernel_gateway import kernel_states
from telegram_roles import LANGUAGES, localized, validate

CONFIG = Path.home() / ".config/google-colab/manager.json"
GPU_OPTIONS = (("T4", False), ("T4", True), ("L4", False), ("G4", False),
               ("A100", False), ("A100", True), ("H100", False))
CONFIRM_SECONDS = 90
# 后台启动后，setup.sh 下载的临时目录可能已删除。提前读入本次安装包的脚本。
VM_SCRIPT = Path(vm_models.__file__).read_text(encoding="utf-8")
OLLAMA_INIT = Path(__file__).with_name("remote-init.sh").read_text(encoding="utf-8")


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
    if lang not in LANGUAGES or not re.fullmatch(r"[1-9][0-9]{0,15}:[A-Za-z0-9_-]+", token):
        raise SystemExit("请检查令牌和语言 / Check the bot token and language.")
    try:
        validate(admin, "", "")
    except (TypeError, ValueError):
        raise SystemExit("请输入一位管理员的个人数字 ID / Enter one numeric Telegram user ID.") from None
    return {"admin": int(admin), "token": token, "lang": lang}


def save_config(config):
    with tempfile.NamedTemporaryFile(mode="w", dir=CONFIG.parent, delete=False) as tmp:
        json.dump(config, tmp)
    os.replace(tmp.name, CONFIG)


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
    def label(self):
        name = self.name if re.fullmatch(r"[A-Za-z0-9_.-]{1,40}", self.name) else "?"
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


def model_task(proxy, tag):
    from colab_cli.runtime import ColabRuntime

    # 不接管聊天网关、SSH 或笔记本的内核，也不创建新的 Colab 实例。
    previous = kernel_states(proxy)
    runtime = ColabRuntime(proxy.url, proxy.token)
    owned = False
    try:
        _ = runtime.kernel_client
        if not runtime.kernel_id or runtime.kernel_id in previous:
            return {"status": "busy"}
        owned = True
        prefix = secrets.token_hex(16) + ":"
        limit = vm_models.INSTALL_SECONDS if tag else 30
        outputs = runtime.execute_code(model_cell(tag, prefix, limit), timeout=limit + 30)
        for output in outputs:
            if output.get("output_type") != "stream":
                continue
            for line in output.get("text", "").splitlines():
                if line.startswith(prefix):
                    return json.loads(line[len(prefix):])
        return {"status": "unknown"}
    finally:
        runtime.stop(shutdown_kernel=owned)


class Colab:
    """只使用登录时创建的 CLI 客户端，避免机器列表、用户令牌和启动响应进入 Telegram。"""

    def __init__(self, state):
        state.use_public_api = False
        self.state = state
        self.started_machine = None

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

    def models(self, target, tag=""):
        if not target.supports_models or (tag and tag not in vm_models.MODELS):
            return {"status": "invalid"}
        active = self.state.client.list_assignments()
        for machine, assignment in zip(self._machines(active), active):
            if not target.endpoint or machine != target:
                continue
            proxy = assignment.runtime_proxy_info
            if not proxy.url.startswith("https://") or not proxy.token or proxy.token_expires_in_seconds <= 0:
                return {"status": "unknown"}
            return model_task(proxy, tag)
        return {"status": "changed"}

    def usage(self):
        info = self.state.client.get_consumption_user_info()
        return info.paid_compute_units_balance, info.consumption_rate_hourly, info.assignments_count

    def start(self, option):
        self.started_machine = None
        if option not in GPU_OPTIONS:
            raise ValueError("Invalid GPU")
        try:
            return self._start(option, alloc.allocation_client(self.state.client))
        except TimeoutError:
            return "timeout"

    def _start(self, option, client):
        gpu, high = option
        name = gpu.lower()
        if any(m.name == name or m.gpu == gpu for m in self.sessions(client)):
            return "existing"
        # 只复用开机逻辑。不开 SSH，不下载模型，不接收或执行用户输入的命令。
        status = alloc.create_personal(gpu, name, high, "en", client=client)
        if status == 124:
            return "timeout"
        if status:
            return "capacity" if status == 3 else "unknown"
        for machine in self.sessions(client):
            if machine.name == name and machine.gpu == gpu and (gpu not in ("A100", "T4") or machine.high == high):
                self.started_machine = machine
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


@dataclass
class Installation:
    target: Machine
    tag: str
    started: float
    status: str = ""


class Manager:
    def __init__(self, api, bot_id, config, colab):
        self.api = api
        self.bot_id = bot_id
        self.admin = config["admin"]
        self.lang = config["lang"]
        self.colab = colab
        self.buttons = {}
        self.message_id = None
        self.expires = 0
        self.pending = None
        self.job = None

    def tr(self, zh, en):
        return localized(self.lang, zh, en)

    def label(self, zh, en):
        return localized(self.lang, zh, en, sep=" / ")

    def home(self):
        rows = [
            [(self.label("🟢 选 GPU 开机", "Start GPU"), "gpus")],
            [(self.label("运行中实例", "Sessions"), "list"), (self.label("算力余额", "Usage"), "usage")],
            [(self.label("📦 安装模型", "Install model"), "install-list")],
            [(self.label("🔴 选择关机", "Stop VM"), "stops")],
        ]
        if self.job:
            rows.insert(-1, [(self.label("安装状态", "Install status"), "install-status")])
        return rows

    def model_result(self, status):
        messages = {
            "installed": ("✅ 安装完成，已核对本地模型。", "✅ Installed and verified on the VM."),
            "present": ("已安装，跳过下载。", "Already installed. Download skipped."),
            "changed": ("实例已变化，请重新选择。", "Session changed. Select the VM again."),
            "busy": ("实例正在安装或内核忙，请稍后查看。", "Installer or kernel busy. Check again later."),
            "memory": ("当前显存不足，请选择更小的模型。", "Insufficient VRAM. Choose a smaller model."),
            "timeout": ("等待超时，未重试。请在「运行中实例」核对。", "Timed out. No retry. Check Sessions."),
            "expired": ("请求已过期，请重新选择。", "Request expired. Select the VM again."),
            "service": ("Ollama 未启动，请检查实例。", "Ollama did not start. Check the VM."),
            "connecting": ("暂时连不上这台实例。刚开机时请稍等再刷新。", "VM unavailable. Give a new GPU a moment, then refresh."),
            "invalid": ("请重新选择 GPU 和模型。", "Select the GPU and model again."),
            "failed": ("操作失败，请检查实例的网络、磁盘和 Ollama。", "Check VM networking, disk space and Ollama."),
        }
        return self.tr(*messages.get(status, ("无法确认结果，请刷新「运行中实例」。",
                                              "Result unconfirmed. Refresh Sessions.")))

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
        installed = [tag for tag in info["models"] if vm_models.model_name(tag)]
        summary = ", ".join(installed[:16]) or self.label("无", "None")
        if len(installed) > 16:
            summary += " …"
        text = machine.label + "\n" + self.tr(f"显存 {memory / 1024:.1f} GiB · 可用磁盘 {disk} GiB",
                                            f"VRAM {memory / 1024:.1f} GiB · Free disk {disk} GiB")
        text += "\n" + self.label("已安装", "Installed") + " · " + summary
        if not info["ollama"]:
            text += "\n" + self.tr("首次安装会自动准备 Ollama。", "First install will set up Ollama.")
        if choose:
            tags = [tag for tag in vm_models.choices(memory) if tag not in installed]
            rows = [[(tag, "install?", (machine, tag))] for tag in tags]
            if tags:
                text += "\n\n" + self.tr("按显存筛选，请选择要安装的模型。", "Choose a model that fits this GPU.")
            else:
                text += "\n\n" + self.tr("没有可新增的适配模型。", "No additional models for this GPU.")
        else:
            rows = [[(self.label("📦 安装模型", "Install model"), "choose", (machine, info))],
                    [(self.label("刷新", "Refresh"), "instance", machine),
                     (self.label("关机", "Stop VM"), "stop?", machine)]]
        rows.append([(self.label("返回实例列表", "Sessions"), "list"), (self.label("主菜单", "Menu"), "home")])
        self.show(text, rows)

    def job_text(self, job):
        header = f"{job.target.label} · {job.tag}\n"
        if job.status:
            return header + self.model_result(job.status)
        seconds = int(time.monotonic() - job.started)
        return header + self.tr(f"正在安装，已等待 {seconds} 秒。完成后会私聊通知，可继续使用菜单。",
                                f"Installing · {seconds}s elapsed. Keep using the menu. You’ll get a DM when done.")

    def install_worker(self, job):
        # 后台下载独立于菜单线程，不编辑用户正在操作的菜单或替换其确认按钮。
        try:
            status = self.colab.models(job.target, job.tag).get("status")
            job.status = status if isinstance(status, str) and status else "unknown"
        except TimeoutError:
            job.status = "timeout"
        except Exception:  # noqa: BLE001
            job.status = "unknown"
        try:
            self.api("sendMessage", chat_id=self.admin, text=self.job_text(job) + "\n/menu")
        except TelegramError:
            print("安装通知发送失败 / Check install status in /menu.", flush=True)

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
        elif message.get("text", "").strip().lower() not in ("/start", "/menu", "/help"):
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
            action = self.buttons.get(query.get("data"))
            if not action or message.get("message_id") != self.message_id or time.monotonic() >= self.expires:
                self.api("answerCallbackQuery", callback_query_id=query["id"],
                         text=self.tr("菜单已失效，请发送 /menu。", "Expired. Send /menu."))
                return
            self.api("answerCallbackQuery", callback_query_id=query["id"])
        else:
            self.message_id = None
            action = ["home"]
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

    def render(self, action, value):
        tr = self.tr
        back = [(self.label("返回", "Back"), "home")]
        cancel = (self.label("取消", "Cancel"), "home")
        if action == "home":
            self.show(tr("个人 Colab · 管理菜单\n使用当前 Google 账号的 Colab 额度。",
                         "Personal Colab · Manager\nUses the signed-in account’s Colab allowance."))
        elif action == "gpus":
            choices = [(gpu + (" High-RAM" if high else ""), "start?", (gpu, high)) for gpu, high in GPU_OPTIONS]
            self.show(tr("选择个人 Colab GPU。High-RAM 增加系统内存，显存以实际分配为准。",
                         "Choose a personal Colab GPU. High-RAM increases system RAM. GPU memory varies."),
                      [choices[i:i + 2] for i in range(0, len(choices), 2)] + [back])
        elif action in ("list", "install-list", "stops"):
            machines = self.colab.sessions()
            if not machines:
                self.show(tr("当前没有运行中的机器。", "No running VMs."))
                return
            labels = [f"{i}. {m.label}" for i, m in enumerate(machines, 1)]
            if action == "list":
                rows = [[(label, "instance", m)] for label, m in zip(labels, machines)]
                self.show(tr("点选运行中的实例查看详情。", "Select a running VM for details.") + "\n" + "\n".join(labels),
                          rows + self.home())
            elif action == "install-list":
                rows = [[(label, "models", m)] for label, m in zip(labels, machines) if m.supports_models]
                if rows:
                    self.show(tr("选择安装模型的 GPU 实例。", "Choose a GPU for the model."), rows + [back])
                else:
                    self.show(tr("当前没有可安装模型的 GPU 实例。", "No supported GPU running."))
            else:
                self.show(tr("选择要停止的机器。下一步需确认。", "Choose one VM to stop, then confirm."),
                          [[(label, "stop?", m)] for label, m in zip(labels, machines)] + [back])
        elif action in ("instance", "models"):
            if not value.supports_models:
                self.show(value.label + "\n" + tr("该机型不支持菜单安装模型。", "Model install unavailable on this VM."),
                          [[(self.label("关机", "Stop VM"), "stop?", value)], back])
                return
            self.show(value.label + "\n" + tr("正在读取显存和本地模型…", "Checking VRAM and local models…"), [])
            try:
                info = self.colab.models(value)
            except (OSError, RuntimeError):
                info = {"status": "connecting"}
            self.model_menu(value, info, action == "models")
        elif action == "choose":
            self.model_menu(*value, choose=True)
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
        elif action == "install":
            self.start_install(*value)
        elif action == "install-status":
            self.show(self.job_text(self.job))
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
            self.show(value.label + "\n" + warning + tr("关机会清空虚拟机磁盘，未备份的文件将丢失。90 秒内确认。",
                                                         "Stopping erases the VM disk. Unsaved data will be lost. Confirm within 90 seconds."),
                      [[(self.label("确认关机", "Confirm stop"), "stop", value), cancel]], confirm=True)
        elif action == "start":
            self.show(tr("正在申请 GPU，本次最多等待 90 秒，不自动重试。",
                         "Requesting a GPU. Waiting up to 90 seconds. No automatic retry."), [])
            result = self.colab.start(value)
            if result == "started":
                name = value[0].lower()
                self.show(tr(f"已开机 · {name}\n点下方按钮选模型。另绑聊天机器人时，在 VPS 使用另一枚令牌。",
                             f"VM ready · {name}\nPick a model below. To set up chat on the VPS, use a separate token.")
                          + f"\ncolab-setup --session {name} --telegram-setup --foreground --drive --telegram-lang {self.lang}",
                          [[(self.label(f"📦 为 {name} 安装模型", f"Install model on {name}"), "models",
                             self.colab.started_machine)], back])
            elif result == "existing":
                self.show(tr("同名或同型号机器已在运行，未重复开机。", "Name or GPU already running. No new VM requested."))
            elif result == "timeout":
                self.show(tr("申请超时，未重试。Google 可能已经收到申请，请先点「运行中实例」核对。",
                             "Request timed out. No retry. Check Sessions first because Google may have received it."))
            elif result == "capacity":
                self.show(tr("请先查运行中的会话。若没有目标 GPU，可在 Colab 网页选卡，再用 VPS 控制台连接。",
                             "Check running sessions first. You can also select a GPU in Colab and connect from the VPS.")
                          + "\nhttps://colab.research.google.com/")
            else:
                self.show(tr("未确认开机成功，请先查看运行中的会话。", "Startup unconfirmed. Check running sessions."))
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
    from collections import deque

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
