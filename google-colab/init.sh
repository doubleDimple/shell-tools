#!/usr/bin/env bash
# 机器已经开好之后运行：装环境、Ollama，并下载开源模型。
#
#   bash init.sh
#   bash init.sh --session l4 --model qwen3:14b
#   bash init.sh --session l4 --model qwen3:14b,qwen2.5-coder:14b
#   bash init.sh --all
set -euo pipefail

SRC=${BASH_SOURCE[0]}
DIR=$(cd "$(dirname "$SRC")" 2>/dev/null && pwd || true)
# 快照会把脚本复制到临时目录。提示里要写用户能再次运行的路径，不能写临时目录。
if [[ -z "${COLAB_INIT_SOURCE:-}" && -n "$DIR" ]]; then
    export COLAB_INIT_SOURCE="$DIR"
fi
# shellcheck disable=SC1091
source "$DIR/lib.sh"
if [[ -z "${COLAB_INIT_SNAPSHOT:-}" && -n "$DIR" && -f "$DIR/lib.sh" && -f "$DIR/remote-init.sh" ]]; then
    snap=$(mktemp -d "${TMPDIR:-/tmp}/google-colab-init.XXXXXX")
    trap 'rm -rf "$snap"' EXIT
    copy_colab_files "$DIR" "$snap"
    COLAB_INIT_SNAPSHOT=1 bash "$snap/init.sh" "$@"
    exit 0
fi

# tag|最低显存GB|中文说明|English。和 setup.sh 的菜单保持一致。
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
    "qwen3.5:35b|40|Qwen3.5 35B MoE，适合 Hermes 工具调用|Qwen3.5 35B MoE, for Hermes tool calls"
    "qwen3:32b|40|Qwen3 32B Q4，约 20GB|Qwen3 32B Q4, about 20GB"
    "llama3.1:70b|80|Llama 3.1 70B Q4|Llama 3.1 70B Q4"
)

SESSION_ARG=""
GPU_ARG=""
MODEL_ARG=""
INSTALL_ALL=0
LANG_SET=0
VRAM_ARG=""
CTX_ARG=""
GPU_KNOWN=0

usage() {
    cat <<EOF
用法: bash init.sh [--lang zh|en] [--session 名字] [--gpu T4] [--model 标签] [--all]
Usage: bash init.sh [--lang zh|en] [--session name] [--gpu T4] [--model tag] [--all]

机器已经开着时运行。它会装环境、Ollama，并下载选中的开源模型。
Run this after the VM is already up. It installs the environment, Ollama, and the selected models.
--model 可以写多个，用逗号或空格分隔。
--model accepts several tags separated by commas or spaces.
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --session) SESSION_ARG="$2"; shift 2 ;;
        --gpu) GPU_ARG="$2"; shift 2 ;;
        --vram) VRAM_ARG="$2"; shift 2 ;;
        --ctx) CTX_ARG="$2"; shift 2 ;;
        --model) MODEL_ARG="$2"; shift 2 ;;
        --all) INSTALL_ALL=1; shift ;;
        --high-mem) shift ;;  # 兼容旧命令。已开机的 A100 直接检测显存。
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

visible_tags=()
visible_desc=()
CHOSEN=()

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

valid_tag() {
    [[ "$1" =~ ^[A-Za-z0-9][A-Za-z0-9_.:/-]*$ ]]
}

parse_model_choice() {
    local raw="$1" token tag known
    CHOSEN=()
    raw=${raw//,/ }
    if [[ "$raw" == "a" || "$raw" == "all" || "$raw" == "A" ]]; then
        if [[ ${#visible_tags[@]} -eq 0 ]]; then
            if [[ "$UI_LANG" == "en" ]]; then
                err "No recommended model fits this machine"
            else
                err "这台机器没有放得下的推荐模型"
            fi
            exit 1
        fi
        CHOSEN=("${visible_tags[@]}")
        return
    fi
    if [[ "$raw" == "c" || "$raw" == "custom" || "$raw" == "C" ]]; then
        if [[ "$UI_LANG" == "en" ]]; then
            raw=$(ask "Ollama tag, for example qwen3:14b. Separate several with a comma or space")
        else
            raw=$(ask "Ollama 标签，例如 qwen3:14b，多个用逗号或空格")
        fi
        raw=${raw//,/ }
    fi
    for token in $raw; do
        if [[ "$token" =~ ^[0-9]+$ ]]; then
            if (( token < 1 || token > ${#visible_tags[@]} )); then
                if [[ "$UI_LANG" == "en" ]]; then
                    err "Number out of range: $token"
                else
                    err "编号超出范围: $token"
                fi
                exit 1
            fi
            CHOSEN+=("${visible_tags[$((token - 1))]}")
            continue
        fi
        if ! valid_tag "$token"; then
            if [[ "$UI_LANG" == "en" ]]; then
                err "Invalid model tag: $token"
            else
                err "模型标签不合法: $token"
            fi
            exit 1
        fi
        known=0
        if [[ ${#visible_tags[@]} -gt 0 ]]; then
            for tag in "${visible_tags[@]}"; do
                if [[ "$tag" == "$token" ]]; then
                    known=1
                    break
                fi
            done
        fi
        if [[ "$known" == 0 ]]; then
            if [[ "$UI_LANG" == "en" ]]; then
                warn "Custom model ${token} is not on the list for this GPU. Download or loading can fail if it does not fit."
            else
                warn "自定义模型 ${token} 不在当前显卡的推荐列表里，显存不够时会下载失败或加载失败"
            fi
        fi
        CHOSEN+=("$token")
    done
    if [[ ${#CHOSEN[@]} -eq 0 ]]; then
        if [[ "$UI_LANG" == "en" ]]; then
            err "No model selected"
        else
            err "没有选择模型"
        fi
        exit 1
    fi
}

choose_models() {
    refresh_visible
    local rec i choice
    if [[ ${#visible_tags[@]} -eq 0 ]]; then
        if [[ "$UI_LANG" == "en" ]]; then
            err "No recommended model fits ${GPU} ${VRAM}GB. Pass --model with an Ollama tag."
        else
            err "这张 ${GPU} ${VRAM}GB 放不下推荐列表里的模型。用 --model 自己填 Ollama 标签。"
        fi
        exit 1
    fi
    rec=$(recommend_tag)
    promote_recommended "$rec"
    if [[ "${visible_tags[0]}" != "$rec" ]]; then
        rec="${visible_tags[0]}"
    fi
    echo
    if [[ "$UI_LANG" == "en" ]]; then
        echo -e "${BOLD}${CYAN}=== Models for this machine: ${GPU} ${VRAM}GB ===${NC}"
        echo
        echo -e "${BOLD}${BRIGHT_YELLOW}★ Default for this GPU${NC}"
        echo -e "  ${BOLD}${BRIGHT_GREEN}1) ${rec}${NC}    ${BRIGHT_CYAN}${visible_desc[0]}${NC}"
        echo -e "  ${YELLOW}$(recommend_note)${NC}"
        echo -e "  ${BOLD}${BRIGHT_GREEN}Press Enter to install this one${NC}"
    else
        echo -e "${BOLD}${CYAN}=== 模型（这台机器实际是 ${GPU} ${VRAM}GB）===${NC}"
        echo
        echo -e "${BOLD}${BRIGHT_YELLOW}★ 这张卡的默认模型${NC}"
        echo -e "  ${BOLD}${BRIGHT_GREEN}1) ${rec}${NC}    ${BRIGHT_CYAN}${visible_desc[0]}${NC}"
        echo -e "  ${YELLOW}$(recommend_note)${NC}"
        echo -e "  ${BOLD}${BRIGHT_GREEN}直接回车就装这个${NC}"
    fi
    echo
    for i in "${!visible_tags[@]}"; do
        if [[ "$i" == 0 ]]; then
            printf '  %b%2d) %-22s %s%b\n' "${BOLD}${BRIGHT_GREEN}" "$((i + 1))" "${visible_tags[$i]}" "${visible_desc[$i]}" "$NC"
        else
            printf '  %2d) %-22s %s\n' "$((i + 1))" "${visible_tags[$i]}" "${visible_desc[$i]}"
        fi
    done
    if [[ "$UI_LANG" == "en" ]]; then
        echo "   a) Install all of the above"
        echo "   c) Custom Ollama tag"
        echo "   0) Quit"
        choice=$(ask "Choose. Separate several numbers with a comma or space" "1")
    else
        echo "   a) 安装上面全部"
        echo "   c) 自己填 Ollama 标签"
        echo "   0) 退出"
        choice=$(ask "选择，多个编号用逗号或空格" "1")
    fi
    if [[ "$choice" == "0" || "$choice" == "q" || "$choice" == "Q" ]]; then
        exit 0
    fi
    parse_model_choice "$choice"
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
    local line="$1" hw
    SESSION=${line%%]*}
    SESSION=${SESSION#\[}
    hw=$(printf '%s\n' "$line" | sed -n 's/.*Hardware: \([^|]*\).*/\1/p')
    hw=$(printf '%s' "$hw" | awk '{$1=$1; print}')
    GPU_KNOWN=0
    if [[ -n "$hw" ]]; then
        GPU_KNOWN=1
    fi
    GPU=$(printf '%s' "$hw" | tr '[:lower:]' '[:upper:]')
    VRAM=$(gpu_vram "$GPU")
    if [[ "$VRAM" == 0 && "$GPU" != "CPU" && -n "$GPU" ]]; then
        VRAM=16
    fi
}

# High-RAM 描述系统内存。模型菜单按 GPU 实测的 MiB 分档，与 remote-init.sh 一致。
detect_a100_vram() {
    local output
    output=$("$COLAB_BIN" exec -s "$SESSION" --timeout 15 <<'PY'
import subprocess
print("COLAB_VRAM_MIB=" + subprocess.check_output(
    ["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
    text=True, timeout=10,
).splitlines()[0].strip())
PY
    ) || return 1
    awk -F= '/^COLAB_VRAM_MIB=[0-9]+\r?$/ && $2 >= 35000 {print ($2 >= 70000 ? 80 : 40); exit}' <<<"$output"
}

pick_session() {
    local i choice gpu_count=0 gpu_index=0
    load_session_lines
    if [[ -n "$SESSION_ARG" ]]; then
        for i in "${!SESS_NAMES[@]}"; do
            if [[ "${SESS_NAMES[$i]}" == "$SESSION_ARG" ]]; then
                apply_session_line "${SESS_LINES[$i]}"
                return
            fi
        done
        if [[ "$UI_LANG" == "en" ]]; then
            err "No running session named ${SESSION_ARG}. Open one first, then run this again."
        else
            err "没有正在运行的会话 ${SESSION_ARG}。先把机器开出来，再运行本脚本。"
        fi
        exit 1
    fi
    if [[ ${#SESS_NAMES[@]} -eq 0 ]]; then
        if [[ "$UI_LANG" == "en" ]]; then
            err "No VM is running. Open one first, then run this again."
        else
            err "现在没有正在运行的机器。先开机，再运行本脚本。"
        fi
        exit 1
    fi
    if [[ ${#SESS_NAMES[@]} -eq 1 ]]; then
        apply_session_line "${SESS_LINES[0]}"
        return
    fi
    for i in "${!SESS_LINES[@]}"; do
        if [[ "${SESS_LINES[$i]}" != *"Hardware: CPU"* ]]; then
            gpu_count=$((gpu_count + 1))
            gpu_index=$i
        fi
    done
    if [[ "$gpu_count" == 1 ]]; then
        apply_session_line "${SESS_LINES[$gpu_index]}"
        return
    fi
    echo
    if [[ "$UI_LANG" == "en" ]]; then
        echo "=== Running VMs ==="
    else
        echo "=== 正在运行的机器 ==="
    fi
    for i in "${!SESS_NAMES[@]}"; do
        echo "  $((i + 1))) ${SESS_NAMES[$i]}"
        echo "      ${SESS_LINES[$i]}"
    done
    if [[ "$UI_LANG" == "en" ]]; then
        echo "  0) Quit"
        choice=$(ask "Which VM should be initialized")
    else
        echo "  0) 退出"
        choice=$(ask "初始化哪一台")
    fi
    if [[ "$choice" == "0" || "$choice" == "q" || "$choice" == "Q" ]]; then
        exit 0
    fi
    if [[ "$choice" =~ ^[0-9]+$ ]] && (( choice >= 1 && choice <= ${#SESS_NAMES[@]} )); then
        apply_session_line "${SESS_LINES[$((choice - 1))]}"
        return
    fi
    for i in "${!SESS_NAMES[@]}"; do
        if [[ "${SESS_NAMES[$i]}" == "$choice" ]]; then
            apply_session_line "${SESS_LINES[$i]}"
            return
        fi
    done
    if [[ "$UI_LANG" == "en" ]]; then
        err "No such VM: $choice"
    else
        err "没有这台机器: $choice"
    fi
    exit 1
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
    if [[ "$DIR" != "$CONFIG_DIR" ]]; then
        copy_colab_files "$DIR" "$CONFIG_DIR"
    fi
    cat >"${HOME}/.local/bin/colab-code" <<EOF
#!/bin/bash
exec bash "${CONFIG_DIR}/code.sh" "\$@"
EOF
    chmod 755 "${HOME}/.local/bin/colab-code" "$CONFIG_DIR"/*.sh
    if [[ -f "$CONFIG_DIR/alloc.py" ]]; then
        chmod 755 "$CONFIG_DIR/alloc.py"
    fi
}

if [[ -t 0 && "$LANG_SET" == 0 && -z "$MODEL_ARG" && "$INSTALL_ALL" == 0 ]]; then
    echo
    echo "=== Language / 语言 ==="
    echo "  1) 中文"
    echo "  2) English"
    echo "  0) 退出 / Quit"
    choice=$(ask "选择 / Choose" "1")
    case "$choice" in
        0|q|Q|quit|exit) exit 0 ;;
        2|en|EN|english|English) UI_LANG=en ;;
        *) UI_LANG=zh ;;
    esac
fi

setup_proxy
ensure_colab
ensure_key
mkdir -p "$CONFIG_DIR"
pick_session

# 会话行里已经有显卡时，以那张卡为准。不要用开机前猜的显存把默认模型盖掉。
if [[ "${GPU_KNOWN:-0}" != 1 ]]; then
    if [[ -n "$GPU_ARG" ]]; then
        GPU=$(printf '%s' "$GPU_ARG" | tr '[:lower:]' '[:upper:]')
        VRAM=$(gpu_vram "$GPU")
    fi
    if [[ -n "$VRAM_ARG" ]]; then
        VRAM=$VRAM_ARG
    fi
    if [[ -z "${GPU:-}" ]]; then
        GPU=${GPU_ARG:-T4}
        VRAM=$(gpu_vram "$GPU")
    fi
fi
if [[ "$GPU" == A100 ]]; then
    if measured=$(detect_a100_vram) && [[ -n "$measured" ]]; then
        VRAM=$measured
    elif [[ "$UI_LANG" == en ]]; then
        warn "Could not read A100 VRAM. Using ${VRAM} GB for model selection."
    else
        warn "无法读取 A100 实际显存，暂按 ${VRAM} GB 筛选模型。"
    fi
fi
if [[ -n "$CTX_ARG" ]]; then
    CTX=$CTX_ARG
elif (( VRAM >= 40 )); then
    CTX=16384
else
    CTX=8192
fi

if [[ "$INSTALL_ALL" == 1 ]]; then
    refresh_visible
    if [[ ${#visible_tags[@]} -eq 0 ]]; then
        if [[ "$UI_LANG" == "en" ]]; then
            err "No recommended model fits this machine"
        else
            err "这台机器没有放得下的推荐模型"
        fi
        exit 1
    fi
    CHOSEN=("${visible_tags[@]}")
elif [[ -n "$MODEL_ARG" ]]; then
    refresh_visible
    parse_model_choice "$MODEL_ARG"
elif [[ -t 0 ]]; then
    choose_models
else
    refresh_visible
    rec=$(recommend_tag)
    promote_recommended "$rec"
    if [[ ${#visible_tags[@]} -eq 0 ]]; then
        if [[ "$UI_LANG" == "en" ]]; then
            err "No recommended model fits this machine"
        else
            err "这台机器没有放得下的推荐模型"
        fi
        exit 1
    fi
    if [[ "${visible_tags[0]}" != "$rec" ]]; then
        rec="${visible_tags[0]}"
    fi
    if [[ "$UI_LANG" == "en" ]]; then
        info "No terminal. Installing the default for this ${GPU}: ${rec}"
    else
        info "没有终端，按这台 ${GPU} 的默认模型安装: ${rec}"
    fi
    parse_model_choice "$rec"
fi

if [[ "$UI_LANG" == "en" ]]; then
    info "Session ${SESSION}, GPU ${GPU} (${VRAM}GB), context ${CTX}"
    info "Models: ${CHOSEN[*]}"
else
    info "会话 ${SESSION}，显卡 ${GPU}（${VRAM}GB），上下文 ${CTX}"
    info "模型: ${CHOSEN[*]}"
fi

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
printf '%s\n' 'import subprocess; subprocess.run(["bash", "/tmp/remote-init.sh"], check=True)' | "$COLAB_BIN" exec -s "$SESSION" --timeout 0

RESULT=$(mktemp)
if ! "$COLAB_BIN" download -s "$SESSION" /tmp/google-colab-result.env "$RESULT" >/dev/null; then
    rm -f "$RESULT"
    if [[ "$UI_LANG" == "en" ]]; then
        err "The VM finished, but the result file could not be downloaded."
    else
        err "机器上的安装跑完了，但没有取回结果文件。"
    fi
    exit 1
fi
if ! load_model_result "$RESULT"; then
    rm -f "$RESULT"
    err "虚拟机模型配置无效 / Invalid model result from the VM"
    exit 1
fi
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
    echo "The VM is wiped after about 24 hours. If you are already logged in, run:"
    echo "  bash <(curl -fsSL https://raw.githubusercontent.com/doubleDimple/shell-tools/master/google-colab/remote-init.sh)"
    echo "From this Mac, while the VM is still up:"
    echo "  bash ${CONFIG_DIR}/init.sh"
    echo "If it is gone, open another one with:"
    echo "  bash ${CONFIG_DIR}/setup.sh"
else
    echo -e "${BOLD}${BRIGHT_GREEN}============================================${NC}"
    echo -e "${BOLD}${BRIGHT_GREEN}  ★  初始化完成    ${GPU}  ${VRAM}GB  会话 ${SESSION}${NC}"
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
    echo "这台机器大约 24 小时后会被清掉。已经登录机器就执行:"
    echo "  bash <(curl -fsSL https://raw.githubusercontent.com/doubleDimple/shell-tools/master/google-colab/remote-init.sh)"
    echo "还在 Mac 上、机器还开着就执行:"
    echo "  bash ${CONFIG_DIR}/init.sh"
    echo "机器没了就重新开机:"
    echo "  bash ${CONFIG_DIR}/setup.sh"
fi
