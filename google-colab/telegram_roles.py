"""Hermes Telegram 插件。只有指定管理员的私聊和已开放群中的定向对话能使用工具。"""

import asyncio
import contextvars
import http.client
import json
import logging
import os
import re
import secrets
import tempfile
import time
import weakref
from datetime import datetime, timedelta, timezone
from pathlib import Path

NAME = "colab-telegram-roles"
LOG = logging.getLogger(NAME)
GROUP_BUTTON = "colab-group:"
HOUR = 3600
DEFAULT_IDLE_MINUTES = 10
GROUP_FOLLOWUP_SECONDS = 180
BEIJING = timezone(timedelta(hours=8))
LANGUAGES = ("zh", "en", "both")

# 只用于已通过发送者和群 ID 校验的 Hermes 会话。不要把昵称、用户输入或引用插入系统提示。
ADMIN_GROUP_PROMPT = (
    "网关已核验本条消息的发送者是此 Colab 机器人的管理员，可以使用 Hermes 工具，仍需遵守工具审批规则。"
    "回答身份或权限问题时请说明这个角色，不要根据昵称、聊天历史或记忆猜测权限、真实姓名或群职务。"
    "群内回复对所有成员可见。请勿披露数字 ID、凭据、私聊或其他群的内容。"
    "除非对方另有要求，请用提问的语言回答。"
)
ADMIN_GROUP_PROMPT_EN = (
    "The gateway verified that this sender administers this Colab bot. Hermes tools are available "
    "subject to their approval rules. State this role when asked about permissions. Do not infer "
    "permissions, real names or group roles from nicknames, history or memory. Everyone in this "
    "group can see the answer. Do not reveal numeric IDs, credentials, DMs or content from other "
    "groups. Answer in the language of the question unless asked otherwise."
)


def localized(lang, zh, en, *, sep="\n"):
    """固定系统消息直接选择译文，不调用模型。"""
    if lang == "both":
        return zh + sep + en
    return en if lang == "en" else zh


def normalize_ids(raw, *, groups=False):
    if not isinstance(raw, str):
        raise TypeError("Invalid Telegram ID list")
    if not raw.strip():
        return ""
    values = [value.strip() for value in raw.split(",")]
    pattern = r"-[1-9][0-9]{0,15}" if groups else r"[1-9][0-9]{0,15}"
    if not all(re.fullmatch(pattern, value) for value in values):
        raise ValueError("Telegram group IDs must be negative" if groups else "Invalid Telegram user ID")
    return ",".join(dict.fromkeys(values))


def validate(admin, users, groups):
    admin = normalize_ids(admin)
    if not admin or "," in admin:
        raise ValueError("Specify one Telegram admin ID")
    users = normalize_ids(users)
    if admin in users.split(","):
        raise ValueError("Remove the admin from the chat-only user list")
    return {"admin": admin, "users": users, "groups": normalize_ids(groups, groups=True)}


def policy_file(root, token):
    bot_id = token.partition(":")[0]
    if not re.fullmatch(r"[1-9][0-9]{0,15}", bot_id):
        raise ValueError("Invalid Telegram bot ID")
    return root / "colab-telegram" / f"{bot_id}.json"


def idle_minutes(policy):
    # 没有设置过间隔时使用默认值。管理员明确关闭后保留 0。
    value = policy.get("idle_minutes", DEFAULT_IDLE_MINUTES)
    return value if type(value) is int and 1 <= value <= 1440 else 0


def uptime_seconds():
    """使用 Colab Linux 虚拟机的开机时钟，不依赖网关、笔记本或本地电脑的启动时间。"""
    try:
        return time.clock_gettime(time.CLOCK_BOOTTIME)
    except (AttributeError, OSError):
        return None


def uptime_message(elapsed, lang="zh"):
    if elapsed is None:
        return localized(lang, "暂时无法读取虚拟机开机时长。", "VM uptime is currently unavailable.")
    start = datetime.now(BEIJING) - timedelta(seconds=elapsed)
    hours, minutes = divmod(int(elapsed // 60), 60)
    zh = [
        f"Colab 已运行 {hours} 小时 {minutes} 分钟",
        f"开机时间 {start:%m-%d %H:%M}（北京时间）",
    ]
    en = [
        f"Colab uptime · {hours}h {minutes}m",
        f"Started {start:%m-%d %H:%M} (Beijing time, UTC+8)",
    ]
    if hours < 24:
        end = start + timedelta(hours=24)
        left_hours, left_minutes = divmod(24 * 60 - int(elapsed // 60), 60)
        zh.append(f"按 Pro+ 24 小时估算，约剩 {left_hours} 小时 {left_minutes} 分钟，至 {end:%m-%d %H:%M}。")
        en.append(f"Pro+ 24-hour estimate · {left_hours}h {left_minutes}m left, until {end:%m-%d %H:%M}.")
    else:
        zh.append("已达到 24 小时参考时长，当前机器仍在线。请及时保存工作。")
        en.append("The VM is still online after 24 hours. Please save your work.")
    zh.append("实际回收时间由 Google 决定，空闲或额度不足时可能提前停止。")
    en.append("Google may reclaim the VM earlier due to inactivity or low compute balance.")
    return localized(lang, "\n".join(zh), "\n".join(en), sep="\n\n")


def ask_ollama(model, question):
    # 单次纯文本请求。不给模型任何工具、历史消息、文件、引用内容或 Hermes 上下文。
    body = json.dumps(
        {
            "model": model,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "You are a text-only assistant with no tools. You cannot run commands or read files. "
                        "Answer briefly in the language of the question unless asked otherwise."
                    ),
                },
                {"role": "user", "content": question},
            ],
            "stream": False,
            "think": False,
            "options": {"num_predict": 768},
        }
    ).encode()
    connection = http.client.HTTPConnection("127.0.0.1", 11434, timeout=90)
    try:
        connection.request("POST", "/api/chat", body, {"Content-Type": "application/json"})
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError("Ollama request failed")
        message = json.loads(response.read()).get("message") or {}
    finally:
        connection.close()
    text = message.get("content")
    if message.get("tool_calls") or not isinstance(text, str) or not text.strip():
        return ""
    return text.strip()[:3600]


def group_address(text, entities, username):
    """只认 Telegram 标注的本机器人用户名或定向命令，返回入口和去掉该入口的正文。"""
    # 两种入口都只认 Telegram 标注的实体。按 UTF-16 偏移移除命中的那一处，保留表情和同名正文。
    handle = "@" + username.lower()
    raw = text.encode("utf-16-le")
    for kind, offset, length in entities:
        if kind not in ("bot_command", "mention"):
            continue
        start, end = offset * 2, (offset + length) * 2
        value = raw[start:end].decode("utf-16-le").lower()
        if kind == "bot_command" and start == 0:
            command, _, target = value.partition("@")
            if target == username.lower() and re.fullmatch(r"/[a-z0-9_]{1,32}", command):
                return command, raw[end:].decode("utf-16-le").strip()
            break  # 发给其他机器人的命令，即使参数里还有本机器人用户名也不接管。
        if kind == "mention" and value == handle:
            return "mention", (raw[:start] + raw[end:]).decode("utf-16-le").strip()
    return None, None


def group_question(text, entities, username, *, reply_to_bot=False):
    """普通聊天脚本只处理问答。空字符串表示叫了机器人但没附问题。"""
    address, body = group_address(text, entities, username)
    if address in ("mention", "/ask"):
        return body
    if reply_to_bot and not text.startswith("/"):
        return text.strip()
    return None


def group_role_request(address, question):
    """仅匹配单独询问本人角色的消息，带其他任务的请求仍交给原处理器。"""
    if address == "/whoami":
        return True
    if address not in (None, "mention", "reply", "followup", "/ask", "/task"):
        return False
    return question.rstrip(" ?？。!！").lower() in {
        "/whoami",
        "我是谁",
        "我是管理员吗",
        "我是你的管理员吗",
        "你还记得我是谁吗",
        "我是不是管理员",
        "我是不是你的管理员",
        "who am i",
        "am i the admin",
        "am i an admin",
        "am i your admin",
        "am i the administrator",
    }


def group_thread(message):
    # 普通群中回复的 message_thread_id 可能是被引用的消息 ID，不是论坛话题。
    thread = message.message_thread_id if message.is_topic_message else None
    return thread or (1 if message.chat.is_forum else None)


class Router:
    def __init__(self, policy, path, application, adapter):
        ids = validate(policy["admin"], policy["users"], policy["groups"])
        self.policy = policy
        self.path = path
        self.admin = int(ids["admin"])
        self.users = {int(uid) for uid in ids["users"].split(",") if uid}
        self.groups = {int(gid) for gid in ids["groups"].split(",") if gid}
        self.model = policy["model"]
        self.busy = asyncio.Lock()
        self.pending = {}
        self.admin_until = {}
        self.application = application
        self.adapter = adapter
        self.idle_timer = None
        self.hourly_timer = None
        self.reset_idle()
        self.schedule_hourly()
        LOG.info("Telegram idle timer configured (%d minutes)", idle_minutes(self.policy))

    @property
    def lang(self):
        return self.policy.get("lang", "zh")

    def tr(self, zh, en, *, sep="\n"):
        return localized(self.lang, zh, en, sep=sep)

    async def save_setting(self, message, **changes):
        try:
            self.save_policy(**changes)
        except (OSError, ValueError):
            await message.reply_text(
                self.tr(
                    "设置未保存，请检查网关权限配置。", "Could not save settings. Check the gateway permissions."
                ),
                parse_mode=None,
            )
            return False
        return True

    async def language_command(self, message, bot):
        parts = (message.text or "").strip().lower().split()
        if not parts or parts[0] not in ("/lang", f"/lang@{bot.username.lower()}"):
            return False
        if message.forward_origin or message.via_bot:
            return True
        valid = len(parts) == 2 and parts[1] in LANGUAGES
        if valid and not await self.save_setting(message, lang=parts[1]):
            return True
        if len(parts) > 1 and not valid:
            status = self.tr("语言选项无效，设置未更改。", "Unknown language. Settings are unchanged.")
        elif self.lang == "both":
            status = "系统消息中英同显。\nSystem messages use both Chinese and English."
        else:
            status = self.tr("系统消息使用中文。", "System messages are in English.")
        usage = (
            self.tr(
                "更改会影响本机器人的私聊、所有群和定时提醒。",
                "Changes apply to this bot’s DMs, groups and scheduled reminders.",
            )
            + "\n/lang zh · /lang en · /lang both"
        )
        await message.reply_text(f"{status}\n{usage}", parse_mode=None)
        return True

    def schedule_notice(self, delay, notify):
        # 不让定时器保留本次消息上下文，也不阻止重连时旧网关被释放。
        ref = weakref.ref(self)

        def due():
            router = ref()
            if not router:
                return
            if router.application.running:
                router.application.create_task(notify(router, timer))
            elif timer is router.hourly_timer:
                # PTB 注册插件后才连接 Telegram，恰逢整点时保留下次提醒。
                router.schedule_hourly()
            elif timer is router.idle_timer:
                router.reset_idle()

        timer = asyncio.get_running_loop().call_later(delay, due, context=contextvars.Context())
        return timer

    def schedule_hourly(self):
        if self.hourly_timer is not None:
            self.hourly_timer.cancel()
            self.hourly_timer = None
        elapsed = uptime_seconds()
        if elapsed is not None and self.policy.get("hourly", True) is True:
            # 每次按开机时长对齐下一个整小时，晚绑定、重连和网络延迟都不补发旧提醒。
            self.hourly_timer = self.schedule_notice(HOUR - elapsed % HOUR + 0.25, Router.notify_hourly)

    async def notify_hourly(self, timer):
        from telegram.error import TelegramError

        if timer is not self.hourly_timer or not self.application.running:
            return
        try:
            current = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(current, dict) or current.get("admin") != str(self.admin):
                return
            if current.get("hourly", True) is not True:
                return
            await self.application.bot.send_message(
                chat_id=self.admin,
                text=uptime_message(uptime_seconds(), self.lang)
                + "\n"
                + self.tr("发送 /uptime off 关闭每小时提醒。", "Send /uptime off to stop hourly reminders."),
                parse_mode=None,
            )
        except (OSError, ValueError, TelegramError) as error:
            LOG.warning("Telegram hourly notice failed (%s)", type(error).__name__)
        if self.hourly_timer is timer and self.application.running:
            self.schedule_hourly()

    async def uptime_command(self, message, bot):
        parts = (message.text or "").strip().lower().split()
        if not parts or parts[0] not in ("/uptime", f"/uptime@{bot.username.lower()}"):
            return False
        usage = self.tr(
            "发送 /uptime on 开启每小时提醒，/uptime off 关闭。",
            "Send /uptime on to enable hourly reminders or /uptime off to stop them.",
        )
        if len(parts) == 2 and parts[1] in ("on", "off"):
            if not await self.save_setting(message, hourly=parts[1] == "on"):
                return True
            self.schedule_hourly()
        elif len(parts) > 1:
            await message.reply_text(usage, parse_mode=None)
            return True
        status = (
            self.tr("每小时提醒已开启。", "Hourly reminders are on.")
            if self.hourly_timer is not None
            else self.tr("每小时提醒已关闭。", "Hourly reminders are off.")
        )
        await message.reply_text(
            "\n".join([uptime_message(uptime_seconds(), self.lang), status, usage]), parse_mode=None
        )
        return True

    def reset_idle(self):
        """只在有效互动或本轮提醒结束时计时，无需轮询 Telegram 或调用模型。"""
        if self.idle_timer is not None:
            self.idle_timer.cancel()
            self.idle_timer = None
        if minutes := idle_minutes(self.policy):
            self.idle_timer = self.schedule_notice(minutes * 60, Router.notify_idle)

    async def notify_idle(self, timer):
        from telegram.error import TelegramError

        # 从定时器到协程启动之间可能又有新消息或关闭指令。
        if timer is not self.idle_timer or not self.application.running:
            return
        minutes = idle_minutes(self.policy)
        try:
            current = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(current, dict) or current.get("admin") != str(self.admin):
                return
            if idle_minutes(current) != minutes:
                return
            if not self.busy.locked():
                await self.application.bot.send_message(
                    chat_id=self.admin,
                    text=self.tr(
                        f"Colab 上的 Telegram 网关仍在运行，过去 {minutes} 分钟未收到有效聊天。"
                        "\n发送 /idle off 关闭提醒。",
                        f"The Telegram gateway on Colab is online. No chat activity for {minutes} min."
                        "\nSend /idle off to stop idle reminders.",
                    ),
                    disable_notification=True,
                    parse_mode=None,
                )
                LOG.info("Telegram idle notice sent (%d minutes)", minutes)
        except (OSError, ValueError, TelegramError) as error:
            LOG.warning("Telegram idle notice failed (%s)", type(error).__name__)
        if self.idle_timer is timer and self.application.running:
            self.reset_idle()

    async def idle_command(self, message, bot):
        parts = (message.text or "").strip().lower().split()
        if not parts or parts[0] not in ("/idle", f"/idle@{bot.username.lower()}"):
            return False
        usage = self.tr(
            "发送 /idle 10 开启每 10 分钟的空闲提醒，/idle off 关闭。",
            "Send /idle 10 for a reminder every 10 idle minutes or /idle off to stop them.",
        )
        off = self.tr("空闲提醒已关闭。", "Idle reminders are off.")
        if len(parts) == 1:
            minutes = idle_minutes(self.policy)
            status = (
                self.tr(f"空闲提醒已开启，间隔 {minutes} 分钟。", f"Idle reminders are on every {minutes} min.")
                if minutes
                else off
            )
            await message.reply_text(status + "\n" + usage, parse_mode=None)
            return True
        if len(parts) == 2 and parts[1] == "off":
            minutes = 0
        elif len(parts) == 2 and re.fullmatch(r"[1-9][0-9]{0,3}", parts[1]) and int(parts[1]) <= 1440:
            minutes = int(parts[1])
        else:
            error = self.tr("间隔为 1 到 1440 分钟。", "Choose an interval from 1 to 1440 minutes.")
            await message.reply_text(error + "\n" + usage, parse_mode=None)
            return True
        if not await self.save_setting(message, idle_minutes=minutes):
            return True
        self.reset_idle()
        text = (
            self.tr(
                f"连续 {minutes} 分钟没有有效聊天时，我会静默私聊你一次。"
                f"持续空闲时每 {minutes} 分钟再发一次。收到聊天后重新计时。\n"
                "提醒不能保证 Colab 持续在线。发送 /idle off 关闭。",
                f"I’ll send a silent DM every {minutes} min while idle. Chat activity resets the timer.\n"
                "Reminders cannot guarantee Colab uptime. Send /idle off to stop them.",
            )
            if minutes
            else off
        )
        await message.reply_text(text, parse_mode=None)
        return True

    async def group_settings(self, bot, chat):
        from telegram import InlineKeyboardButton, InlineKeyboardMarkup

        if chat.type not in ("group", "supergroup") or chat.id >= 0:
            return
        enabled = chat.id in self.groups
        # 只有管理员私聊里最新的按钮有效。回调不能自带任意群 ID 或授权名单。
        key = GROUP_BUTTON + secrets.token_hex(12)
        self.pending[chat.id] = key
        label = (
            self.tr("关闭本群问答", "Disable group Q&A", sep=" / ")
            if enabled
            else self.tr("开启本群问答", "Enable group Q&A", sep=" / ")
        )
        title = chat.title or chat.id
        await bot.send_message(
            chat_id=self.admin,
            text=self.tr(
                f"群「{title}」\nTelegram 群 ID  {chat.id}\n"
                f"群问答{'已开启' if enabled else '尚未开启'}。开启后全群成员可提问，会消耗 GPU 时间。\n"
                f"你本人 @{bot.username} 或回复机器人可使用 Hermes，结果群内可见。\n"
                f"只想文字问答时用 /ask@{bot.username} 你好。",
                f"Group · {title}\nTelegram group ID  {chat.id}\n"
                f"Group Q&A is {'on' if enabled else 'off'}. When enabled, all members can ask questions and use GPU time.\n"
                f"Mention @{bot.username} or reply to the bot to use Hermes. Results are visible to the group.\n"
                f"For text only, send /ask@{bot.username} Hello.",
                sep="\n\n",
            ),
            parse_mode=None,
            disable_web_page_preview=True,
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton(label, callback_data=key)]]),
        )

    def save_policy(self, **changes):
        # 不覆盖启动后由 --telegram-setup 重设的管理员或权限。写入成功后才更新运行中的名单。
        path = self.path
        if path.is_symlink() or path.parent.is_symlink():
            raise ValueError("Invalid Telegram settings path")
        policy = {**self.policy, **changes}
        with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
            staged = Path(tmp) / path.name
            staged.write_text(json.dumps(policy) + "\n", encoding="utf-8")
            staged.chmod(0o600)
            if json.loads(path.read_text(encoding="utf-8")) != self.policy:
                raise ValueError("Telegram settings changed")
            os.replace(staged, path)
        self.policy = policy

    async def group_callback(self, callback, bot):
        group_id = next((gid for gid, key in self.pending.items() if key == callback.data), None)
        if group_id is None:
            await callback.answer(
                self.tr(
                    f"按钮已过期，请在群里重发 /id@{bot.username}",
                    f"Button expired. Send /id@{bot.username} in the group again.",
                ),
                show_alert=True,
            )
            return
        enabled = group_id not in self.groups
        groups = self.groups | {group_id} if enabled else self.groups - {group_id}
        try:
            self.save_policy(groups=",".join(map(str, sorted(groups))))
        except (OSError, ValueError):
            await callback.answer(
                self.tr(
                    "保存失败，请用 --telegram-setup 核对权限。",
                    "Could not save. Check access with --telegram-setup.",
                ),
                show_alert=True,
            )
            return
        self.groups = groups
        self.admin_until = {key: end for key, end in self.admin_until.items() if key[0] != group_id}
        del self.pending[group_id]
        await callback.answer(
            self.tr("已开启群问答", "Group Q&A enabled")
            if enabled
            else self.tr("已关闭群问答", "Group Q&A disabled")
        )
        hint = (
            self.tr(
                f"群 {group_id} 已开启问答。你本人可发 /task@{bot.username} 查看 GPU 型号，结果群内可见。",
                f"Q&A enabled for group {group_id}. Try /task@{bot.username} Show the GPU model. Results are public to the group.",
            )
            if enabled
            else self.tr(
                f"群 {group_id} 已关闭问答和管理员群任务。",
                f"Q&A and admin tasks disabled for group {group_id}.",
            )
        )
        change = self.tr(
            f"要更改设置，请在群里发送 /id@{bot.username}。",
            f"To change access, send /id@{bot.username} in the group.",
        )
        await callback.edit_message_text(f"{hint}\n{change}", parse_mode=None)

    async def group_task(self, update, task):
        """只转交管理员自己写的正文。保留原群和话题，隔离引用、附件和私聊上下文。"""
        from gateway.platforms.base import MessageEvent, MessageType

        message = update.message
        thread = group_thread(message)
        source = self.adapter.build_source(
            chat_id=str(message.chat.id),
            chat_type="group",
            user_id=str(message.from_user.id),
            user_name=message.from_user.full_name,
            thread_id=str(thread) if thread else None,
            message_id=str(message.message_id),
        )
        # 与原生 Telegram 适配器共用网关鉴权、会话、工具和审批。不要设置 internal 或 role_authorized。
        await self.adapter.handle_message(
            MessageEvent(
                text=task,
                message_type=MessageType.COMMAND if task.startswith("/") else MessageType.TEXT,
                source=source,
                user_id=source.user_id,
                user_name=source.user_name,
                message_id=str(message.message_id),
                platform_update_id=update.update_id,
                timestamp=message.date,
                reply_expected=True,
                channel_prompt=ADMIN_GROUP_PROMPT_EN if self.lang == "en" else ADMIN_GROUP_PROMPT,
            )
        )

    async def route(self, update, bot):
        """True 只表示允许进入 Hermes 原生处理器，其他更新一律截断。"""
        membership = update.my_chat_member
        if membership:
            if (
                membership.from_user.id == self.admin
                and membership.old_chat_member.status in ("left", "kicked")
                and membership.new_chat_member.status in ("member", "administrator")
            ):
                await self.group_settings(bot, membership.chat)
            return False
        message = update.message
        callback = update.callback_query
        if callback:
            # 确认按钮必须由管理员本人点击。群权限开关仍然只能在管理员私聊中操作。
            chat = getattr(callback.message, "chat", None)
            if not chat or callback.from_user.id != self.admin or callback.from_user.is_bot:
                return False
            private = chat.type == "private" and chat.id == self.admin
            if not private:
                author = getattr(callback.message, "from_user", None)
                if (
                    chat.type not in ("group", "supergroup")
                    or chat.id not in self.groups
                    or not author
                    or author.id != bot.id
                    or callback.message.forward_origin
                    or not isinstance(callback.data, str)
                    or callback.data.startswith(GROUP_BUTTON)
                ):
                    return False
            self.reset_idle()
            if isinstance(callback.data, str) and callback.data.startswith(GROUP_BUTTON):
                await self.group_callback(callback, bot)
                return False
            return True
        if not message:
            return False
        in_group = message.chat.type in ("group", "supergroup")
        if in_group:
            topic = (message.chat.id, group_thread(message))
            # 其他人插话、转发或改为与别人对话都结束免 @ 追问。只在核验后恢复窗口。
            previous = self.admin_until.pop(topic, 0)
        if message.sender_chat or not message.from_user or message.from_user.is_bot:
            return False
        sender, chat = message.from_user.id, message.chat
        if chat.type == "private" and chat.id == sender == self.admin:
            if message.text or message.effective_attachment:
                self.reset_idle()
            return not (
                await self.language_command(message, bot)
                or await self.idle_command(message, bot)
                or await self.uptime_command(message, bot)
            )
        if not message.text:
            return False
        role_request = False
        if in_group:
            if sender == self.admin and (
                message.forward_origin or message.via_bot or message.is_automatic_forward
            ):
                return False
            if sender == self.admin and message.text.strip().lower() == f"/id@{bot.username.lower()}":
                await self.group_settings(bot, chat)
                return False
            if chat.id not in self.groups and sender != self.admin:
                return False
            address, question = group_address(
                message.text,
                ((e.type, e.offset, e.length) for e in message.entities or ()),
                bot.username,
            )
            if address is None:
                # 引用只用来判断回复对象。永远不把被引用的内容交给 Hermes。
                reply = message.reply_to_message
                question = message.text.strip()
                if (
                    not question
                    or question.startswith(("/", "!"))
                    or any(
                        entity.type in ("mention", "text_mention", "bot_command")
                        for entity in message.entities or ()
                    )
                ):
                    return False
                if reply:
                    if not (
                        reply.chat.id == chat.id
                        and reply.from_user
                        and reply.from_user.id == bot.id
                        and not reply.forward_origin
                        and not reply.sender_chat
                    ):
                        return False
                    address = "reply"
                elif sender == self.admin and previous > time.monotonic() and "@" not in question:
                    address = "followup"
                else:
                    return False
            elif address in ("/idle", "/id", "/uptime", "/lang") or (
                sender != self.admin and address not in ("mention", "/ask", "/whoami")
            ):
                return False
            if chat.id not in self.groups:
                await self.group_settings(bot, chat)
                return False
            if sender == self.admin and address in ("mention", "reply", "/task"):
                now = time.monotonic()
                self.admin_until = {key: end for key, end in self.admin_until.items() if end > now}
                self.admin_until[topic] = now + GROUP_FOLLOWUP_SECONDS
            elif address == "followup":
                # 追问本身不延长有效期，避免长期接管群里的普通聊天。
                self.admin_until[topic] = previous
            role_request = group_role_request(address, question)
            admin_task = sender == self.admin and address != "/ask"
            LOG.info(
                "Telegram group route: entry=%s handler=%s",
                address if address in ("mention", "reply", "followup", "/task", "/ask", "/whoami") else "command",
                "role" if role_request else "hermes" if admin_task else "text",
            )
            if not role_request and admin_task:
                if address not in ("mention", "reply", "followup", "/task"):
                    question = f"{address} {question}".rstrip()
                if question:
                    self.reset_idle()
                    try:
                        await self.group_task(update, question)
                    except Exception as error:  # noqa: BLE001
                        LOG.warning("Telegram group task dispatch failed (%s)", type(error).__name__)
                        await bot.send_message(
                            chat_id=self.admin,
                            text=self.tr(
                                "无法确认群任务是否已交给 Hermes。请先检查网关日志和任务状态，避免重复执行。",
                                "Could not confirm delivery to Hermes. Check the gateway log and task status before retrying.",
                            ),
                            parse_mode=None,
                        )
                    return False
        elif chat.type == "private" and chat.id == sender and sender in self.users:
            question = message.text.strip()
        else:
            return False
        self.reset_idle()
        if role_request:
            # 直接按当前消息的发送者作答，不让模型把“没有个人记忆”误当成“没有管理员权限”。
            answer = (
                self.tr(
                    f"你是本机器人的管理员。身份已核验，可在本群 @{bot.username}、直接回复我或用 /task@{bot.username} 执行任务。"
                    "任务结果群内可见。",
                    f"You are the verified bot admin. Mention @{bot.username}, reply to me or use /task@{bot.username} "
                    "to run tasks. Results are visible to the group.",
                )
                if sender == self.admin
                else self.tr(
                    "你在本群可以使用文字问答，没有本机器人的管理和工具权限。",
                    "You have text-only access in this group. Only the bot admin can use tools or change settings.",
                )
            )
        elif not question:
            if not in_group:
                return False
            answer = self.tr(
                f"我在。请发送 /ask@{bot.username} 你的问题，或直接回复这条消息。",
                f"Send /ask@{bot.username} followed by a question, or reply to this message.",
            )
            if sender == self.admin:
                answer += "\n" + self.tr(
                    f"管理员可发 /task@{bot.username} 执行任务，结果群内可见。",
                    f"As admin, use /task@{bot.username} to run tasks. Results are visible to the group.",
                )
        elif question.startswith(("/", "!")):
            answer = self.tr(
                "这里只支持文字问答。只有配置中的管理员可以调用 Hermes 工具。",
                "Text questions only. Only the configured admin can use Hermes tools.",
            )
        elif self.busy.locked():
            answer = self.tr(
                "正在回答其他问题，请稍后重试。", "I’m answering another question. Please try again shortly."
            )
        else:
            async with self.busy:
                try:
                    answer = await asyncio.to_thread(ask_ollama, self.model, question) or self.tr(
                        "这里只支持文字问答。", "Only text answers are available here."
                    )
                except (OSError, http.client.HTTPException, ValueError):
                    answer = self.tr(
                        "模型暂时无法回答，请稍后重试。", "The model is unavailable. Please try again shortly."
                    )
        # 生成期间管理员可能已在私聊中关闭了该群。
        if in_group and chat.id not in self.groups:
            return False
        # 不经过 Hermes 的文件标记、命令解析或 Markdown。回复原消息，保留群话题。
        from telegram.error import BadRequest, Forbidden

        try:
            await message.reply_text(answer, do_quote=True, parse_mode=None, disable_web_page_preview=True)
            self.reset_idle()
        except (BadRequest, Forbidden):
            if not in_group or sender != self.admin:
                raise
            await bot.send_message(
                chat_id=self.admin,
                text=self.tr(
                    f"已收到群 {chat.id} 的提问，但无法回复。请检查机器人发言权限、禁言和话题状态。",
                    f"I received the question in group {chat.id} but could not reply. Check posting permissions and topic status.",
                ),
                parse_mode=None,
            )
        return False


def wire(application, adapter):
    from telegram import Update
    from telegram.ext import ApplicationHandlerStop, TypeHandler

    home = Path(__file__).resolve().parents[2]
    root = home.parent.parent if home.parent.name == "profiles" else home
    path = policy_file(root, adapter.config.token)
    if not path.exists():
        return  # 其他由用户自行管理的 Telegram 账号
    router = Router(json.loads(path.read_text(encoding="utf-8")), path, application, adapter)

    async def handle(update, context):
        try:
            if await router.route(update, context.bot) is True:
                return
        except Exception as error:  # noqa: BLE001
            # PTB 的普通异常不会阻止后续处理器。错误时也必须显式停止分派。
            LOG.warning("Telegram update dropped (%s)", type(error).__name__)
        raise ApplicationHandlerStop

    application.add_handler(TypeHandler(Update, handle, block=True), group=-1000)
    path.with_suffix(".ready").write_text(str(os.getpid()), encoding="ascii")


def register(ctx):
    ctx.register_platform_handler("telegram", wire)
