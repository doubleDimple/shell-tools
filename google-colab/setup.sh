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
    for f in lib.sh setup.sh remote-init.sh code.sh alloc.py README.md; do
        curl -fsSL -o "$DIR/$f" "$BASE/$f"
    done
    chmod 755 "$DIR/setup.sh" "$DIR/code.sh" "$DIR/remote-init.sh" "$DIR/alloc.py"
    exec bash "$DIR/setup.sh" "$@"
fi
# 安装要跑很久。若这时改了正在执行的脚本，bash 会读到半截引号然后报 unexpected EOF。
# 先复制到临时目录再执行，后面的修改不影响这一次。
if [[ -z "${COLAB_SETUP_SNAPSHOT:-}" ]]; then
    snap=$(mktemp -d "${TMPDIR:-/tmp}/google-colab-setup.XXXXXX")
    cp "$DIR/lib.sh" "$DIR/setup.sh" "$DIR/remote-init.sh" "$DIR/code.sh" "$DIR/alloc.py" "$snap/"
    if [[ -f "$DIR/README.md" ]]; then
        cp "$DIR/README.md" "$snap/"
    fi
    chmod 755 "$snap/setup.sh" "$snap/code.sh" "$snap/remote-init.sh" "$snap/alloc.py"
    export COLAB_SETUP_SNAPSHOT=1
    exec bash "$snap/setup.sh" "$@"
fi
# shellcheck disable=SC1091
source "$DIR/lib.sh"

# tag|最低显存GB|中文说明|English。显存不够的项不会出现在菜单里，仍可用 --model 强制指定。
CATALOG=(
    "qwen3:14b|16|Qwen3 14B Q4，中文和代码|Qwen3 14B Q4, Chinese and code"
    "qwen2.5-coder:14b|16|Qwen2.5 Coder 14B，写代码|Qwen2.5 Coder 14B, for writing code"
    "qwen3.5:9b|16|Qwen3.5 9B，上下文更长|Qwen3.5 9B, longer context"
    "qwen3:8b|16|Qwen3 8B，更快|Qwen3 8B, faster"
    "qwen3:4b|16|Qwen3 4B，小而快|Qwen3 4B, small and fast"
    "qwen2.5-coder:7b|16|Qwen2.5 Coder 7B|Qwen2.5 Coder 7B"
    "qwen2.5:14b|16|Qwen2.5 14B|Qwen2.5 14B"
    "llama3.1:8b|16|Llama 3.1 8B|Llama 3.1 8B"
    "gemma4:12b|16|Gemma 4 12B|Gemma 4 12B"
    "gemma2:9b|16|Gemma 2 9B|Gemma 2 9B"
    "phi4:latest|16|Phi-4 14B|Phi-4 14B"
    "deepseek-r1:14b|16|DeepSeek R1 蒸馏 14B，偏推理|DeepSeek R1 distill 14B, reasoning"
    "deepseek-r1:8b|16|DeepSeek R1 蒸馏 8B|DeepSeek R1 distill 8B"
    "mistral:7b|16|Mistral 7B|Mistral 7B"
    "gemma4:26b|24|Gemma 4 26B MoE|Gemma 4 26B MoE"
    "gpt-oss:20b|24|gpt-oss 20B，需要 FP4，这几张卡大多跑不好|gpt-oss 20B, needs FP4 and is a poor fit on these GPUs"
    "qwen3:32b|40|Qwen3 32B Q4，约 20GB|Qwen3 32B Q4, about 20GB"
    "llama3.1:70b|80|Llama 3.1 70B Q4|Llama 3.1 70B Q4"
)

GPU="T4"
GPU_SET=0
HIGH_MEM=0
MODEL_ARG=""
INSTALL_ALL=0
LANG_SET=0

usage() {
    cat <<EOF
用法: bash setup.sh [--lang zh|en] [--gpu T4|L4|A100|G4|H100] [--high-mem] [--model 标签] [--all]
Usage: bash setup.sh [--lang zh|en] [--gpu T4|L4|A100|G4|H100] [--high-mem] [--model tag] [--all]

不带参数时会先选语言，再选显卡和模型。
With no arguments it asks for a language, then a GPU and a model.
--model 可以写多个，用逗号分隔，例如 qwen3:14b,qwen2.5-coder:14b
--model accepts several tags separated by commas.
--all 安装当前显卡放得下的全部模型。
--all installs every model that fits on the selected GPU.
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --gpu) GPU="$2"; GPU_SET=1; shift 2 ;;
        --high-mem) HIGH_MEM=1; shift ;;
        --model) MODEL_ARG="$2"; shift 2 ;;
        --all) INSTALL_ALL=1; shift ;;
        --lang)
            case "$2" in
                en|EN|english|English) UI_LANG=en ;;
                zh|ZH|cn|CN|chinese|Chinese) UI_LANG=zh ;;
                *) err "未知语言 / Unknown language: $2"; usage; exit 1 ;;
            esac
            LANG_SET=1
            shift 2
            ;;
        -h|--help) usage; exit 0 ;;
        *) err "未知参数 / Unknown argument: $1"; usage; exit 1 ;;
    esac
done

GPU=$(printf '%s' "$GPU" | tr '[:lower:]' '[:upper:]')
VRAM=$(gpu_vram "$GPU")
if [[ "$VRAM" == 0 ]]; then
    if [[ "$UI_LANG" == "en" ]]; then
        err "Unsupported GPU: $GPU (choose T4, L4, A100, G4, or H100)"
    else
        err "不支持的 GPU: $GPU（可选 T4 L4 A100 G4 H100）"
    fi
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
    local item tag need desc_zh desc_en desc
    for item in "${CATALOG[@]}"; do
        IFS='|' read -r tag need desc_zh desc_en <<<"$item"
        if (( need <= VRAM )); then
            if [[ "$UI_LANG" == "en" ]]; then
                desc="$desc_en"
            else
                desc="$desc_zh"
            fi
            visible_tags+=("$tag")
            visible_desc+=("$desc")
        fi
    done
}

# 按这张卡来推荐，优先中文和代码，而不是只挑放得下的最大模型。
recommend_tag() {
    case "$GPU" in
        A100) echo "qwen3:32b" ;;
        L4) echo "gemma4:26b" ;;
        G4|H100) echo "llama3.1:70b" ;;
        *) echo "qwen3:14b" ;;
    esac
}

recommend_note() {
    if [[ "$UI_LANG" == "en" ]]; then
        case "$GPU" in
            A100)
                if (( VRAM >= 80 )); then
                    echo "A100 80GB: qwen3:32b is the best pick for Chinese and code, about 20GB. 70B also fits, but 32B is the better coding model."
                else
                    echo "A100 40GB: qwen3:32b is the best pick for Chinese and code, about 20GB. It fits on this GPU."
                fi
                ;;
            L4) echo "L4 24GB: gemma4:26b is the best pick. For Chinese and code, choose qwen3:14b instead." ;;
            G4|H100) echo "${GPU} ${VRAM}GB: llama3.1:70b is the best pick. For Chinese and code, choose qwen3:32b instead." ;;
            *) echo "T4 16GB: qwen3:14b is the best pick for Chinese and code on this GPU." ;;
        esac
    else
        case "$GPU" in
            A100)
                if (( VRAM >= 80 )); then
                    echo "A100 80GB 最推荐 qwen3:32b：中文和代码，大约 20GB。70B 也放得下，但写中文代码仍是 32B 更合适。"
                else
                    echo "A100 40GB 最推荐 qwen3:32b：中文和代码，大约 20GB，这张卡放得下。"
                fi
                ;;
            L4) echo "L4 24GB 最推荐 gemma4:26b。中文和代码仍可以改选 qwen3:14b。" ;;
            G4|H100) echo "${GPU} ${VRAM}GB 最推荐 llama3.1:70b。中文和代码可以改选 qwen3:32b。" ;;
            *) echo "T4 16GB 最推荐 qwen3:14b：中文和代码，这张卡上最合适。" ;;
        esac
    fi
}

show_runtime_status() {
    load_session_lines
    local balance="—" gpus="" line hw count
    balance=$("$COLAB_BIN" usage 2>/dev/null | awk -F': ' '/^Current balance:/ {print $2; exit}')
    balance=${balance%% *}
    [[ -n "$balance" ]] || balance="—"
    count=${#SESS_NAMES[@]}
    if [[ "$count" -gt 0 ]]; then
        for line in "${SESS_LINES[@]}"; do
            hw=$(printf '%s\n' "$line" | sed -n 's/.*Hardware: \([^|]*\).*/\1/p')
            hw=$(printf '%s' "$hw" | awk '{$1=$1; print}')
            [[ -n "$hw" ]] || hw="?"
            if [[ -n "$gpus" ]]; then
                gpus+=", "
            fi
            gpus+="$hw"
        done
    else
        gpus="—"
    fi
    python3 - "$count" "$gpus" "$balance" <<'PY'
import sys
count, gpus, balance = sys.argv[1:4]
rows = [
    f"  已开机器 / VMs       {count}",
    f"  GPU                  {gpus}",
    f"  剩余点数 / Left      {balance}",
]

def dw(text):
    return sum(2 if ord(ch) > 0x2E80 else 1 for ch in text)

inner = max([dw(text) for text in rows] + [42])
green = "\033[1;92m"
cyan = "\033[1;96m"
off = "\033[0m"

def pad(text):
    return text + " " * (inner - dw(text))

bar = "─" * inner
print(f"{green}┌{bar}┐{off}")
for text in rows:
    print(f"{green}│{off}{cyan}{pad(text)}{off}{green}│{off}")
print(f"{green}└{bar}┘{off}")
PY
}

choose_lang() {
    echo
    show_runtime_status
    echo
    echo "=== Language / 语言 ==="
    echo "  1) 中文"
    echo "  2) English"
    echo "  0) 退出 / Quit"
    local choice
    choice=$(ask "选择 / Choose" "1")
    case "$choice" in
        0|q|Q|quit|exit) exit 0 ;;
        2|en|EN|english|English) UI_LANG=en ;;
        *) UI_LANG=zh ;;
    esac
}

choose_gpu() {
    local choice choice_prompt bad_choice high_mem_q
    HIGH_MEM=0
    echo "=== Colab GPU ==="
    if [[ "$UI_LANG" == "en" ]]; then
        echo "The number is compute units per hour. Idle time is billed too. Google changes the price; colab usage is the live rate."
        echo "  1) T4     16GB     1.32 units/hour"
        echo "  2) L4     24GB     2.73 units/hour"
        echo "  3) A100   40GB     9.59 units/hour, high memory 80GB is 13.10"
        echo "  4) G4     96GB    12.35 units/hour"
        echo "  5) H100   80GB    about 18 units/hour"
        echo "  0) Quit"
        choice_prompt="Choose a GPU"
        bad_choice="No such option"
        high_mem_q="Use A100 high memory 80GB? About 13.10 units/hour, otherwise 9.59"
    else
        echo "后面的数字是每小时扣掉的计算单元。空闲也扣。Google 会改价，以 colab usage 为准。"
        echo "  1) T4     16GB     1.32 单元/小时"
        echo "  2) L4     24GB     2.73 单元/小时"
        echo "  3) A100   40GB     9.59 单元/小时，高内存 80GB 为 13.10"
        echo "  4) G4     96GB    12.35 单元/小时"
        echo "  5) H100   80GB    约 18 单元/小时"
        echo "  0) 退出"
        choice_prompt="选显卡"
        bad_choice="没有这个选项"
        high_mem_q="A100 要高内存 80GB 吗？约 13.10 单元/小时，否则 9.59"
    fi
    choice=$(ask "$choice_prompt" "1")
    case "$choice" in
        0|q|Q|quit|exit) exit 0 ;;
        1|T4|t4) GPU=T4 ;;
        2|L4|l4) GPU=L4 ;;
        3|A100|a100) GPU=A100 ;;
        4|G4|g4) GPU=G4 ;;
        5|H100|h100) GPU=H100 ;;
        *) err "${bad_choice}: $choice"; exit 1 ;;
    esac
    VRAM=$(gpu_vram "$GPU")
    if [[ "$GPU" == "A100" ]] && ask_yn "$high_mem_q" "n"; then
        HIGH_MEM=1
        VRAM=80
    fi
    echo
    echo -e "${BOLD}${BRIGHT_YELLOW}★ $(recommend_note)${NC}"
}

# 把推荐模型挪到菜单第一项，回车的默认值就是 1。
promote_recommended() {
    local rec="$1" i
    local tags=() descs=() rec_desc="" found=0
    for i in "${!visible_tags[@]}"; do
        if [[ "${visible_tags[$i]}" == "$rec" ]]; then
            rec_desc="${visible_desc[$i]}"
            found=1
        else
            tags+=("${visible_tags[$i]}")
            descs+=("${visible_desc[$i]}")
        fi
    done
    if [[ "$found" != 1 ]]; then
        return
    fi
    if [[ ${#tags[@]} -eq 0 ]]; then
        visible_tags=("$rec")
        visible_desc=("$rec_desc")
    else
        visible_tags=("$rec" "${tags[@]}")
        visible_desc=("$rec_desc" "${descs[@]}")
    fi
}

choose_models() {
    refresh_visible
    local rec rec_desc i
    rec=$(recommend_tag)
    promote_recommended "$rec"
    rec_desc="${visible_desc[0]}"
    echo
    if [[ "$UI_LANG" == "en" ]]; then
        echo -e "${BOLD}${CYAN}=== Open models that fit on ${GPU} ${VRAM}GB ===${NC}"
        echo
        echo -e "${BOLD}${BRIGHT_YELLOW}★ Recommended${NC}"
        echo -e "  ${BOLD}${BRIGHT_GREEN}1) ${rec}${NC}    ${BRIGHT_CYAN}${rec_desc}${NC}"
        echo -e "  ${YELLOW}$(recommend_note)${NC}"
        echo -e "  ${BOLD}${BRIGHT_GREEN}Press Enter to install this one${NC}"
        menu_all="Install all of the above"
        menu_custom="Custom Ollama tag (any open model; separate several with a comma or space)"
        menu_back="Back"
        menu_quit="Quit"
        menu_ask="Choose. Separate several numbers with a comma or space"
        custom_ask="Ollama tag, for example qwen3:14b. Separate several with a comma or space"
        err_range="Number out of range"
        err_tag="Invalid model tag"
        warn_custom="Custom model %s is not on the list for this GPU. Download or loading can fail if it does not fit."
        err_none="No model selected"
    else
        echo -e "${BOLD}${CYAN}=== 开源模型（当前 ${GPU} ${VRAM}GB 放得下的）===${NC}"
        echo
        echo -e "${BOLD}${BRIGHT_YELLOW}★ 最推荐${NC}"
        echo -e "  ${BOLD}${BRIGHT_GREEN}1) ${rec}${NC}    ${BRIGHT_CYAN}${rec_desc}${NC}"
        echo -e "  ${YELLOW}$(recommend_note)${NC}"
        echo -e "  ${BOLD}${BRIGHT_GREEN}直接回车就装这个${NC}"
        menu_all="安装上面全部"
        menu_custom="自己填 Ollama 标签（任何开源模型，多个用逗号或空格）"
        menu_back="返回上一级"
        menu_quit="退出"
        menu_ask="选择，多个编号用逗号或空格"
        custom_ask="Ollama 标签，例如 qwen3:14b，多个用逗号或空格"
        err_range="编号超出范围"
        err_tag="模型标签不合法"
        warn_custom="自定义模型 %s 不在当前显卡的推荐列表里，显存不够时会下载失败或加载失败"
        err_none="没有选择模型"
    fi
    echo
    for i in "${!visible_tags[@]}"; do
        if [[ "$i" == 0 ]]; then
            printf '  %b%2d) %-22s %s%b\n' "${BOLD}${BRIGHT_GREEN}" "$((i + 1))" "${visible_tags[$i]}" "${visible_desc[$i]}" "$NC"
        else
            printf '  %2d) %-22s %s\n' "$((i + 1))" "${visible_tags[$i]}" "${visible_desc[$i]}"
        fi
    done
    echo "   a) ${menu_all}"
    echo "   c) ${menu_custom}"
    echo "   b) ${menu_back}"
    echo "   0) ${menu_quit}"
    local choice
    choice=$(ask "$menu_ask" "1")
    if [[ "$choice" == "0" || "$choice" == "q" || "$choice" == "Q" ]]; then
        exit 0
    fi
    if [[ "$choice" == "b" || "$choice" == "B" || "$choice" == "back" ]]; then
        return 2
    fi
    parse_model_choice "$choice"
}

valid_tag() {
    [[ "$1" =~ ^[A-Za-z0-9][A-Za-z0-9_.:/-]*$ ]]
}

parse_model_choice() {
    local raw="$1" token tag
    if [[ -z "${err_none:-}" ]]; then
        if [[ "$UI_LANG" == "en" ]]; then
            custom_ask="Ollama tag, for example qwen3:14b. Separate several with a comma or space"
            err_range="Number out of range"
            err_tag="Invalid model tag"
            warn_custom="Custom model %s is not on the list for this GPU. Download or loading can fail if it does not fit."
            err_none="No model selected"
        else
            custom_ask="Ollama 标签，例如 qwen3:14b，多个用逗号或空格"
            err_range="编号超出范围"
            err_tag="模型标签不合法"
            warn_custom="自定义模型 %s 不在当前显卡的推荐列表里，显存不够时会下载失败或加载失败"
            err_none="没有选择模型"
        fi
    fi
    CHOSEN=()
    raw=${raw//,/ }
    if [[ "$raw" == "a" || "$raw" == "all" || "$raw" == "A" ]]; then
        CHOSEN=("${visible_tags[@]}")
        return
    fi
    if [[ "$raw" == "c" || "$raw" == "custom" || "$raw" == "C" ]]; then
        raw=$(ask "$custom_ask")
        raw=${raw//,/ }
    fi
    for token in $raw; do
        if [[ "$token" =~ ^[0-9]+$ ]]; then
            if (( token < 1 || token > ${#visible_tags[@]} )); then
                err "${err_range}: $token"
                exit 1
            fi
            CHOSEN+=("${visible_tags[$((token - 1))]}")
        else
            if ! valid_tag "$token"; then
                err "${err_tag}: $token"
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
                # shellcheck disable=SC2059
                warn "$(printf "$warn_custom" "$token")"
            fi
            CHOSEN+=("$token")
        fi
    done
    if [[ ${#CHOSEN[@]} -eq 0 ]]; then
        err "$err_none"
        exit 1
    fi
}

ensure_key() {
    local key="${HOME}/.ssh/id_ed25519"
    if [[ ! -f "$key" ]]; then
        if [[ "$UI_LANG" == "en" ]]; then
            info "Creating ${key}. colab ssh only accepts ed25519."
        else
            info "生成 ${key}（colab ssh 默认只认 ed25519）"
        fi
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
    py=$(find_python) || {
        if [[ "$UI_LANG" == "en" ]]; then
            err "No python3 on this machine, so aider cannot be installed"
        else
            err "本机没有 python3，装不了 aider"
        fi
        exit 1
    }
    if [[ ! -x "${venv}/bin/aider" ]]; then
        if [[ "$UI_LANG" == "en" ]]; then
            info "Installing aider, which edits code in the local project"
        else
            info "安装 aider（用本地项目改代码）"
        fi
        "$py" -m venv "$venv"
        "$venv/bin/pip" install -U pip aider-chat
    else
        if [[ "$UI_LANG" == "en" ]]; then
            ok "aider is already installed"
        else
            ok "aider 已安装"
        fi
    fi
}

sync_launcher() {
    mkdir -p "$CONFIG_DIR" "${HOME}/.local/bin"
    # 从本机配置目录运行时，源和目标是同一个文件，macOS 的 cp 会报 identical 并失败。
    if [[ "$DIR" != "$CONFIG_DIR" ]]; then
        cp "$DIR/lib.sh" "$DIR/code.sh" "$DIR/remote-init.sh" "$DIR/setup.sh" "$DIR/alloc.py" "$CONFIG_DIR/"
    fi
    cat >"${HOME}/.local/bin/colab-code" <<EOF
#!/bin/bash
exec bash "${CONFIG_DIR}/code.sh" "\$@"
EOF
    chmod 755 "${HOME}/.local/bin/colab-code" "$CONFIG_DIR"/*.sh "$CONFIG_DIR/alloc.py"
}

CTX=8192
if (( VRAM >= 40 )); then
    CTX=16384
fi

CONNECT=0
PREPARED=0

prepare_colab() {
    if [[ "$PREPARED" == 1 ]]; then
        return
    fi
    setup_proxy
    ensure_colab
    ensure_key
    mkdir -p "$CONFIG_DIR"
    PREPARED=1
}

load_session_lines() {
    SESS_NAMES=()
    SESS_LINES=()
    local raw line name
    raw=$("$COLAB_BIN" sessions 2>/dev/null || true)
    while IFS= read -r line; do
        [[ "$line" == \[* ]] || continue
        name=${line%%]*}
        name=${name#\[}
        [[ -n "$name" && "$name" != "?" ]] || continue
        SESS_NAMES+=("$name")
        SESS_LINES+=("$line")
    done <<<"$raw"
}

apply_session_line() {
    local line="$1" hw shape
    SESSION=${line%%]*}
    SESSION=${SESSION#\[}
    hw=$(printf '%s\n' "$line" | sed -n 's/.*Hardware: \([^|]*\).*/\1/p')
    shape=$(printf '%s\n' "$line" | sed -n 's/.*Shape: \([^|]*\).*/\1/p')
    hw=$(printf '%s' "$hw" | awk '{$1=$1; print}')
    shape=$(printf '%s' "$shape" | awk '{$1=$1; print}')
    GPU=$(printf '%s' "$hw" | tr '[:lower:]' '[:upper:]')
    VRAM=$(gpu_vram "$GPU")
    HIGH_MEM=0
    if [[ "$shape" == *High-RAM* ]]; then
        HIGH_MEM=1
        if [[ "$GPU" == "A100" ]]; then
            VRAM=80
        fi
    fi
    if [[ "$VRAM" == 0 ]]; then
        VRAM=16
    fi
}

# 把编号或会话名解析成 SESS_NAMES 里的名字。找到则打印名字。
pick_session_name() {
    local choice="$1" i
    if [[ "$choice" =~ ^[0-9]+$ ]] && (( choice >= 1 && choice <= ${#SESS_NAMES[@]} )); then
        echo "${SESS_NAMES[$((choice - 1))]}"
        return 0
    fi
    for i in "${!SESS_NAMES[@]}"; do
        if [[ "$choice" == "${SESS_NAMES[$i]}" ]]; then
            echo "$choice"
            return 0
        fi
    done
    return 1
}

stop_one_session() {
    local target="" choice confirm
    if [[ ${#SESS_NAMES[@]} -eq 1 ]]; then
        target="${SESS_NAMES[0]}"
    else
        if [[ "$UI_LANG" == "en" ]]; then
            choice=$(ask "Which VM to stop? Number or name")
        else
            choice=$(ask "终止哪一台？编号或会话名")
        fi
        target=$(pick_session_name "$choice") || true
        if [[ -z "$target" ]]; then
            if [[ "$UI_LANG" == "en" ]]; then
                err "No such VM: $choice"
            else
                err "没有这台机器: $choice"
            fi
            return
        fi
    fi
    if [[ "$UI_LANG" == "en" ]]; then
        confirm="Stop ${target}? Its disk will be wiped"
    else
        confirm="终止 ${target}？这台机器的磁盘会清掉"
    fi
    ask_yn "$confirm" "n" || return
    if "$COLAB_BIN" stop -s "$target"; then
        if [[ "$UI_LANG" == "en" ]]; then
            ok "Stopped ${target}"
        else
            ok "已终止 ${target}"
        fi
    else
        if [[ "$UI_LANG" == "en" ]]; then
            err "Could not stop ${target}"
        else
            err "没能终止 ${target}"
        fi
    fi
    return 0
}

stop_all_sessions() {
    local confirm
    if [[ "$UI_LANG" == "en" ]]; then
        confirm="Stop all ${#SESS_NAMES[@]} VMs? Their disks will be wiped"
    else
        confirm="终止全部 ${#SESS_NAMES[@]} 台？这些机器的磁盘都会清掉"
    fi
    ask_yn "$confirm" "n" || return
    if "$COLAB_BIN" stop --all; then
        if [[ "$UI_LANG" == "en" ]]; then
            ok "Stopped every VM"
        else
            ok "已全部终止"
        fi
    else
        if [[ "$UI_LANG" == "en" ]]; then
            err "Could not stop every VM"
        else
            err "没能全部终止"
        fi
    fi
    return 0
}

# 有正在运行的机器时，先问连上去、终止，还是新开。多台必须指定编号。0 表示连接。
choose_existing_or_new() {
    local i choice prompt target first=1
    while true; do
        load_session_lines
        echo
        if [[ ${#SESS_NAMES[@]} -eq 0 ]]; then
            if [[ "$first" == 1 ]]; then
                return 1
            fi
            if [[ "$UI_LANG" == "en" ]]; then
                echo "=== Running VMs ==="
                echo "No VMs are running."
                echo "  n) Start a new VM"
                echo "  0) Quit"
                choice=$(ask "Choose")
            else
                echo "=== 已有机器 ==="
                echo "现在没有正在运行的机器。"
                echo "  n) 新开一台"
                echo "  0) 退出"
                choice=$(ask "选择")
            fi
            case "$choice" in
                0|q|Q|quit|exit) exit 0 ;;
                n|N|new) return 1 ;;
                *)
                    if [[ "$UI_LANG" == "en" ]]; then
                        err "No such option: $choice"
                    else
                        err "没有这个选项: $choice"
                    fi
                    ;;
            esac
            continue
        fi
        first=0
        if [[ "$UI_LANG" == "en" ]]; then
            echo "=== Running VMs ==="
            prompt="Number to connect, k to stop one, a to stop all, n for new"
        else
            echo "=== 已有机器 ==="
            prompt="编号连接，k 终止一台，a 全部终止，n 新开"
        fi
        for i in "${!SESS_NAMES[@]}"; do
            if [[ "$UI_LANG" == "en" ]]; then
                echo "  $((i + 1))) connect ${SESS_NAMES[$i]}"
            else
                echo "  $((i + 1))) 连接 ${SESS_NAMES[$i]}"
            fi
            echo "      ${SESS_LINES[$i]}"
        done
        if [[ "$UI_LANG" == "en" ]]; then
            echo "  k) Stop one VM"
            echo "  a) Stop all VMs"
            echo "  n) Start a new VM"
            echo "  0) Quit"
        else
            echo "  k) 终止一台"
            echo "  a) 全部终止"
            echo "  n) 新开一台"
            echo "  0) 退出"
        fi
        if [[ ${#SESS_NAMES[@]} -eq 1 ]]; then
            choice=$(ask "$prompt" "1")
        else
            choice=$(ask "$prompt")
        fi
        case "$choice" in
            0|q|Q|quit|exit) exit 0 ;;
            n|N|new) return 1 ;;
            k|K) stop_one_session || true; continue ;;
            a|A) stop_all_sessions || true; continue ;;
        esac
        target=$(pick_session_name "$choice") || true
        if [[ -n "$target" ]]; then
            for i in "${!SESS_NAMES[@]}"; do
                if [[ "${SESS_NAMES[$i]}" == "$target" ]]; then
                    apply_session_line "${SESS_LINES[$i]}"
                    return 0
                fi
            done
        fi
        if [[ "$UI_LANG" == "en" ]]; then
            err "No such VM: $choice"
        else
            err "没有这台机器: $choice"
        fi
    done
}

save_connected_config() {
    local chosen_session="$SESSION" chosen_gpu="$GPU" chosen_vram="$VRAM"
    local prev_base="" prev_chat="" prev_code="" result
    if [[ -f "$CONFIG_FILE" ]]; then
        # shellcheck disable=SC1090
        source "$CONFIG_FILE"
        prev_base=${BASE_MODEL:-}
        prev_chat=${CHAT_MODEL:-}
        prev_code=${CODE_MODEL:-}
    fi
    SESSION=$chosen_session
    GPU=$chosen_gpu
    VRAM=$chosen_vram
    if (( VRAM >= 40 )); then
        CTX=16384
    else
        CTX=8192
    fi
    BASE_MODEL=$prev_base
    CHAT_MODEL=$prev_chat
    CODE_MODEL=$prev_code
    result=$(mktemp)
    if "$COLAB_BIN" download -s "$SESSION" /tmp/google-colab-result.env "$result" >/dev/null 2>&1; then
        # shellcheck disable=SC1090
        source "$result"
        SESSION=$chosen_session
        GPU=$chosen_gpu
        VRAM=$chosen_vram
    fi
    rm -f "$result"
    cat >"$CONFIG_FILE" <<EOF
SESSION=$(printf '%q' "$SESSION")
GPU=$(printf '%q' "$GPU")
VRAM=$(printf '%q' "$VRAM")
CTX=$(printf '%q' "$CTX")
BASE_MODEL=$(printf '%q' "$BASE_MODEL")
CHAT_MODEL=$(printf '%q' "$CHAT_MODEL")
CODE_MODEL=$(printf '%q' "$CODE_MODEL")
EOF
}

if [[ -t 0 && "$LANG_SET" == 0 ]]; then
    prepare_colab
    choose_lang
fi

if [[ -t 0 && -z "$MODEL_ARG" && "$INSTALL_ALL" == 0 ]]; then
    prepare_colab
    if choose_existing_or_new; then
        CONNECT=1
    fi
fi

show_connect_panel() {
    python3 - "$UI_LANG" "$GPU" "$VRAM" "$SESSION" <<'PY'
import sys
lang, gpu, vram, session = sys.argv[1:5]
if lang == "en":
    rows = [
        ("title", f"  Connected    {gpu}  {vram}GB    session {session}"),
        ("rule", ""),
        ("head", "  Chat"),
        ("text", "  Entering this VM now."),
        ("cmd", "  chat"),
        ("text", "  Type exit to leave the VM."),
        ("gap", ""),
        ("head", "  Edit code on this Mac"),
        ("text", "  Type exit first, then run this on the Mac:"),
        ("cmd", "  cd your-project && colab-code"),
    ]
else:
    rows = [
        ("title", f"  已连接    {gpu}  {vram}GB    会话 {session}"),
        ("rule", ""),
        ("head", "  聊天"),
        ("text", "  马上进入这台机器。直接输入"),
        ("cmd", "  chat"),
        ("text", "  输入 exit 离开这台机器。"),
        ("gap", ""),
        ("head", "  改本机代码"),
        ("text", "  先 exit，回到 Mac 后执行"),
        ("cmd", "  cd 你的项目 && colab-code"),
    ]

def dw(text):
    width = 0
    for ch in text:
        width += 2 if ord(ch) > 0x2E80 else 1
    return width

inner = max([dw(text) for _, text in rows] + [44])
green = "\033[1;92m"
yellow = "\033[1;93m"
cyan = "\033[1;96m"
dim = "\033[2m"
off = "\033[0m"

def pad(text):
    return text + " " * (inner - dw(text))

bar = "─" * inner
print(f"{green}┌{bar}┐{off}")
for kind, text in rows:
    if kind == "rule":
        print(f"{green}├{bar}┤{off}")
        continue
    if kind == "gap":
        print(f"{green}│{off}{' ' * inner}{green}│{off}")
        continue
    color = {"title": green, "head": yellow, "cmd": cyan, "text": dim}.get(kind, "")
    print(f"{green}│{off}{color}{pad(text)}{off}{green}│{off}")
print(f"{green}└{bar}┘{off}")
PY
}

if [[ "$CONNECT" == 1 ]]; then
    save_connected_config
    echo
    show_connect_panel
    echo
    exec "$COLAB_BIN" ssh -s "$SESSION"
fi

if [[ -t 0 && -z "$MODEL_ARG" && "$INSTALL_ALL" == 0 ]]; then
    while true; do
        if [[ "$GPU_SET" == 0 ]]; then
            choose_gpu
        fi
        CTX=8192
        if (( VRAM >= 40 )); then
            CTX=16384
        fi
        if choose_models; then
            break
        fi
        GPU_SET=0
    done
elif [[ "$INSTALL_ALL" == 1 ]]; then
    refresh_visible
    CHOSEN=("${visible_tags[@]}")
else
    refresh_visible
    if [[ -n "$MODEL_ARG" ]]; then
        parse_model_choice "$MODEL_ARG"
    else
        parse_model_choice "$(recommend_tag)"
    fi
fi

colab_python() {
    local target py
    target=$(readlink "$COLAB_BIN" 2>/dev/null || true)
    if [[ -z "$target" ]]; then
        target=$COLAB_BIN
    elif [[ "$target" != /* ]]; then
        target="$(cd "$(dirname "$COLAB_BIN")" && pwd)/$target"
    fi
    py="$(dirname "$target")/python"
    if [[ -x "$py" ]]; then
        printf '%s\n' "$py"
        return
    fi
    if [[ -x "${HOME}/.local/share/google-colab-cli/bin/python" ]]; then
        printf '%s\n' "${HOME}/.local/share/google-colab-cli/bin/python"
        return
    fi
    printf '%s\n' python3
}

# 大卡走公开接口。旧的 colab new 对 L4、A100、G4、H100 几乎总是 503，只有 T4 能开出来。
colab_allocate() {
    local py alloc_args cli
    py=$(colab_python)
    if [[ -f "$DIR/alloc.py" ]]; then
        alloc_args=(new --gpu "$GPU" --session "$SESSION" --lang "${UI_LANG:-zh}")
        if [[ "$HIGH_MEM" == 1 ]]; then
            alloc_args+=(--high-mem)
        fi
        "$py" "$DIR/alloc.py" "${alloc_args[@]}"
        return
    fi
    cli=(new -s "$SESSION" --gpu "$GPU")
    if [[ "$HIGH_MEM" == 1 ]]; then
        cli+=(--high-mem)
    fi
    "$COLAB_BIN" "${cli[@]}"
}

# 申请一次。成功返回 0。失败返回 1，日志在 ALLOCATE_LOG，退出码在 ALLOCATE_STATUS。
try_allocate_once() {
    local create_log create_pid create_start create_elapsed
    local create_label create_drawn=0 create_pct create_filled
    local create_bar create_empty create_full
    create_log=$(mktemp)
    ALLOCATE_LOG=$create_log
    colab_allocate >"$create_log" 2>&1 &
    create_pid=$!
    create_start=$(date +%s)
    if [[ "$UI_LANG" == "en" ]]; then
        create_label="Asking Google for ${GPU}"
    else
        create_label="正在向 Google 申请 ${GPU}"
    fi
    echo
    while kill -0 "$create_pid" 2>/dev/null; do
        create_elapsed=$(( $(date +%s) - create_start ))
        if (( create_elapsed < 60 )); then
            create_pct=$(( create_elapsed * 70 / 60 ))
        else
            create_pct=$(( 70 + (create_elapsed - 60) * 20 / 120 ))
        fi
        if (( create_pct > 90 )); then
            create_pct=90
        fi
        create_filled=$(( create_pct / 5 ))
        create_bar=$(repeat_char '#' "$create_filled")
        create_empty=$(repeat_char '-' "$((20 - create_filled))")
        if [[ "$create_drawn" == 0 ]]; then
            printf '  %b[%s%s]  %3d%%  %3ds  %s%b\033[K\n' \
                "${BRIGHT_CYAN}" "$create_bar" "$create_empty" \
                "$create_pct" "$create_elapsed" "$create_label" "${NC}"
            create_drawn=1
        else
            printf '\033[1A\r  %b[%s%s]  %3d%%  %3ds  %s%b\033[K\n' \
                "${BRIGHT_CYAN}" "$create_bar" "$create_empty" \
                "$create_pct" "$create_elapsed" "$create_label" "${NC}"
        fi
        sleep 1
    done
    if wait "$create_pid"; then
        ALLOCATE_STATUS=0
    else
        ALLOCATE_STATUS=$?
    fi
    create_elapsed=$(( $(date +%s) - create_start ))
    if [[ "$ALLOCATE_STATUS" == 0 ]]; then
        create_full=$(repeat_char '#' 20)
        if [[ "$create_drawn" == 0 ]]; then
            printf '  %b[%s]  100%%  %3ds  %s%b\033[K\n' \
                "${BRIGHT_GREEN}" "$create_full" \
                "$create_elapsed" "$create_label" "${NC}"
        else
            printf '\033[1A\r  %b[%s]  100%%  %3ds  %s%b\033[K\n' \
                "${BRIGHT_GREEN}" "$create_full" \
                "$create_elapsed" "$create_label" "${NC}"
        fi
        grep -E 'READY|ready|Creating session' "$create_log" || true
        return 0
    fi
    return 1
}

session_is_up() {
    local i
    load_session_lines
    if [[ ${#SESS_NAMES[@]} -eq 0 ]]; then
        return 1
    fi
    for i in "${SESS_NAMES[@]}"; do
        if [[ "$i" == "$SESSION" ]]; then
            return 0
        fi
    done
    return 1
}

# Google 暂时没有这张卡，或网关 502/503/504、分配超时。这类失败可以再试。
allocation_retryable() {
    local log="$1"
    grep -Eiq 'HTTP 50[234]|capacity|temporarily unavailable|Allocation refused|timed out|precondition failed|NO_RUNTIMES' "$log"
}

wait_before_retry() {
    local left="$1" label
    if [[ "$UI_LANG" == "en" ]]; then
        label="Next try for ${GPU} in"
    else
        label="循环开机，下次申请 ${GPU} 还要"
    fi
    while (( left > 0 )); do
        if [[ "$UI_LANG" == "en" ]]; then
            printf '\r  %b%s %ds. Ctrl+C to stop.%b\033[K' \
                "${BRIGHT_CYAN}" "$label" "$left" "${NC}"
        else
            printf '\r  %b%s %d 秒。Ctrl+C 停止。%b\033[K' \
                "${BRIGHT_CYAN}" "$label" "$left" "${NC}"
        fi
        sleep 1
        left=$((left - 1))
    done
    printf '\r\033[K'
}

# 问继续开机还是循环开机。结果写到 ALLOCATE_CHOICE：once、loop、quit。
choose_allocate_retry() {
    local choice log="$1"
    while true; do
        echo
        if [[ "$UI_LANG" == "en" ]]; then
            warn "Not enough capacity. Google could not allocate ${GPU}."
            if grep -q 'Terms of Service' "$log"; then
                warn "If this account is new, open https://colab.research.google.com/ and accept the Terms of Service, then continue."
            fi
            echo "  1) Start again now"
            echo "  2) Keep starting until one is free (every ${ALLOCATE_RETRY_SECONDS}s, Ctrl+C to stop)"
            echo "  0) Quit"
            choice=$(ask "Choose" "1")
        else
            warn "容量不足，暂时申请不到 ${GPU}。"
            if grep -q 'Terms of Service' "$log"; then
                warn "如果是第一次用这个账号，先用浏览器打开 https://colab.research.google.com/ 同意服务条款，然后再继续。"
            fi
            echo "  1) 继续开机（马上再试一次）"
            echo "  2) 循环开机（每 ${ALLOCATE_RETRY_SECONDS} 秒自动再试，直到申请到，Ctrl+C 停止）"
            echo "  0) 退出"
            choice=$(ask "选择" "1")
        fi
        case "$choice" in
            1|y|Y|yes|YES) ALLOCATE_CHOICE=once; return 0 ;;
            2|l|L|loop) ALLOCATE_CHOICE=loop; return 0 ;;
            0|q|Q|n|N|quit|exit) ALLOCATE_CHOICE=quit; return 0 ;;
            *)
                if [[ "$UI_LANG" == "en" ]]; then
                    err "No such option: $choice"
                else
                    err "没有这个选项: $choice"
                fi
                ;;
        esac
    done
}

# 申请不到机器时不退出。交互终端里可以再试一次，或循环重试直到成功。
allocate_new_session() {
    local attempt=1 loop=0 retryable status
    ALLOCATE_RETRY_SECONDS=30
    while true; do
        if (( attempt > 1 )) && session_is_up; then
            if [[ "$UI_LANG" == "en" ]]; then
                ok "Session ${SESSION} is already running"
            else
                ok "会话 ${SESSION} 已经开好了"
            fi
            return 0
        fi
        if (( attempt > 1 )); then
            if [[ "$UI_LANG" == "en" ]]; then
                info "Attempt ${attempt}: asking Google for ${GPU}"
            else
                info "第 ${attempt} 次申请 ${GPU}"
            fi
        fi
        if try_allocate_once; then
            rm -f "$ALLOCATE_LOG"
            return 0
        fi
        if session_is_up; then
            rm -f "$ALLOCATE_LOG"
            if [[ "$UI_LANG" == "en" ]]; then
                ok "Session ${SESSION} is already running"
            else
                ok "会话 ${SESSION} 已经开好了"
            fi
            return 0
        fi
        printf '\n'
        status=$ALLOCATE_STATUS
        if [[ "$loop" == 1 && "$attempt" -gt 1 ]] && allocation_retryable "$ALLOCATE_LOG"; then
            if [[ "$UI_LANG" == "en" ]]; then
                warn "Still no ${GPU} capacity."
            else
                warn "容量不足，暂时还是申请不到 ${GPU}。"
            fi
            rm -f "$ALLOCATE_LOG"
            wait_before_retry "$ALLOCATE_RETRY_SECONDS"
            attempt=$((attempt + 1))
            continue
        fi
        cat "$ALLOCATE_LOG" >&2
        if allocation_retryable "$ALLOCATE_LOG"; then
            retryable=1
        else
            retryable=0
        fi
        if [[ "$retryable" == 0 || ! -t 0 ]]; then
            rm -f "$ALLOCATE_LOG"
            exit "$status"
        fi
        choose_allocate_retry "$ALLOCATE_LOG"
        rm -f "$ALLOCATE_LOG"
        case "$ALLOCATE_CHOICE" in
            quit) exit "$status" ;;
            loop)
                loop=1
                wait_before_retry "$ALLOCATE_RETRY_SECONDS"
                ;;
            once) ;;
        esac
        attempt=$((attempt + 1))
    done
}

SESSION=$(session_name_for "$GPU")
if [[ "$UI_LANG" == "en" ]]; then
    info "GPU ${GPU} (${VRAM}GB), session ${SESSION}, context ${CTX}"
    info "Models: ${CHOSEN[*]}"
else
    info "显卡 ${GPU}（${VRAM}GB），会话 ${SESSION}，上下文 ${CTX}"
    info "模型: ${CHOSEN[*]}"
fi

prepare_colab

sessions=$("$COLAB_BIN" sessions 2>&1 || true)
if printf '%s\n' "$sessions" | grep -q "^\[${SESSION}\]"; then
    if [[ "$UI_LANG" == "en" ]]; then
        ok "Reusing the existing session"
    else
        ok "复用已有会话"
    fi
    printf '%s\n' "$sessions" | grep "^\[${SESSION}\]" || true
else
    if [[ "$UI_LANG" == "en" ]]; then
        info "Creating a ${GPU} session"
    else
        info "新建 ${GPU} 会话"
    fi
    allocate_new_session
fi

echo
if [[ "$UI_LANG" == "en" ]]; then
    echo -e "${BOLD}${BRIGHT_GREEN}============================================${NC}"
    echo -e "${BOLD}${BRIGHT_GREEN}  ★  OPENED    ${GPU}  ${VRAM}GB  session ${SESSION}${NC}"
    echo -e "${BOLD}${BRIGHT_GREEN}============================================${NC}"
else
    echo -e "${BOLD}${BRIGHT_GREEN}============================================${NC}"
    echo -e "${BOLD}${BRIGHT_GREEN}  ★  开通成功    ${GPU}  ${VRAM}GB  会话 ${SESSION}${NC}"
    echo -e "${BOLD}${BRIGHT_GREEN}============================================${NC}"
fi
echo

ENV_LOCAL=$(mktemp)
{
    printf 'MODELS=%q\n' "${CHOSEN[*]}"
    printf 'CTX=%q\n' "$CTX"
    printf 'UI_LANG=%q\n' "$UI_LANG"
} >"$ENV_LOCAL"

if [[ "$UI_LANG" == "en" ]]; then
    info "Uploading the init script"
else
    info "上传初始化脚本"
fi
upload_log=$(mktemp)
if ! "$COLAB_BIN" upload -s "$SESSION" "$ENV_LOCAL" /tmp/google-colab.env >"$upload_log" 2>&1 \
    || ! "$COLAB_BIN" upload -s "$SESSION" "$DIR/remote-init.sh" /tmp/remote-init.sh >"$upload_log" 2>&1; then
    cat "$upload_log" >&2
    rm -f "$upload_log" "$ENV_LOCAL"
    if [[ "$UI_LANG" == "en" ]]; then
        err "Failed to upload the init script"
    else
        err "初始化脚本上传失败"
    fi
    exit 1
fi
rm -f "$upload_log" "$ENV_LOCAL"
if [[ "$UI_LANG" == "en" ]]; then
    ok "Init script uploaded"
else
    ok "初始化脚本已上传"
fi

if [[ "$UI_LANG" == "en" ]]; then
    info "Installing the environment and downloading models. A model is a few GB to tens of GB."
else
    info "在机器上安装环境并下载模型。模型大约几 GB 到几十 GB。"
fi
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

echo
if [[ "$UI_LANG" == "en" ]]; then
    echo -e "${BOLD}${BRIGHT_GREEN}============================================${NC}"
    echo -e "${BOLD}${BRIGHT_GREEN}  ★  READY    ${GPU}  ${VRAM}GB  session ${SESSION}${NC}"
    echo -e "${BOLD}${BRIGHT_GREEN}============================================${NC}"
    echo
    echo -e "Coding model: ${BOLD}${CODE_MODEL}${NC}"
    echo
    echo -e "${BOLD}Commands${NC}"
    echo -e "  ${BRIGHT_CYAN}colab ssh -s ${SESSION}${NC}"
    echo "      Open a shell on this VM."
    echo -e "  ${BRIGHT_CYAN}chat${NC}"
    echo "      After you log in, talk to the model."
    echo -e "  ${BRIGHT_CYAN}speedtest${NC}"
    echo "      After you log in, test this VM's network speed."
    echo -e "  ${BRIGHT_CYAN}cd your-project && colab-code${NC}"
    echo "      Use the model on this VM to edit code on your Mac. Steps are below."
    echo -e "  ${BRIGHT_CYAN}colab sessions${NC}"
    echo "      List VMs that are still running."
    echo -e "  ${BRIGHT_CYAN}colab usage${NC}"
    echo "      Show how many compute units you have left."
    echo -e "  ${BRIGHT_CYAN}colab stop -s ${SESSION}${NC}"
    echo "      Shut this VM down and stop the hourly charge."
    echo
    echo -e "${BOLD}Edit code on this Mac${NC}"
    echo "  1. Quit colab ssh first. Colab allows only one SSH, and colab-code needs it."
    echo "  2. cd into the project directory on this Mac. Do not cd on the VM."
    echo -e "  3. Run ${BRIGHT_CYAN}colab-code${NC}. To start from one file: ${BRIGHT_CYAN}colab-code src/main.py${NC}"
    echo "  4. Type what you want changed, in English or Chinese. It edits the files in that directory."
    echo "  5. Type /undo to undo the last edit, and /exit to quit."
    echo "  The model stays on the VM. colab-code only forwards 127.0.0.1:11434 to this Mac."
    echo "  For another editor, run colab-code --tunnel and point it at http://127.0.0.1:11434/v1"
    echo "     Model name: ${CODE_MODEL}. Leave that window open."
    echo
    echo "The VM is wiped after about 24 hours. Run this again when you need it:"
    echo "  bash ${DIR}/setup.sh"
else
    echo -e "${BOLD}${BRIGHT_GREEN}============================================${NC}"
    echo -e "${BOLD}${BRIGHT_GREEN}  ★  全部完成    ${GPU}  ${VRAM}GB  会话 ${SESSION}${NC}"
    echo -e "${BOLD}${BRIGHT_GREEN}============================================${NC}"
    echo
    echo -e "编程模型: ${BOLD}${CODE_MODEL}${NC}"
    echo
    echo -e "${BOLD}命令${NC}"
    echo -e "  ${BRIGHT_CYAN}colab ssh -s ${SESSION}${NC}"
    echo "      登录这台虚拟机的终端。"
    echo -e "  ${BRIGHT_CYAN}chat${NC}"
    echo "      登录之后和模型对话。"
    echo -e "  ${BRIGHT_CYAN}speedtest${NC}"
    echo "      登录之后测试这台机器的网速。"
    echo -e "  ${BRIGHT_CYAN}cd 你的项目 && colab-code${NC}"
    echo "      用这台机器上的模型改你 Mac 上的代码。步骤在下面。"
    echo -e "  ${BRIGHT_CYAN}colab sessions${NC}"
    echo "      查看还开着哪些机器。"
    echo -e "  ${BRIGHT_CYAN}colab usage${NC}"
    echo "      查看还剩多少计算单元。"
    echo -e "  ${BRIGHT_CYAN}colab stop -s ${SESSION}${NC}"
    echo "      关掉这台机器，停止按小时扣点。"
    echo
    echo -e "${BOLD}改本机代码${NC}"
    echo "  1. 先退出 colab ssh。Colab 同时只允许一条 SSH，colab-code 要用这一条。"
    echo "  2. 在 Mac 上进入项目目录，不是在虚拟机里 cd。"
    echo -e "  3. 运行 ${BRIGHT_CYAN}colab-code${NC}。只改一个文件就写 ${BRIGHT_CYAN}colab-code src/main.py${NC}"
    echo "  4. 用中文或英文说明要改什么。它会直接改这个目录里的文件。"
    echo "  5. 输入 /undo 撤销上一次修改，输入 /exit 退出。"
    echo "  模型还在虚拟机上。colab-code 只是把 127.0.0.1:11434 转到这台 Mac。"
    echo "  想用别的编辑器，就运行 colab-code --tunnel，把接口设为 http://127.0.0.1:11434/v1"
    echo "     模型名是 ${CODE_MODEL}。这个窗口不要关。"
    echo
    echo "这台机器大约 24 小时后会被清掉。还要用就重新运行:"
    echo "  bash ${DIR}/setup.sh"
fi

echo
show_connect_panel
echo
exec "$COLAB_BIN" ssh -s "$SESSION"
