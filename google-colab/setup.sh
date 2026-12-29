#!/usr/bin/env bash
# 一键准备 Colab GPU：开机会话、安装环境、按菜单下载开源模型，并装好本地改代码的工具。
# 会话大约 24 小时会被回收，之后重新运行本脚本即可。
#
# 用法:
#   bash setup.sh
#   bash setup.sh --gpu T4 --model qwen3:14b
#   bash setup.sh --gpu T4 --all
#   bash setup.sh --gpu A100 --high-mem --model llama3.1:70b
set -euo pipefail

ensure_proxy() {
    if nc -z -G 1 127.0.0.1 7897 >/dev/null 2>&1; then
        export http_proxy=http://127.0.0.1:7897 https_proxy=http://127.0.0.1:7897
        export HTTP_PROXY=http://127.0.0.1:7897 HTTPS_PROXY=http://127.0.0.1:7897
        export ALL_PROXY=socks5h://127.0.0.1:7897 all_proxy=socks5h://127.0.0.1:7897
    elif nc -z -G 1 127.0.0.1 10809 >/dev/null 2>&1; then
        export http_proxy=http://127.0.0.1:10809 https_proxy=http://127.0.0.1:10809
        export HTTP_PROXY=http://127.0.0.1:10809 HTTPS_PROXY=http://127.0.0.1:10809
        export ALL_PROXY=socks5h://127.0.0.1:10808 all_proxy=socks5h://127.0.0.1:10808
    fi
    export no_proxy="127.0.0.1,localhost,::1" NO_PROXY="127.0.0.1,localhost,::1"
}

SRC=${BASH_SOURCE[0]}
DIR=$(cd "$(dirname "$SRC")" 2>/dev/null && pwd || true)
if [[ -z "$DIR" || ! -f "$DIR/lib.sh" ]]; then
    ensure_proxy
    DIR="${HOME}/.config/google-colab/src"
    mkdir -p "$DIR"
    BASE="https://raw.githubusercontent.com/doubleDimple/shell-tools/master/google-colab"
    for f in lib.sh setup.sh remote-init.sh code.sh README.md; do
        curl -fsSL -o "$DIR/$f" "$BASE/$f"
    done
    chmod 755 "$DIR/setup.sh" "$DIR/code.sh" "$DIR/remote-init.sh"
    exec bash "$DIR/setup.sh" "$@"
fi
# shellcheck disable=SC1091
source "$DIR/lib.sh"

# tag|最低显存GB|说明。显存不够的项不会出现在菜单里，仍可用 --model 强制指定。
CATALOG=(
    "qwen3:14b|16|Qwen3 14B Q4，中文和代码，T4 上最合适"
    "qwen2.5-coder:14b|16|Qwen2.5 Coder 14B，写代码"
    "qwen3.5:9b|16|Qwen3.5 9B，上下文更长"
    "qwen3:8b|16|Qwen3 8B，更快"
    "qwen3:4b|16|Qwen3 4B，小而快"
    "qwen2.5-coder:7b|16|Qwen2.5 Coder 7B"
    "qwen2.5:14b|16|Qwen2.5 14B"
    "llama3.1:8b|16|Llama 3.1 8B"
    "gemma4:12b|16|Gemma 4 12B"
    "gemma2:9b|16|Gemma 2 9B"
    "phi4:latest|16|Phi-4 14B"
    "deepseek-r1:14b|16|DeepSeek R1 蒸馏 14B，偏推理"
    "deepseek-r1:8b|16|DeepSeek R1 蒸馏 8B"
    "mistral:7b|16|Mistral 7B"
    "gemma4:26b|24|Gemma 4 26B MoE，16GB 放不下"
    "gpt-oss:20b|24|gpt-oss 20B，T4 没有 FP4 硬件，不适合"
    "qwen3:32b|40|Qwen3 32B Q4，约 20GB，要 A100 或更大"
    "llama3.1:70b|80|Llama 3.1 70B Q4，要 80GB 以上"
)

GPU="T4"
GPU_SET=0
HIGH_MEM=0
MODEL_ARG=""
INSTALL_ALL=0

usage() {
    cat <<EOF
用法: bash setup.sh [--gpu T4|L4|A100|G4|H100] [--high-mem] [--model 标签] [--all]

不带参数时会在终端里选择显卡和模型。
--model 可以写多个，用逗号分隔，例如 qwen3:14b,qwen2.5-coder:14b
--all 安装当前显卡放得下的全部推荐模型。
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --gpu) GPU="$2"; GPU_SET=1; shift 2 ;;
        --high-mem) HIGH_MEM=1; shift ;;
        --model) MODEL_ARG="$2"; shift 2 ;;
        --all) INSTALL_ALL=1; shift ;;
        -h|--help) usage; exit 0 ;;
        *) err "未知参数: $1"; usage; exit 1 ;;
    esac
done

GPU=$(printf '%s' "$GPU" | tr '[:lower:]' '[:upper:]')
VRAM=$(gpu_vram "$GPU")
if [[ "$VRAM" == 0 ]]; then
    err "不支持的 GPU: $GPU（可选 T4 L4 A100 G4 H100）"
    exit 1
fi
if [[ "$GPU" == "A100" && "$HIGH_MEM" == 1 ]]; then
    VRAM=80
fi

visible_tags=()
visible_desc=()
refresh_visible() {
    visible_tags=()
    visible_desc=()
    local item tag need desc
    for item in "${CATALOG[@]}"; do
        IFS='|' read -r tag need desc <<<"$item"
        if (( need <= VRAM )); then
            visible_tags+=("$tag")
            visible_desc+=("$desc")
        fi
    done
}

choose_gpu() {
    echo "=== Colab GPU ==="
    echo "后面的数字是每小时扣掉的计算单元。空闲也扣。Google 会改价，以 colab usage 为准。"
    echo "  1) T4     16GB     1.32 单元/小时"
    echo "  2) L4     24GB     2.73 单元/小时"
    echo "  3) A100   40GB     9.59 单元/小时，高内存 80GB 为 13.10"
    echo "  4) G4     96GB    12.35 单元/小时"
    echo "  5) H100   80GB    约 18 单元/小时"
    echo "  0) 退出"
    echo "T4、L4、A100、G4 是 2026-12 的实测。H100 只有 2026-07 的约 18，之后没有新的数。"
    local choice
    choice=$(ask "选显卡" "1")
    case "$choice" in
        0|q|Q|quit|exit) exit 0 ;;
        1|T4|t4) GPU=T4 ;;
        2|L4|l4) GPU=L4 ;;
        3|A100|a100) GPU=A100 ;;
        4|G4|g4) GPU=G4 ;;
        5|H100|h100) GPU=H100 ;;
        *) err "没有这个选项: $choice"; exit 1 ;;
    esac
    VRAM=$(gpu_vram "$GPU")
    if [[ "$GPU" == "A100" ]] && ask_yn "A100 要高内存 80GB 吗？约 13.10 单元/小时，否则 9.59" "n"; then
        HIGH_MEM=1
        VRAM=80
    fi
}

choose_models() {
    refresh_visible
    echo
    echo "=== 开源模型（当前 ${GPU} ${VRAM}GB 放得下的）==="
    local i
    for i in "${!visible_tags[@]}"; do
        printf '  %2d) %-22s %s\n' "$((i + 1))" "${visible_tags[$i]}" "${visible_desc[$i]}"
    done
    echo "   a) 安装上面全部"
    echo "   c) 自己填 Ollama 标签（任何开源模型，多个用逗号或空格）"
    echo "   0) 退出"
    local choice
    choice=$(ask "选择，多个编号用逗号或空格" "1")
    if [[ "$choice" == "0" || "$choice" == "q" || "$choice" == "Q" ]]; then
        exit 0
    fi
    parse_model_choice "$choice"
}

valid_tag() {
    [[ "$1" =~ ^[A-Za-z0-9][A-Za-z0-9_.:/-]*$ ]]
}

parse_model_choice() {
    local raw="$1" token tag
    CHOSEN=()
    raw=${raw//,/ }
    if [[ "$raw" == "a" || "$raw" == "all" || "$raw" == "A" ]]; then
        CHOSEN=("${visible_tags[@]}")
        return
    fi
    if [[ "$raw" == "c" || "$raw" == "custom" || "$raw" == "C" ]]; then
        raw=$(ask "Ollama 标签，例如 qwen3:14b，多个用逗号或空格")
        raw=${raw//,/ }
    fi
    for token in $raw; do
        if [[ "$token" =~ ^[0-9]+$ ]]; then
            if (( token < 1 || token > ${#visible_tags[@]} )); then
                err "编号超出范围: $token"
                exit 1
            fi
            CHOSEN+=("${visible_tags[$((token - 1))]}")
        else
            if ! valid_tag "$token"; then
                err "模型标签不合法: $token"
                exit 1
            fi
            known=0
            for tag in "${visible_tags[@]}"; do
                if [[ "$tag" == "$token" ]]; then
                    known=1
                    break
                fi
            done
            if [[ "$known" == 0 ]]; then
                warn "自定义模型 $token 不在当前显卡的推荐列表里，显存不够时会下载失败或加载失败"
            fi
            CHOSEN+=("$token")
        fi
    done
    if [[ ${#CHOSEN[@]} -eq 0 ]]; then
        err "没有选择模型"
        exit 1
    fi
}

ensure_key() {
    local key="${HOME}/.ssh/id_ed25519"
    if [[ ! -f "$key" ]]; then
        info "生成 ${key}（colab ssh 默认只认 ed25519）"
        mkdir -p "${HOME}/.ssh"
        chmod 700 "${HOME}/.ssh"
        ssh-keygen -t ed25519 -f "$key" -N "" -C "${USER}@google-colab"
    fi
}

find_python() {
    local c
    for c in python3.12 python3.11 python3.13 python3.10 python3; do
        if command -v "$c" >/dev/null 2>&1; then
            echo "$c"
            return
        fi
    done
    return 1
}

install_aider() {
    local py venv="${CONFIG_DIR}/.venv"
    py=$(find_python) || { err "本机没有 python3，装不了 aider"; exit 1; }
    if [[ ! -x "${venv}/bin/aider" ]]; then
        info "安装 aider（用本地项目改代码）"
        "$py" -m venv "$venv"
        "$venv/bin/pip" install -U pip aider-chat
    else
        ok "aider 已安装"
    fi
}

sync_launcher() {
    mkdir -p "$CONFIG_DIR" "${HOME}/.local/bin"
    cp "$DIR/lib.sh" "$DIR/code.sh" "$DIR/remote-init.sh" "$DIR/setup.sh" "$CONFIG_DIR/"
    cat >"${HOME}/.local/bin/colab-code" <<EOF
#!/bin/bash
exec bash "${CONFIG_DIR}/code.sh" "\$@"
EOF
    chmod 755 "${HOME}/.local/bin/colab-code" "$CONFIG_DIR"/*.sh
}

CTX=8192
if (( VRAM >= 40 )); then
    CTX=16384
fi

if [[ -t 0 && -z "$MODEL_ARG" && "$INSTALL_ALL" == 0 ]]; then
    if [[ "$GPU_SET" == 0 ]]; then
        choose_gpu
    fi
    CTX=8192
    if (( VRAM >= 40 )); then
        CTX=16384
    fi
    choose_models
elif [[ "$INSTALL_ALL" == 1 ]]; then
    refresh_visible
    CHOSEN=("${visible_tags[@]}")
else
    refresh_visible
    parse_model_choice "${MODEL_ARG:-1}"
fi

SESSION=$(session_name_for "$GPU")
info "显卡 ${GPU}（${VRAM}GB），会话 ${SESSION}，上下文 ${CTX}"
info "模型: ${CHOSEN[*]}"

setup_proxy
ensure_colab
ensure_key
mkdir -p "$CONFIG_DIR"

sessions=$("$COLAB_BIN" sessions 2>&1 || true)
if printf '%s\n' "$sessions" | grep -q "^\[${SESSION}\]"; then
    ok "复用已有会话"
    printf '%s\n' "$sessions" | grep "^\[${SESSION}\]" || true
else
    info "新建 ${GPU} 会话"
    new_args=(new -s "$SESSION" --gpu "$GPU")
    if [[ "$HIGH_MEM" == 1 ]]; then
        new_args+=(--high-mem)
    fi
    "$COLAB_BIN" "${new_args[@]}"
fi

ENV_LOCAL=$(mktemp)
{
    printf 'MODELS=%q\n' "${CHOSEN[*]}"
    printf 'CTX=%q\n' "$CTX"
} >"$ENV_LOCAL"

info "上传初始化脚本"
"$COLAB_BIN" upload -s "$SESSION" "$ENV_LOCAL" /tmp/google-colab.env
"$COLAB_BIN" upload -s "$SESSION" "$DIR/remote-init.sh" /tmp/remote-init.sh
rm -f "$ENV_LOCAL"

info "在机器上安装环境并下载模型。模型大约几 GB 到几十 GB。"
printf '%s\n' '!bash /tmp/remote-init.sh' | "$COLAB_BIN" exec -s "$SESSION" --timeout 0

RESULT=$(mktemp)
"$COLAB_BIN" download -s "$SESSION" /tmp/google-colab-result.env "$RESULT" >/dev/null
# shellcheck disable=SC1090
source "$RESULT"
rm -f "$RESULT"

install_aider
sync_launcher

cat >"$CONFIG_FILE" <<EOF
SESSION=$(printf '%q' "$SESSION")
GPU=$(printf '%q' "$GPU")
VRAM=$(printf '%q' "$VRAM")
CTX=$(printf '%q' "$CTX")
BASE_MODEL=$(printf '%q' "$BASE_MODEL")
CHAT_MODEL=$(printf '%q' "$CHAT_MODEL")
CODE_MODEL=$(printf '%q' "$CODE_MODEL")
EOF

cat <<EOF

$(ok "这台 ${GPU} 已经可以用。")

  登录:   colab ssh -s ${SESSION}
  对话:   进去后执行 chat
  测速:   speedtest
  改本地项目:
          cd 你的项目
          colab-code

编程模型: ${CODE_MODEL}
接口只在虚拟机的 127.0.0.1:11434，colab-code 会把它转到本机。
Colab 同时只允许一条 SSH。开着 colab ssh 时要先退出，再跑 colab-code。
会话大约 24 小时后会被清掉，重新运行:

  bash ${DIR}/setup.sh

EOF
