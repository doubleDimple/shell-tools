#!/usr/bin/env bash
# google-colab 公共函数。由 setup.sh / code.sh source，不要直接执行。

GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
CYAN='\033[0;36m'
NC='\033[0m'

info() { echo -e "${CYAN}[INFO]${NC} $*"; }
ok()   { echo -e "${GREEN}[OK]${NC} $*"; }
warn() { echo -e "${YELLOW}[WARN]${NC} $*"; }
err()  { echo -e "${RED}[ERR]${NC} $*" >&2; }

CONFIG_DIR="${HOME}/.config/google-colab"
CONFIG_FILE="${CONFIG_DIR}/config"
COLAB_BIN="${COLAB:-${HOME}/.local/bin/colab}"

ask() {
    local prompt="$1" default="${2:-}" var
    if [[ -n "$default" ]]; then
        read -r -p "$prompt [$default]: " var
        echo "${var:-$default}"
    else
        while true; do
            read -r -p "$prompt: " var
            if [[ -n "$var" ]]; then
                echo "$var"
                return
            fi
            warn "不能为空，请重新输入"
        done
    fi
}

ask_yn() {
    local prompt="$1" default="${2:-n}" var
    read -r -p "$prompt (y/n) [$default]: " var
    var=${var:-$default}
    [[ "$var" =~ ^[Yy]$ ]]
}

setup_proxy() {
    local http_url socks_url
    if nc -z -G 1 127.0.0.1 7897 >/dev/null 2>&1; then
        http_url="http://127.0.0.1:7897"
        socks_url="socks5h://127.0.0.1:7897"
    elif nc -z -G 1 127.0.0.1 10809 >/dev/null 2>&1; then
        http_url="http://127.0.0.1:10809"
        socks_url="socks5h://127.0.0.1:10808"
    else
        err "本机代理没开。先打开 Clash Verge 或 Furious。"
        exit 1
    fi
    export http_proxy="$http_url" https_proxy="$http_url"
    export HTTP_PROXY="$http_url" HTTPS_PROXY="$http_url"
    export ALL_PROXY="$socks_url" all_proxy="$socks_url"
    export no_proxy="127.0.0.1,localhost,::1"
    export NO_PROXY="127.0.0.1,localhost,::1"
}

need_colab() {
    if [[ ! -x "$COLAB_BIN" ]]; then
        err "找不到 colab：$COLAB_BIN"
        err "先安装 Google Colab CLI 到 ~/.local/bin/colab"
        exit 1
    fi
}

gpu_vram() {
    case "$1" in
        T4) echo 16 ;;
        L4) echo 24 ;;
        A100) echo 40 ;;
        H100) echo 80 ;;
        G4) echo 96 ;;
        *) echo 0 ;;
    esac
}

session_name_for() {
    echo "$1" | tr '[:upper:]' '[:lower:]'
}
