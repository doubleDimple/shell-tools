#!/usr/bin/env bash
# 用 Colab 上的模型修改当前目录里的项目。
# 用法:
#   cd 你的项目 && bash code.sh
#   cd 你的项目 && bash code.sh 某个文件
#   bash code.sh --tunnel          只打开端口，留给别的编辑器
#   bash code.sh --model 标签      临时换模型
set -euo pipefail

DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
# shellcheck disable=SC1091
source "$DIR/lib.sh"

MODE=""
TUNNEL_ONLY=0
PASS=()
while [[ $# -gt 0 ]]; do
    case "$1" in
        --tunnel) TUNNEL_ONLY=1; shift ;;
        --model) MODE="$2"; shift 2 ;;
        --) shift; PASS+=("$@"); break ;;
        *) PASS+=("$1"); shift ;;
    esac
done

if [[ ! -f "$CONFIG_FILE" ]]; then
    err "还没有配置。机器已经开着就运行 init.sh，否则运行 setup.sh"
    exit 1
fi
# shellcheck disable=SC1090
source "$CONFIG_FILE"
MODE=${MODE:-$CODE_MODEL}
AIDER="${CONFIG_DIR}/.venv/bin/aider"
PORT=11434
TUNNEL_PID=""

cleanup() {
    if [[ -n "$TUNNEL_PID" ]]; then
        kill "$TUNNEL_PID" >/dev/null 2>&1 || true
        wait "$TUNNEL_PID" 2>/dev/null || true
    fi
}
trap cleanup EXIT

ollama_up() {
    curl -sf --max-time 2 "http://127.0.0.1:${PORT}/api/version" >/dev/null
}

if pgrep -f "colab_cli.cli ssh --proxy-mode -s ${SESSION} --colab-internal-mode interactive" >/dev/null 2>&1 \
    || pgrep -f "bin/colab ssh -s ${SESSION}" >/dev/null 2>&1; then
    err "Colab 同时只允许一条 SSH。你已经开着 colab ssh -s ${SESSION}。"
    err "先在那个窗口里退出，再运行本脚本。本脚本会占用那条 SSH。"
    exit 1
fi

setup_proxy
need_colab

if ! "$COLAB_BIN" sessions 2>/dev/null | grep -q "^\[${SESSION}\]"; then
    err "没有正在运行的会话 ${SESSION}。重新执行 setup.sh"
    exit 1
fi

if [[ "$TUNNEL_ONLY" == 0 && ! -x "$AIDER" ]]; then
    err "没有找到 aider。机器还开着就运行 init.sh，否则运行 setup.sh"
    exit 1
fi

if ! ollama_up; then
    info "把 Colab 上的模型转到本机 127.0.0.1:${PORT}"
    ssh -N -L "${PORT}:127.0.0.1:${PORT}" \
        -o StrictHostKeyChecking=no \
        -o UserKnownHostsFile=/dev/null \
        -o ServerAliveInterval=30 \
        -o ExitOnForwardFailure=yes \
        -o ConnectTimeout=40 \
        -o "ProxyCommand=env http_proxy=${http_proxy} https_proxy=${https_proxy} HTTP_PROXY=${HTTP_PROXY} HTTPS_PROXY=${HTTPS_PROXY} ALL_PROXY=${ALL_PROXY} all_proxy=${all_proxy} ${COLAB_BIN} ssh --proxy-mode -s ${SESSION} -i ${HOME}/.ssh/id_ed25519" \
        -i "${HOME}/.ssh/id_ed25519" \
        root@"${SESSION}" >/tmp/google-colab-tunnel.log 2>&1 &
    TUNNEL_PID=$!
    ready=0
    for _ in $(seq 1 40); do
        if ollama_up; then
            ready=1
            break
        fi
        if ! kill -0 "$TUNNEL_PID" >/dev/null 2>&1; then
            err "隧道没有建立。日志："
            cat /tmp/google-colab-tunnel.log >&2 || true
            exit 1
        fi
        sleep 1
    done
    if [[ "$ready" != 1 ]]; then
        err "模型端口没有起来。日志："
        cat /tmp/google-colab-tunnel.log >&2 || true
        exit 1
    fi
fi

if [[ "$TUNNEL_ONLY" == 1 ]]; then
    ok "模型已经转到 http://127.0.0.1:${PORT}/v1"
    echo "模型名: ${MODE}"
    echo "这个窗口不要关。关掉就会断开。"
    if [[ -n "$TUNNEL_PID" ]]; then
        wait "$TUNNEL_PID"
    else
        warn "11434 上已经有一个服务，本脚本没有另开隧道。"
        read -r -p "按回车关闭提示并退出..."
    fi
    exit 0
fi

no_git=()
if ! git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    no_git=(--no-git)
fi

info "用 ${MODE} 编辑当前目录。上下文 ${CTX}，一次只加正在改的文件。"
export OLLAMA_API_BASE="http://127.0.0.1:${PORT}"
set +u
exec "$AIDER" \
    --model "ollama_chat/${MODE}" \
    --no-auto-commits \
    --no-dirty-commits \
    --no-show-model-warnings \
    --map-tokens 512 \
    --edit-format diff \
    ${no_git[@]+"${no_git[@]}"} \
    ${PASS[@]+"${PASS[@]}"}
