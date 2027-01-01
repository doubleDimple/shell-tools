"""常驻 VPS 的 Colab 管理菜单。只有预先绑定的个人私聊可操作，独立于 GPU 和 Hermes。"""

import argparse
import fcntl
import getpass
import http.client
import json
import os
import re
import secrets
import sys
import tempfile
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import alloc
from telegram_roles import LANGUAGES, localized, validate

CONFIG = Path.home() / ".config/google-colab/manager.json"
GPU_OPTIONS = (("T4", False), ("T4", True), ("L4", False), ("G4", False),
               ("A100", False), ("A100", True), ("H100", False))
CONFIRM_SECONDS = 90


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
    project = alloc.resolve_project("")
    if args.setup:
        def tr(zh, en):
            return localized(args.lang, zh, en)

        print(tr("用 @BotFather 新建独立的管理机器人，不能与 Hermes 共用令牌。",
                 "Create a dedicated manager bot with @BotFather. Keep its token separate from Hermes."))
        hint = tr("（回车沿用）", " (Enter to keep)") if token else ""
        token = getpass.getpass(f"Bot token{hint} > ").strip() or token
        admin = input(tr("管理员个人数字 ID", "Admin user ID") + f" [{admin}] > ").strip() or admin
        project = input(tr("Google Cloud 项目 ID（开机需要，可先留空）",
                           "Google Cloud project ID (needed for startup, may leave blank)")
                        + f" [{project}] > ").strip() or project
    lang = args.telegram_lang or saved.get("lang", args.lang)
    if lang not in LANGUAGES or not re.fullmatch(r"[1-9][0-9]{0,15}:[A-Za-z0-9_-]+", token):
        raise SystemExit("请检查令牌和语言 / Check the bot token and language.")
    try:
        validate(admin, "", "")
    except (TypeError, ValueError):
        raise SystemExit("请输入一位管理员的个人数字 ID / Enter one numeric Telegram user ID.") from None
    if project and not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9:.-]{0,127}", project):
        raise SystemExit("请核对项目 ID / Check the Google Cloud project ID.")
    return {"admin": int(admin), "token": token, "lang": lang}, project


def save_config(config):
    with tempfile.NamedTemporaryFile(mode="w", dir=CONFIG.parent, delete=False) as tmp:
        json.dump(config, tmp)
    os.replace(tmp.name, CONFIG)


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


class Colab:
    """只使用登录时创建的 CLI 客户端，避免机器列表、用户令牌和启动响应进入 Telegram。"""

    def __init__(self, state, project):
        self.state = state
        self.project = project

    def sessions(self):
        # CLI 的 sync_sessions 会缓存会话名。长期运行时每次都重新匹配服务器和本机记录。
        active = self.state.client.list_assignments()
        names = {s.endpoint: s.name for s in self.state.store.list().values()}
        return [
            Machine(names.get(a.endpoint, "?"), a.endpoint,
                    "CPU" if a.accelerator.value == "NONE" else a.accelerator.value,
                    a.machine_shape.name == "HIGH_RAM")
            for a in active
        ]

    def usage(self):
        info = self.state.client.get_consumption_user_info()
        return info.paid_compute_units_balance, info.consumption_rate_hourly, info.assignments_count

    def start(self, option):
        if option not in GPU_OPTIONS or not self.project:
            raise ValueError("Invalid GPU or project")
        gpu, high = option
        name = gpu.lower()
        if any(m.name == name or m.gpu == gpu for m in self.sessions()):
            return "existing"
        # 只复用开机逻辑。不开 SSH，不下载模型，不接收或执行用户输入的命令。
        status = alloc.create(gpu, name, high, self.project, "en")
        if status:
            return {2: "project", 3: "capacity"}.get(status, "unknown")
        if not any(m.name == name and m.gpu == gpu and (gpu not in ("A100", "T4") or m.high == high)
                   for m in self.sessions()):
            return "unknown"
        return "started"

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

    def tr(self, zh, en):
        return localized(self.lang, zh, en)

    def label(self, zh, en):
        return localized(self.lang, zh, en, sep=" / ")

    def home(self):
        return [
            [(self.label("🟢 选 GPU 开机", "Start GPU"), "gpus")],
            [(self.label("运行中", "Sessions"), "list"), (self.label("算力余额", "Usage"), "usage")],
            [(self.label("🔴 选择关机", "Stop VM"), "stops")],
        ]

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
            self.show(tr("Colab 管理菜单\n请选择操作。", "Colab manager\nChoose an action."))
        elif action == "gpus":
            if not self.colab.project:
                self.show(tr("开机需要 Google Cloud 项目 ID，请在 VPS 重新运行 colab-setup --manager-setup。",
                             "Set a Google Cloud project ID on the VPS with colab-setup --manager-setup."))
                return
            choices = [(gpu + (" High-RAM" if high else ""), "start?", (gpu, high)) for gpu, high in GPU_OPTIONS]
            self.show(tr("选择 GPU。High-RAM 增加系统内存，显存以实际分配为准。",
                         "Choose a GPU. High-RAM increases system RAM. GPU memory varies."),
                      [choices[i:i + 2] for i in range(0, len(choices), 2)] + [back])
        elif action in ("list", "stops"):
            machines = self.colab.sessions()
            if not machines:
                self.show(tr("当前没有运行中的机器。", "No running VMs."))
                return
            labels = [f"{i}. {m.label}" for i, m in enumerate(machines, 1)]
            if action == "list":
                self.show(tr("运行中的会话", "Running sessions") + "\n" + "\n".join(labels))
            else:
                self.show(tr("选择要停止的机器。下一步需确认。", "Choose one VM to stop, then confirm."),
                          [[(label, "stop?", m)] for label, m in zip(labels, machines)] + [back])
        elif action == "usage":
            balance, rate, count = self.colab.usage()
            self.show(tr(f"剩余 {balance:.2f} 个计算单元\n当前每小时消耗 {rate:.2f}\n运行中 {count} 台",
                         f"{balance:.2f} units left\nUsage {rate:.2f}/hr\n{count} active VMs"))
        elif action == "start?":
            gpu, high = value
            label = gpu + (" High-RAM" if high else "")
            self.show(label + "\n" + tr("开机后持续消耗算力，仅开机，不安装模型。90 秒内确认。",
                                         "Billing starts on allocation. No model is installed. Confirm within 90 seconds."),
                      [[(self.label("确认开机", "Confirm start"), "start", value), cancel]], confirm=True)
        elif action == "stop?":
            self.show(value.label + "\n" + tr("关机会清空虚拟机磁盘，未备份的文件将丢失。90 秒内确认。",
                                               "Stopping erases the VM disk. Unsaved data will be lost. Confirm within 90 seconds."),
                      [[(self.label("确认关机", "Confirm stop"), "stop", value), cancel]], confirm=True)
        elif action == "start":
            self.show(tr("正在申请机器，可能需要几分钟。", "Requesting a VM. This can take a few minutes."), [])
            result = self.colab.start(value)
            if result == "started":
                name = value[0].lower()
                self.show(tr(f"已开机 · {name}\n在 VPS 另开终端配置聊天机器人，请使用另一枚令牌。",
                             f"VM ready · {name}\nUse a separate VPS terminal and a different token for the chat bot.")
                          + f"\ncolab-setup --session {name} --telegram-setup --foreground --drive --telegram-lang {self.lang}")
            elif result == "existing":
                self.show(tr("同名或同型号机器已在运行，未重复开机。", "Name or GPU already running. No new VM requested."))
            elif result == "capacity":
                self.show(tr("暂时未分配到 GPU。请先查会话再重试。", "GPU unavailable. Check sessions before retrying."))
            elif result == "project":
                self.show(tr("请检查项目 ID 和 Colab API 是否已启用。", "Check your project ID and Colab API access."))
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


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--setup", action="store_true")
    parser.add_argument("--lang", choices=("zh", "en"), default="zh")
    parser.add_argument("--telegram-lang", choices=LANGUAGES)
    args = parser.parse_args()
    os.umask(0o077)
    CONFIG.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with CONFIG.with_suffix(".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("管理机器人已在运行 / Manager already running.") from None
        config, project = config_for(args)
        api = Telegram(config["token"])
        me = api("getMe")
        if api("getWebhookInfo").get("url"):
            raise SystemExit("请使用未绑定 Webhook 的独立机器人 / Use a dedicated bot without a webhook.")
        from colab_cli.common import state

        backend = Colab(state, project)
        print("检查 Google 登录 / Checking Google sign-in…", flush=True)
        backend.sessions()
        if args.setup:
            if project:
                alloc.save_project(project)
            save_config(config)
        print(f"@{me['username']} · 管理菜单已启动，私聊发送 /start / Manager ready. Send /start in DM.", flush=True)
        poll(Manager(api, me["id"], config, backend))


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
