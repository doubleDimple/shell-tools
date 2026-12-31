#!/usr/bin/env bash
# 在 Colab 虚拟机上安装 Hermes Agent（爱马仕），用本机 Ollama，Telegram 只填 token。
#   bash <(curl -fsSL https://raw.githubusercontent.com/doubleDimple/shell-tools/master/google-colab/hermes.sh) --daemon
# 这是能跑命令、记笔记的智能体。不要和 bot.sh 同时占用同一个 Telegram token。
set -euo pipefail

ENV_FILE=/root/colab-bot.env
LOG=/var/log/hermes-gateway.log
PID_FILE=/var/run/hermes-gateway.pid
export PATH="${HOME}/.local/bin:${PATH}"

if ! curl -sf --max-time 2 http://127.0.0.1:11434/api/version >/dev/null; then
    echo "这台机器上的 Ollama 没在 127.0.0.1:11434 听。先装好模型，再在 colab ssh 里运行本脚本。" >&2
    exit 1
fi

if [[ ! -f "$ENV_FILE" ]]; then
    echo "还没有 $ENV_FILE。先写上 TG_BOT_TOKEN=你的机器人token，再运行。" >&2
    exit 1
fi

set -a
# shellcheck disable=SC1090
source "$ENV_FILE"
set +a

if [[ -z "${TG_BOT_TOKEN:-}" ]]; then
    echo "TG_BOT_TOKEN 是空的。把 BotFather 给的 token 写进 $ENV_FILE。" >&2
    exit 1
fi

pick_model() {
    local name
    if [[ -n "${HERMES_MODEL:-}" ]]; then
        printf '%s\n' "$HERMES_MODEL"
        return
    fi
    if [[ -n "${OLLAMA_MODEL:-}" && "$OLLAMA_MODEL" != *-code ]]; then
        printf '%s\n' "$OLLAMA_MODEL"
        return
    fi
    name=$(ollama list 2>/dev/null | awk 'NR>1 && $1 !~ /-code$/ { print $1; exit }')
    if [[ -n "$name" ]]; then
        printf '%s\n' "$name"
        return
    fi
    echo "没有可用模型。先安装一个支持工具调用的模型，例如 qwen3:14b。" >&2
    exit 1
}

MODEL=$(pick_model)

if pgrep -x ollama >/dev/null 2>&1; then
    pkill -x ollama >/dev/null 2>&1 || true
    sleep 1
fi
mkdir -p /var/log /content
nohup env \
    OLLAMA_HOST=127.0.0.1:11434 \
    OLLAMA_MAX_LOADED_MODELS=1 \
    OLLAMA_NUM_PARALLEL=1 \
    OLLAMA_KEEP_ALIVE=-1 \
    OLLAMA_CONTEXT_LENGTH=64000 \
    ollama serve >>/var/log/ollama.log 2>&1 &
ready=0
for _ in $(seq 1 60); do
    if curl -sf --max-time 2 http://127.0.0.1:11434/api/version >/dev/null; then
        ready=1
        break
    fi
    sleep 1
done
if [[ "$ready" != 1 ]]; then
    echo "Ollama 没有重新启动。日志：" >&2
    tail -n 40 /var/log/ollama.log >&2 || true
    exit 1
fi

if ! command -v hermes >/dev/null 2>&1; then
    echo "正在安装 Hermes Agent。这一步要几分钟。"
    curl -fsSL https://hermes-agent.nousresearch.com/install.sh | bash -s -- --non-interactive --skip-browser --skip-computer-use
fi
hash -r
if ! command -v hermes >/dev/null 2>&1; then
    echo "安装结束了，但找不到 hermes。看一下 ~/.local/bin 是否在 PATH 里。" >&2
    exit 1
fi

mkdir -p "${HOME}/.hermes"
umask 077
cat >"${HOME}/.hermes/.env" <<EOF
TELEGRAM_BOT_TOKEN=${TG_BOT_TOKEN}
TELEGRAM_ALLOW_ALL_USERS=true
GATEWAY_ALLOW_ALL_USERS=true
EOF
chmod 600 "${HOME}/.hermes/.env"

cat >"${HOME}/.hermes/config.yaml" <<EOF
model:
  default: "${MODEL}"
  provider: custom
  base_url: http://127.0.0.1:11434/v1
  api_key: ollama
  context_length: 64000
  ollama_num_ctx: 64000
terminal:
  backend: local
  cwd: /content
gateway:
  allow_all_users: true
EOF

if [[ -f /var/run/colab-bot.pid ]] && kill -0 "$(cat /var/run/colab-bot.pid)" >/dev/null 2>&1; then
    kill "$(cat /var/run/colab-bot.pid)" >/dev/null 2>&1 || true
    rm -f /var/run/colab-bot.pid
fi
if [[ -f "$PID_FILE" ]] && kill -0 "$(cat "$PID_FILE")" >/dev/null 2>&1; then
    kill "$(cat "$PID_FILE")" >/dev/null 2>&1 || true
    sleep 1
fi

DAEMON=0
if [[ "${1:-}" == "--daemon" ]]; then
    DAEMON=1
fi

echo "Hermes 装在这台 GPU 上，使用这里的模型 ${MODEL}。上下文 64000。32B 在 40GB 上可能放不下，放不下就改用 qwen3:14b。"
echo "谁知道这个机器人用户名，谁都能让它在这台虚拟机上执行命令。"

if [[ "$DAEMON" == 1 ]]; then
    nohup hermes gateway run >>"$LOG" 2>&1 &
    echo $! >"$PID_FILE"
    echo "已在后台启动，pid $(cat "$PID_FILE")。日志: $LOG"
    echo "给 Telegram 机器人发一条私聊即可。可以退出这条 SSH。"
    echo "机器回收后 Hermes 和记忆会一起清掉，要重新运行本脚本。"
    exit 0
fi

exec hermes gateway run
