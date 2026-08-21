#!/usr/bin/env bash
# 一键 SSH 免密登录配置：生成密钥、拷贝公钥、写入 ~/.ssh/config
# 支持直连与跳板机（ProxyJump）
set -euo pipefail

GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
CYAN='\033[0;36m'
NC='\033[0m'

info()  { echo -e "${CYAN}[INFO]${NC} $*"; }
ok()    { echo -e "${GREEN}[OK]${NC} $*"; }
warn()  { echo -e "${YELLOW}[WARN]${NC} $*"; }
err()   { echo -e "${RED}[ERR]${NC} $*" >&2; }

need_cmd() {
    if ! command -v "$1" >/dev/null 2>&1; then
        err "缺少命令: $1"
        exit 1
    fi
}

# 判断 Host 别名是否已存在于 ssh config（精确匹配行首 Host <name>）
host_exists() {
    local name="$1" file="$2"
    [[ -f "$file" ]] || return 1
    grep -Eq "^[[:space:]]*Host[[:space:]]+${name}([[:space:]]|$)" "$file"
}

# 交互读取，空值用默认；必填项不允许为空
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

echo "=== 一键 SSH 配置 ==="
echo

need_cmd ssh
need_cmd ssh-keygen
need_cmd ssh-copy-id

SSH_DIR="${HOME}/.ssh"
KEY_FILE="${SSH_DIR}/id_ed25519"
PUB_FILE="${KEY_FILE}.pub"
CONFIG="${SSH_DIR}/config"

mkdir -p "$SSH_DIR"
chmod 700 "$SSH_DIR"

if [[ ! -f "$KEY_FILE" ]]; then
    info "未找到 ${KEY_FILE}，正在生成 ed25519 密钥（无密码短语）..."
    ssh-keygen -t ed25519 -f "$KEY_FILE" -N "" -C "vps-$(hostname -s 2>/dev/null || hostname)"
    ok "密钥已生成: $KEY_FILE"
else
    ok "已存在密钥: $KEY_FILE（跳过生成）"
fi
chmod 600 "$KEY_FILE" 2>/dev/null || true
chmod 644 "$PUB_FILE" 2>/dev/null || true

echo
ALIAS=$(ask "目标别名（以后 ssh 这个名字，例如 vps2）")
TARGET_HOST=$(ask "目标 IP 或域名")
USER_NAME=$(ask "目标用户名" "root")
PORT=$(ask "目标端口" "22")

if ! [[ "$PORT" =~ ^[0-9]+$ ]] || (( PORT < 1 || PORT > 65535 )); then
    err "端口无效: $PORT"
    exit 1
fi

USE_JUMP=false
JUMP_ALIAS=""
JUMP_HOST=""
JUMP_USER=""
JUMP_PORT="22"

if ask_yn "是否通过跳板机？" "n"; then
    USE_JUMP=true
    JUMP_ALIAS=$(ask "跳板机别名（例如 jump）")
    JUMP_HOST=$(ask "跳板机 IP 或域名")
    JUMP_USER=$(ask "跳板机用户名" "root")
    JUMP_PORT=$(ask "跳板机端口" "22")
    if ! [[ "$JUMP_PORT" =~ ^[0-9]+$ ]] || (( JUMP_PORT < 1 || JUMP_PORT > 65535 )); then
        err "跳板机端口无效: $JUMP_PORT"
        exit 1
    fi
fi

# 别名冲突检测
touch "$CONFIG"
chmod 600 "$CONFIG"

if host_exists "$ALIAS" "$CONFIG"; then
    err "别名 Host ${ALIAS} 已存在于 ${CONFIG}"
    echo "请换一个别名，或手动编辑 ${CONFIG} 后重试。"
    exit 1
fi

if $USE_JUMP && [[ "$ALIAS" == "$JUMP_ALIAS" ]]; then
    err "目标别名与跳板机别名不能相同"
    exit 1
fi

echo
info "公钥指纹:"
ssh-keygen -lf "$PUB_FILE" || true
echo

# 拷贝公钥
if $USE_JUMP; then
    # 先确保能登录跳板机
    if ! host_exists "$JUMP_ALIAS" "$CONFIG"; then
        info "正在复制公钥到跳板机 ${JUMP_USER}@${JUMP_HOST}:${JUMP_PORT} ..."
        warn "请输入跳板机密码（若已免密可直接回车）"
        ssh-copy-id -i "$PUB_FILE" -p "$JUMP_PORT" "${JUMP_USER}@${JUMP_HOST}"
    else
        ok "跳板机别名 ${JUMP_ALIAS} 已在 config 中，跳过向跳板机拷贝公钥"
    fi

    info "通过跳板机复制公钥到目标 ${USER_NAME}@${TARGET_HOST}:${PORT} ..."
    warn "若目标仍需密码，请输入目标机器密码"
    # 临时用 ProxyJump 直达目标拷贝公钥（不依赖尚未写完的 config）
    ssh-copy-id -i "$PUB_FILE" \
        -o "ProxyJump=${JUMP_USER}@${JUMP_HOST}:${JUMP_PORT}" \
        -p "$PORT" \
        "${USER_NAME}@${TARGET_HOST}"
else
    info "正在复制公钥到 ${USER_NAME}@${TARGET_HOST}:${PORT} ..."
    warn "请输入目标机器密码（若已免密可直接回车）"
    ssh-copy-id -i "$PUB_FILE" -p "$PORT" "${USER_NAME}@${TARGET_HOST}"
fi

# 写入 config：先写跳板机（若需要且不存在），再写目标（含 ProxyJump）
{
    if $USE_JUMP && ! host_exists "$JUMP_ALIAS" "$CONFIG"; then
        echo
        echo "Host ${JUMP_ALIAS}"
        echo "    HostName ${JUMP_HOST}"
        echo "    User ${JUMP_USER}"
        echo "    Port ${JUMP_PORT}"
        echo "    IdentityFile ${KEY_FILE}"
        echo "    IdentitiesOnly yes"
        echo "    ServerAliveInterval 60"
        echo "    ServerAliveCountMax 3"
    fi

    echo
    echo "Host ${ALIAS}"
    echo "    HostName ${TARGET_HOST}"
    echo "    User ${USER_NAME}"
    echo "    Port ${PORT}"
    echo "    IdentityFile ${KEY_FILE}"
    echo "    IdentitiesOnly yes"
    echo "    ServerAliveInterval 60"
    echo "    ServerAliveCountMax 3"
    if $USE_JUMP; then
        echo "    ProxyJump ${JUMP_ALIAS}"
    fi
} >> "$CONFIG"

echo
ok "配置已写入 ${CONFIG}"
echo
echo "以后可直接执行："
echo -e "  ${GREEN}ssh ${ALIAS}${NC}"
if $USE_JUMP; then
    echo -e "  ${GREEN}ssh ${JUMP_ALIAS}${NC}   # 仅连跳板机"
fi
echo
info "测试连接（BatchMode，失败则检查密钥/防火墙/跳板）:"
echo "  ssh -o BatchMode=yes -o ConnectTimeout=10 ${ALIAS} true && echo OK"
