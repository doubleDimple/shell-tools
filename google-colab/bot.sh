#!/usr/bin/env bash
# 在 Colab 虚拟机里运行。企业微信走这里。只转发消息，不执行命令。
# Telegram 上的智能体走 hermes.sh，装在这台 GPU 上，用这台机器的模型。
#   bash <(curl -fsSL https://raw.githubusercontent.com/doubleDimple/shell-tools/master/google-colab/bot.sh)
# 个人微信没有官方的出站接口。这里的微信是企业微信智能机器人长连接。
set -euo pipefail

ENV_FILE=/root/colab-bot.env
LOG=/var/log/colab-bot.log
PID_FILE=/var/run/colab-bot.pid
RAW=https://raw.githubusercontent.com/doubleDimple/shell-tools/master/google-colab

if ! curl -sf --max-time 2 http://127.0.0.1:11434/api/version >/dev/null; then
    echo "这台机器上的 Ollama 没在 127.0.0.1:11434 听。先完成模型安装，再在 colab ssh 里运行本脚本。" >&2
    exit 1
fi

if [[ ! -f "$ENV_FILE" ]]; then
    cat >"$ENV_FILE" <<'EOF'
# Telegram 只填 TG_BOT_TOKEN 就能私聊。TG_ALLOWED_IDS 留空则谁私聊都回复。
# TG_CHAT_GROUP_IDS 填允许 /ask@机器人用户名 的群 ID。TG_ALLOWED_IDS 非空时也限制群内提问者。
# 企业微信必须填 BotID 和 Secret。WECOM_ALLOWED_IDS 留空时只回 userid，不调用模型。
# 多个 ID 用英文逗号分隔。不要把这个文件提交到仓库。
OLLAMA_MODEL=
TG_BOT_TOKEN=
# Telegram 固定回复可选 zh、en 或 both。
TG_LANG=zh
TG_ALLOWED_IDS=
TG_CHAT_GROUP_IDS=
WECOM_BOT_ID=
WECOM_BOT_SECRET=
WECOM_ALLOWED_IDS=
EOF
    chmod 600 "$ENV_FILE"
    echo "已写好 ${ENV_FILE}。填上 token 和机器人凭据后再运行一次。" >&2
    exit 1
fi

set -a
# shellcheck disable=SC1090
source "$ENV_FILE"
set +a

# 分级授权必须由 Hermes 的 Telegram 插件处理，防止旧程序以空白名单接管同一个 bot。
if [[ -n "${TG_BOT_TOKEN:-}" ]]; then
    bot_id=${TG_BOT_TOKEN%%:*}
    if [[ -n "${TG_ADMIN_ID:-}${TG_USER_IDS:-}${TG_GROUP_IDS:-}" ||
          -f "${HERMES_HOME:-$HOME/.hermes}/colab-telegram/${bot_id}.json" ]]; then
        echo "这个机器人使用分级权限。请用 setup.sh --telegram-setup 配置，或用 --telegram 启动。" >&2
        exit 1
    fi
fi

if [[ -z "${OLLAMA_MODEL:-}" && -f /usr/local/bin/chat ]]; then
    OLLAMA_MODEL=$(sed -n 's/^exec ollama run \([^ ]*\).*/\1/p' /usr/local/bin/chat | head -n 1)
    export OLLAMA_MODEL
fi

if ! python3 -c 'import websockets' >/dev/null 2>&1; then
    python3 -m pip install -q websockets
fi

SRC=${BASH_SOURCE[0]:-}
if [[ -n "$SRC" && -f "$(dirname "$SRC")/bot.py" ]]; then
    BOT_PY="$(cd "$(dirname "$SRC")" && pwd)/bot.py"
else
    BOT_DIR="$HOME/.config/google-colab/chat"
    mkdir -p "$BOT_DIR"
    BOT_PY="$BOT_DIR/bot.py"
    curl -fsSL "$RAW/bot.py" -o "$BOT_PY"
    if [[ -n "${TG_BOT_TOKEN:-}" ]]; then
        curl -fsSL "$RAW/telegram_roles.py" -o "$BOT_DIR/telegram_roles.py"
    fi
fi

DAEMON=0
if [[ "${1:-}" == "--daemon" ]]; then
    DAEMON=1
fi

if [[ -n "${TG_BOT_TOKEN:-}" && -f /var/run/hermes-gateway.pid ]] && kill -0 "$(cat /var/run/hermes-gateway.pid)" >/dev/null 2>&1; then
    echo "Hermes 网关正在运行，请先核对 Telegram token，避免同时启动两个机器人。" >&2
    exit 1
fi

if [[ "$DAEMON" == 1 ]]; then
    if [[ -f "$PID_FILE" ]] && kill -0 "$(cat "$PID_FILE")" >/dev/null 2>&1; then
        echo "机器人已在运行，pid $(cat "$PID_FILE")。日志在 $LOG" >&2
        exit 0
    fi
    nohup python3 "$BOT_PY" >>"$LOG" 2>&1 &
    echo $! >"$PID_FILE"
    echo "已在后台启动，pid $(cat "$PID_FILE")。日志: $LOG"
    echo "可以退出这条 SSH。机器回收后机器人会一起停，要重新运行。"
    exit 0
fi

exec python3 "$BOT_PY"
