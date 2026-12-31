"""Hermes Telegram 插件。只有指定管理员的私聊可以继续到 Hermes。"""

import asyncio
import http.client
import json
import logging
import os
import re
from pathlib import Path

NAME = "colab-telegram-roles"
LOG = logging.getLogger(NAME)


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


def ask_ollama(model, question):
    # 单次纯文本请求。不给模型任何工具、历史消息、文件、引用内容或 Hermes 上下文。
    body = json.dumps(
        {
            "model": model,
            "messages": [
                {
                    "role": "system",
                    "content": "你是纯文本问答助手。没有工具，不能执行命令或读取文件。请简洁回答。",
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
        return "这里只支持文字问答。"
    return text.strip()[:3600]


def group_question(message, username):
    # PTB 按 Telegram 的 UTF-16 偏移解析真实的 @mention，避免名字前缀、引用和正文误触发。
    handle = "@" + username.lower()
    for entity in message.entities or ():
        value = message.parse_entity(entity)
        if entity.type == "bot_command" and entity.offset == 0 and value.lower() == "/ask" + handle:
            return message.text[len(value) :].strip()
        if entity.type == "mention" and value.lower() == handle:
            return message.text.replace(value, "", 1).strip()
    return ""


class Router:
    def __init__(self, policy):
        ids = validate(policy["admin"], policy["users"], policy["groups"])
        self.admin = int(ids["admin"])
        self.users = {int(uid) for uid in ids["users"].split(",") if uid}
        self.groups = {int(gid) for gid in ids["groups"].split(",") if gid}
        self.model = policy["model"]
        self.busy = asyncio.Lock()

    async def route(self, update, bot):
        """True 只表示允许进入 Hermes 原生处理器，其他更新一律截断。"""
        message = update.message
        callback = update.callback_query
        if callback:
            # 管理员私聊中的原生确认按钮。群组和内联模式按钮永不放行。
            chat = getattr(callback.message, "chat", None)
            return bool(
                chat
                and chat.type == "private"
                and chat.id == self.admin
                and callback.from_user.id == self.admin
                and not callback.from_user.is_bot
            )
        if not message or message.sender_chat or not message.from_user or message.from_user.is_bot:
            return False
        sender, chat = message.from_user.id, message.chat
        if chat.type == "private" and chat.id == sender == self.admin:
            return True
        if not message.text:
            return False
        if chat.type in ("group", "supergroup"):
            if sender == self.admin and message.text.strip().lower() == f"/id@{bot.username.lower()}":
                # 在未启用的群里也能取 ID，结果只发给管理员本人。
                await bot.send_message(chat_id=self.admin, text=f"Telegram 群 ID  {chat.id}")
                return False
            if chat.id not in self.groups:
                return False
            question = group_question(message, bot.username)
        elif chat.type == "private" and chat.id == sender and sender in self.users:
            question = message.text.strip()
        else:
            return False
        if not question:
            return False
        if question.startswith(("/", "!")):
            answer = "这里只支持文字问答，系统操作请由管理员私聊机器人。"
        elif self.busy.locked():
            answer = "正在回答其他问题，请稍后重试。"
        else:
            async with self.busy:
                try:
                    answer = await asyncio.to_thread(ask_ollama, self.model, question)
                except (OSError, http.client.HTTPException, ValueError):
                    answer = "模型暂时无法回答，请稍后重试。"
        # 不经过 Hermes 的文件标记、命令解析或 Markdown。回复原消息，保留群话题。
        await message.reply_text(answer, do_quote=True, parse_mode=None, disable_web_page_preview=True)
        return False


def wire(application, adapter):
    from telegram import Update
    from telegram.ext import ApplicationHandlerStop, TypeHandler

    home = Path(__file__).resolve().parents[2]
    root = home.parent.parent if home.parent.name == "profiles" else home
    path = policy_file(root, adapter.config.token)
    if not path.exists():
        return  # 其他由用户自行管理的 Telegram 账号
    router = Router(json.loads(path.read_text(encoding="utf-8")))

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
