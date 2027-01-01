#!/usr/bin/env python3
# 在 Colab 虚拟机上跑，调用本机 Ollama。
# Telegram 填了 token 就能私聊。群问答要显式指定 TG_CHAT_GROUP_IDS。
# 微信走企业微信智能机器人的出站长连接。
# 个人微信没有这种官方接口，这个脚本不登录个人微信。
import asyncio
import http.client
import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid

WECOM_URL = "wss://openws.work.weixin.qq.com"
OLLAMA_URL = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")
MODEL = os.environ.get("OLLAMA_MODEL", "").strip()
TG_TOKEN = os.environ.get("TG_BOT_TOKEN", "").strip()
TG_LANG = os.environ.get("TG_LANG", "zh").strip().lower()
WECOM_ID = os.environ.get("WECOM_BOT_ID", "").strip()
WECOM_SECRET = os.environ.get("WECOM_BOT_SECRET", "").strip()
HISTORY_TURNS = 8
TG_LIMIT = 4000
WECOM_LIMIT = 8000

SYSTEM = (
    "你是用户自己的助手，跑在用户自己的电脑外的 GPU 上。"
    "用中文简洁回答。不要提议把这台机器开放给别人。"
)
TG_SYSTEM = (
    "你是用户自己的助手，运行在远程 GPU 上。除非用户另有要求，请用提问的语言简洁回答。"
    "不要提议把这台机器开放给别人。"
)

history = {}
seen = []
busy = None


def log(text):
    print(time.strftime("%H:%M:%S"), text, flush=True)


def tg_text(zh, en):
    from telegram_roles import localized

    return localized(TG_LANG, zh, en)


def allowed_set(name):
    raw = os.environ.get(name, "")
    return {item.strip() for item in raw.split(",") if item.strip()}


TG_ALLOWED = allowed_set("TG_ALLOWED_IDS")
TG_CHAT_GROUPS = allowed_set("TG_CHAT_GROUP_IDS")
WECOM_ALLOWED = allowed_set("WECOM_ALLOWED_IDS")


def remember(key, role, content):
    items = history.setdefault(key, [])
    items.append({"role": role, "content": content})
    extra = len(items) - HISTORY_TURNS * 2
    if extra > 0:
        del items[:extra]


def clear_history(key):
    history.pop(key, None)


def http_json(url, payload, timeout):
    data = json.dumps(payload).encode()
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode())


def ask_model(key, user_text):
    telegram = key is None or key.startswith("tg:")
    messages = [{"role": "system", "content": TG_SYSTEM if telegram else SYSTEM}]
    if key is not None:
        messages.extend(history.get(key, []))
    messages.append({"role": "user", "content": user_text})
    body = {
        "model": MODEL,
        "messages": messages,
        "stream": False,
        "think": False,
    }
    result = http_json(OLLAMA_URL + "/api/chat", body, 180)
    answer = ((result.get("message") or {}).get("content") or "").strip()
    if not answer:
        answer = tg_text("模型没有返回文字。", "The model returned no text.") if telegram else "模型没有返回文字。"
    if key is not None:
        remember(key, "user", user_text)
        remember(key, "assistant", answer)
    return answer


def command(text):
    lowered = text.strip().lower()
    if lowered in {"/new", "/reset", "/clear", "新对话", "清空"}:
        return "new"
    if lowered in {"/id", "/whoami"}:
        return "id"
    return ""


def clip(text, limit):
    text = text.strip()
    if len(text) <= limit:
        return text
    return text[: limit - 20].rstrip() + "\n\n…后面截断了"


def chunks(text, limit):
    text = text.strip() or tg_text("模型没有返回文字。", "The model returned no text.")
    while text:
        yield text[:limit]
        text = text[limit:]


async def reply_for(key, user_text):
    global busy
    if key is not None and command(user_text) == "new":
        clear_history(key)
        return tg_text("已经清空这次对话。", "Conversation cleared.") if key.startswith("tg:") else "已经清空这次对话。"
    if busy is None:
        busy = asyncio.Lock()
    async with busy:
        return await asyncio.to_thread(ask_model, key, user_text)


def tg_api(method, payload):
    url = f"https://api.telegram.org/bot{TG_TOKEN}/{method}"
    return http_json(url, payload, 60)


def tg_send(chat_id, text, reply=None):
    options = {}
    if reply:
        options["reply_parameters"] = {"message_id": reply["message_id"]}
        if reply.get("is_topic_message") and reply.get("message_thread_id"):
            options["message_thread_id"] = reply["message_thread_id"]
    for part in chunks(text, TG_LIMIT):
        tg_api("sendMessage", {"chat_id": chat_id, "text": part, **options})


async def telegram_message(message, bot):
    chat = message.get("chat") or {}
    user = message.get("from") or {}
    user_id = str(user.get("id") or "")
    text = message.get("text") or ""
    if not user_id or not text.strip() or user.get("is_bot") or message.get("sender_chat"):
        return
    if TG_ALLOWED and user_id not in TG_ALLOWED:
        return
    chat_id = chat.get("id")
    in_group = chat.get("type") in ("group", "supergroup")
    if in_group:
        if not bot:
            return
        if user_id in TG_ALLOWED and text.strip().lower() == f"/id@{bot['username'].lower()}":
            await asyncio.to_thread(tg_send, user["id"], tg_text(f"Telegram 群 ID  {chat_id}", f"Telegram group ID  {chat_id}"))
            return
        if str(chat_id) not in TG_CHAT_GROUPS:
            return
        from telegram_roles import group_question

        reply = message.get("reply_to_message") or {}
        text = group_question(
            text,
            ((e["type"], e["offset"], e["length"]) for e in message.get("entities") or ()),
            bot["username"],
            reply_to_bot=bool(
                reply.get("text")
                and (reply.get("chat") or {}).get("id") == chat_id
                and (reply.get("from") or {}).get("id") == bot["id"]
            ),
        )
        if text is None:
            return
        if not text or text.startswith(("/", "!")):
            hint = tg_text(
                f"请发送 /ask@{bot['username']} 你的问题。",
                f"Send /ask@{bot['username']} followed by your question.",
            )
            await asyncio.to_thread(tg_send, chat_id, hint, message)
            return
    elif chat.get("type") == "private" and chat_id == user["id"]:
        if command(text) == "id":
            await asyncio.to_thread(tg_send, chat_id, tg_text(f"你的 Telegram ID 是 {user_id}。", f"Your Telegram ID is {user_id}."))
            return
    else:
        return
    try:
        # 群消息永远单次问答，不读取或保存私聊历史。
        answer = await reply_for(None if in_group else "tg:" + user_id, text.strip())
    except (OSError, http.client.HTTPException, ValueError, TypeError):
        log("Telegram 生成失败，请检查 Ollama。")
        answer = tg_text(
            "模型这次没有生成成功。看一下虚拟机上的 Ollama 是否还在。",
            "The model could not answer. Check whether Ollama is running on the VM.",
        )
    if answer:
        await asyncio.to_thread(tg_send, chat_id, answer, message if in_group else None)
        log(f"Telegram 已回复 {user_id}")


async def telegram_loop():
    if not TG_TOKEN:
        return
    offset = 0
    bot = None
    log("Telegram 长轮询已开始")
    if TG_ALLOWED:
        log("Telegram 只回复 TG_ALLOWED_IDS 里的人")
    else:
        log("Telegram 未设置白名单，私聊都会调用模型")
    if TG_CHAT_GROUPS:
        from telegram_roles import normalize_ids

        try:
            normalize_ids(os.environ["TG_CHAT_GROUP_IDS"], groups=True)
        except ValueError:
            sys.exit("TG_CHAT_GROUP_IDS 只接受负数群 ID，多个 ID 用英文逗号分隔。")
        log(f"Telegram 已配置 {len(TG_CHAT_GROUPS)} 个问答群，用 /ask@机器人用户名 提问")
    else:
        log("群问答未开启。普通聊天请设置 TG_CHAT_GROUP_IDS，Hermes 请使用 --telegram-setup。")
    while True:
        try:
            if not bot and (TG_CHAT_GROUPS or TG_ALLOWED):
                bot = (await asyncio.to_thread(tg_api, "getMe", {}))["result"]
            data = await asyncio.to_thread(
                tg_api,
                "getUpdates",
                {"timeout": 50, "offset": offset, "allowed_updates": ["message"]},
            )
        except (OSError, http.client.HTTPException, KeyError, ValueError, TypeError) as exc:
            # HTTP 错误可能带有含 token 的请求地址。
            log(f"Telegram 拉消息失败 ({type(exc).__name__}, HTTP {getattr(exc, 'code', '—')})")
            await asyncio.sleep(5)
            continue
        for update in data.get("result") or []:
            offset = max(offset, int(update["update_id"]) + 1)
            try:
                await telegram_message(update.get("message") or {}, bot)
            except Exception as exc:  # noqa: BLE001
                # 群内禁言、话题关闭等错误不能中断其他会话的长轮询。
                log(f"Telegram 回复失败，检查发言权限和话题状态 ({type(exc).__name__})")


def wecom_userid(body):
    sender = body.get("from") or {}
    return str(sender.get("userid") or "")


def wecom_text(body):
    if body.get("msgtype") != "text":
        return ""
    return str((body.get("text") or {}).get("content") or "").strip()


async def wecom_send(ws, send_lock, frame, body, cmd):
    req_id = ((frame.get("headers") or {}).get("req_id")) or ""
    payload = {
        "cmd": cmd,
        "headers": {"req_id": req_id},
        "body": body,
    }
    async with send_lock:
        await ws.send(json.dumps(payload, ensure_ascii=False))


async def wecom_notice(ws, send_lock, frame, text):
    await wecom_send(
        ws,
        send_lock,
        frame,
        {"msgtype": "markdown", "markdown": {"content": text}},
        "aibot_respond_msg",
    )


async def wecom_reply(ws, send_lock, frame, text):
    stream_id = "s" + uuid.uuid4().hex[:16]
    await wecom_send(
        ws,
        send_lock,
        frame,
        {
            "msgtype": "stream",
            "stream": {"id": stream_id, "finish": False, "content": "正在生成…"},
        },
        "aibot_respond_msg",
    )
    await wecom_send(
        ws,
        send_lock,
        frame,
        {
            "msgtype": "stream",
            "stream": {
                "id": stream_id,
                "finish": True,
                "content": clip(text, WECOM_LIMIT),
            },
        },
        "aibot_respond_msg",
    )


async def wecom_on_text(ws, send_lock, frame, body):
    msgid = str(body.get("msgid") or "")
    if msgid and msgid in seen:
        return
    if msgid:
        seen.append(msgid)
        del seen[:-500]
    if body.get("chattype") == "group":
        return
    user_id = wecom_userid(body)
    text = wecom_text(body)
    if not user_id or not text:
        return
    if user_id not in WECOM_ALLOWED:
        log(f"企业微信未授权 {user_id}")
        if not WECOM_ALLOWED:
            await wecom_notice(
                ws,
                send_lock,
                frame,
                f"这台机器只回复白名单里的人。你的企业微信 userid 是 {user_id}。",
            )
        return
    if command(text) == "id":
        await wecom_notice(ws, send_lock, frame, f"你的企业微信 userid 是 {user_id}。")
        return
    try:
        answer = await reply_for("wx:" + user_id, text)
    except Exception as exc:
        log(f"企业微信生成失败: {exc}")
        answer = "模型这次没有生成成功。看一下虚拟机上的 Ollama 是否还在。"
    if answer:
        await wecom_reply(ws, send_lock, frame, answer)
        log(f"企业微信已回复 {user_id}")


async def wecom_on_enter(ws, send_lock, frame, body):
    if body.get("chattype") == "group":
        return
    user_id = wecom_userid(body)
    if not user_id:
        return
    if user_id in WECOM_ALLOWED:
        text = "可以直接发消息。发送「新对话」会清空上下文。"
    elif not WECOM_ALLOWED:
        text = f"这台机器只回复白名单里的人。你的企业微信 userid 是 {user_id}。"
    else:
        log(f"企业微信未授权 {user_id}")
        return
    await wecom_send(
        ws,
        send_lock,
        frame,
        {"msgtype": "text", "text": {"content": text}},
        "aibot_respond_welcome_msg",
    )


async def wecom_loop():
    if not (WECOM_ID and WECOM_SECRET):
        return
    import websockets

    delay = 1
    log("企业微信长连接准备连接")
    if not WECOM_ALLOWED:
        log("WECOM_ALLOWED_IDS 还是空的。陌生人只会收到自己的 userid，不会调用模型。")
    while True:
        try:
            async with websockets.connect(WECOM_URL, open_timeout=20) as ws:
                send_lock = asyncio.Lock()
                req_id = uuid.uuid4().hex
                async with send_lock:
                    await ws.send(json.dumps({
                        "cmd": "aibot_subscribe",
                        "headers": {"req_id": req_id},
                        "body": {"bot_id": WECOM_ID, "secret": WECOM_SECRET},
                    }))
                raw = await asyncio.wait_for(ws.recv(), 20)
                ack = json.loads(raw)
                if ack.get("errcode") not in (0, None):
                    raise RuntimeError(ack.get("errmsg") or "企业微信订阅失败")
                log("企业微信已连上")
                delay = 1

                async def heartbeat():
                    while True:
                        await asyncio.sleep(30)
                        async with send_lock:
                            await ws.send(json.dumps({
                                "cmd": "ping",
                                "headers": {"req_id": uuid.uuid4().hex},
                            }))

                beat = asyncio.create_task(heartbeat())
                try:
                    async for raw in ws:
                        frame = json.loads(raw)
                        cmd = frame.get("cmd")
                        body = frame.get("body") or {}
                        if cmd == "aibot_msg_callback":
                            asyncio.create_task(wecom_on_text(ws, send_lock, frame, body))
                        elif cmd == "aibot_event_callback":
                            event = body.get("event") or {}
                            if event.get("eventtype") == "enter_chat":
                                asyncio.create_task(wecom_on_enter(ws, send_lock, frame, body))
                finally:
                    beat.cancel()
        except Exception as exc:
            log(f"企业微信断开: {exc}，{delay} 秒后重连")
            await asyncio.sleep(delay)
            delay = min(delay * 2, 30)


def require_model():
    if MODEL:
        return
    print("没有 OLLAMA_MODEL。先跑完模型安装，或在配置里写上模型名。", file=sys.stderr)
    sys.exit(1)


async def main():
    require_model()
    if not TG_TOKEN and not (WECOM_ID and WECOM_SECRET):
        print("没有配置 Telegram 或企业微信。先填写 /root/colab-bot.env。", file=sys.stderr)
        sys.exit(1)
    log(f"模型 {MODEL}")
    await asyncio.gather(telegram_loop(), wecom_loop())


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        log("已停止")
