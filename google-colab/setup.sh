#!/usr/bin/env bash
# 一个入口。自己判断是在 Colab GPU 上，还是在外面的电脑上，然后打开配置界面。
# 方向键选择，回车确认。快速配置直接安装 Hermes。智能体用这台 GPU 上的模型。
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
    for f in lib.sh setup.sh init.sh remote-init.sh code.sh alloc.py bot.sh hermes.sh bot.py README.md; do
        curl -fsSL -o "$DIR/$f" "$BASE/$f"
    done
    chmod 755 "$DIR/setup.sh" "$DIR/init.sh" "$DIR/code.sh" "$DIR/remote-init.sh" "$DIR/alloc.py" "$DIR/bot.sh" "$DIR/hermes.sh"
    exec bash "$DIR/setup.sh" "$@"
fi
# 安装要跑很久。若这时改了正在执行的脚本，bash 会读到半截引号然后报 unexpected EOF。
# 先复制到临时目录再执行，后面的修改不影响这一次。
if [[ -z "${COLAB_SETUP_SNAPSHOT:-}" ]]; then
    snap=$(mktemp -d "${TMPDIR:-/tmp}/google-colab-setup.XXXXXX")
    cp "$DIR/lib.sh" "$DIR/setup.sh" "$DIR/init.sh" "$DIR/remote-init.sh" "$DIR/code.sh" "$DIR/alloc.py" "$DIR/bot.sh" "$DIR/hermes.sh" "$DIR/bot.py" "$snap/"
    if [[ -f "$DIR/README.md" ]]; then
        cp "$DIR/README.md" "$snap/"
    fi
    chmod 755 "$snap/setup.sh" "$snap/init.sh" "$snap/code.sh" "$snap/remote-init.sh" "$snap/alloc.py" "$snap/bot.sh" "$snap/hermes.sh"
    export COLAB_SETUP_SNAPSHOT=1
    exec bash "$snap/setup.sh" "$@"
fi
# shellcheck disable=SC1091
source "$DIR/lib.sh"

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

不带参数时先判断环境，再进入配置界面：方向键选择，回车确认。
With no arguments it detects where it is running, then opens the setup screen.
--gpu、--model、--all 会跳过配置界面，按参数直接安装。
--gpu, --model, and --all skip the setup screen and install from the arguments.
--model 可以写多个，用逗号分隔，例如 qwen3:14b,qwen2.5-coder:14b。
--model accepts several tags separated by commas.
--all 安装当前这台机器放得下的全部模型。
--all installs every model that fits on the machine that was actually opened.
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
    if [[ "$UI_LANG" == "en" ]]; then
        echo "After this VM is up, you choose a model. Enter installs the default for the GPU Google actually assigns."
    else
        echo "机器开出来后会按实际显卡列模型。直接回车就是这张卡的默认模型。"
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
    SESS_SSH=()
    SESS_LABELS=()
    local raw line name endpoint hw
    raw=$("$COLAB_BIN" sessions 2>/dev/null || true)
    while IFS= read -r line; do
        [[ "$line" == \[* ]] || continue
        name=${line%%]*}
        name=${name#\[}
        [[ -n "$name" ]] || continue
        endpoint=${line#*] }
        endpoint=${endpoint%%|*}
        endpoint=$(printf '%s' "$endpoint" | awk '{$1=$1; print}')
        hw=$(printf '%s\n' "$line" | sed -n 's/.*Hardware: \([^|]*\).*/\1/p')
        hw=$(printf '%s' "$hw" | awk '{$1=$1; print}')
        [[ -n "$hw" ]] || hw="?"
        if [[ "$name" == "?" ]]; then
            # 服务器上有机器，但本机没有登录信息。colab ssh 进不去，不列出来就没法关掉，新机器也开不了。
            [[ -n "$endpoint" ]] || continue
            SESS_NAMES+=("$endpoint")
            SESS_SSH+=(0)
            if [[ "$UI_LANG" == "en" ]]; then
                SESS_LABELS+=("unnamed ${hw}")
            else
                SESS_LABELS+=("未命名 ${hw}")
            fi
        else
            SESS_NAMES+=("$name")
            SESS_SSH+=(1)
            SESS_LABELS+=("$name")
        fi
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
    local confirm id failed=0
    if [[ "$UI_LANG" == "en" ]]; then
        confirm="Stop all ${#SESS_NAMES[@]} VMs? Their disks will be wiped"
    else
        confirm="终止全部 ${#SESS_NAMES[@]} 台？这些机器的磁盘都会清掉"
    fi
    ask_yn "$confirm" "n" || return
    for id in "${SESS_NAMES[@]}"; do
        if ! "$COLAB_BIN" stop -s "$id"; then
            failed=1
        fi
    done
    if [[ "$failed" == 0 ]]; then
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
            if [[ "${SESS_SSH[$i]}" == 1 ]]; then
                if [[ "$UI_LANG" == "en" ]]; then
                    echo "  $((i + 1))) connect ${SESS_LABELS[$i]}"
                else
                    echo "  $((i + 1))) 连接 ${SESS_LABELS[$i]}"
                fi
            else
                if [[ "$UI_LANG" == "en" ]]; then
                    echo "  $((i + 1))) ${SESS_LABELS[$i]} (no SSH login, can only be stopped)"
                else
                    echo "  $((i + 1))) ${SESS_LABELS[$i]}（命令行进不去，只能终止）"
                fi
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
        if [[ ${#SESS_NAMES[@]} -eq 1 && "${SESS_SSH[0]}" == 1 && "${SESS_LINES[0]}" != *"Hardware: CPU"* ]]; then
            choice=$(ask "$prompt" "1")
        else
            # 只剩 CPU，或有一台命令行进不去的机器时，回车应该去新开，而不是连上那台 CPU。
            choice=$(ask "$prompt" "n")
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
                    if [[ "${SESS_SSH[$i]}" != 1 ]]; then
                        if [[ "$UI_LANG" == "en" ]]; then
                            warn "${SESS_LABELS[$i]} has no SSH login. Stop it with k or a, then choose n to start a new VM."
                        else
                            warn "${SESS_LABELS[$i]} 没有登录信息，colab ssh 进不去。先用 k 或 a 关掉，再选 n 新开。"
                        fi
                        continue
                    fi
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

# Linux 上的 Colab 虚拟机有 /content。再加显卡或 Colab 自己的标记，避免把普通 Linux 当成 GPU。
on_gpu_vm() {
    [[ "$(uname -s)" == "Linux" ]] || return 1
    [[ -d /content ]] || return 1
    [[ -e /dev/nvidia0 || -n "${COLAB_RELEASE_TAG:-}" || -d /usr/lib64-nvidia ]]
}

show_menu_box() {
    python3 - "$@" <<'PY'
import sys
title = sys.argv[1]
rows = [("title", "  " + title), ("rule", "")]
for line in sys.argv[2:]:
    if line == "-":
        rows.append(("gap", ""))
    elif line.startswith("!"):
        rows.append(("warn", "  " + line[1:]))
    elif line[:1].isdigit():
        rows.append(("cmd", "  " + line))
    else:
        rows.append(("text", "  " + line))

def dw(text):
    return sum(2 if ord(ch) > 0x2E80 else 1 for ch in text)

inner = max([dw(text) for _, text in rows] + [42])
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
    color = {"title": green, "warn": yellow, "cmd": cyan, "text": dim}.get(kind, "")
    print(f"{green}│{off}{color}{pad(text)}{off}{green}│{off}")
print(f"{green}└{bar}┘{off}")
PY
}

require_sibling() {
    local name="$1"
    if [[ -f "$DIR/$name" ]]; then
        return 0
    fi
    if [[ "$UI_LANG" == "en" ]]; then
        err "Missing ${DIR}/${name}"
    else
        err "找不到 ${DIR}/${name}"
    fi
    return 1
}

write_env_template() {
    local file="$1"
    cat >"$file" <<'EOF'
# Telegram 只填 TG_BOT_TOKEN 就能私聊。TG_ALLOWED_IDS 留空则谁私聊都回复。
# 企业微信必须填 BotID 和 Secret。WECOM_ALLOWED_IDS 留空时只回 userid，不调用模型。
# 不要把这个文件提交到仓库。
OLLAMA_MODEL=
TG_BOT_TOKEN=
TG_ALLOWED_IDS=
WECOM_BOT_ID=
WECOM_BOT_SECRET=
WECOM_ALLOWED_IDS=
EOF
    chmod 600 "$file"
}

env_file_ok() {
    python3 - "$1" <<'PY'
import sys
try:
    text = open(sys.argv[1], encoding="utf-8").read()
except FileNotFoundError:
    raise SystemExit(1)
raise SystemExit(0 if "TG_BOT_TOKEN=" in text else 1)
PY
}

env_key_set() {
    python3 - "$1" "$2" <<'PY'
import sys
path, key = sys.argv[1], sys.argv[2]
try:
    lines = open(path, encoding="utf-8").read().splitlines()
except FileNotFoundError:
    raise SystemExit(1)
prefix = key + "="
for line in lines:
    if line.startswith(prefix) and line[len(prefix):].strip():
        raise SystemExit(0)
raise SystemExit(1)
PY
}

update_env_file() {
    local file="$1" updates="" key value
    shift
    while [[ $# -ge 2 ]]; do
        key="$1"
        value="$2"
        updates+="${key}=${value}"$'\n'
        shift 2
    done
    COLAB_ENV_UPDATES="$updates" python3 - "$file" <<'PY'
import os
import sys
path = sys.argv[1]
updates = {}
for line in os.environ.get("COLAB_ENV_UPDATES", "").splitlines():
    if "=" not in line:
        continue
    key, value = line.split("=", 1)
    if key:
        updates[key] = value
try:
    with open(path, encoding="utf-8") as handle:
        existing = handle.read().splitlines()
except FileNotFoundError:
    existing = []
seen = set()
out = []
for line in existing:
    stripped = line.lstrip()
    if not stripped or stripped.startswith("#") or "=" not in line:
        out.append(line)
        continue
    key = line.split("=", 1)[0]
    if key in updates:
        out.append(key + "=" + updates[key])
        seen.add(key)
    else:
        out.append(line)
for key, value in updates.items():
    if key not in seen:
        out.append(key + "=" + value)
with open(path, "w", encoding="utf-8") as handle:
    handle.write("\n".join(out) + "\n")
os.chmod(path, 0o600)
PY
}

prompt_secret() {
    local __name="$1" __prompt="$2" __value
    if [[ "$UI_LANG" == "en" ]]; then
        read -r -s -p "${__prompt} (input hidden): " __value
    else
        read -r -s -p "${__prompt}（输入不显示）: " __value
    fi
    printf '\n'
    printf -v "$__name" '%s' "$__value"
}

say_hermes_warning() {
    if [[ "$UI_LANG" == "en" ]]; then
        echo "Anyone who knows this bot username can make it run commands on the VM."
        echo "A 32B model with context 64000 may not fit in 40GB. Use qwen3:14b if it does not."
        echo "Do not let the simple bot use the same token at the same time."
    else
        echo "谁知道这个机器人用户名，谁都能让它在这台虚拟机上执行命令。"
        echo "32B 配 64000 上下文，在 40GB 上可能放不下。放不下就改用 qwen3:14b。"
        echo "不要和简单聊天机器人同时占用同一个 token。"
    fi
}

# 返回 0 表示写入了新 token，2 表示原来就有，1 表示取消。
ask_hermes_token() {
    local file="$1" token
    if env_key_set "$file" TG_BOT_TOKEN; then
        if [[ "$UI_LANG" == "en" ]]; then
            info "A Telegram token is already in the config."
        else
            info "配置里已经有 Telegram token。"
        fi
        return 2
    fi
    say_hermes_warning
    prompt_secret token "TG_BOT_TOKEN"
    if [[ -z "$token" ]]; then
        if [[ "$UI_LANG" == "en" ]]; then
            err "The token is empty."
        else
            err "token 是空的。"
        fi
        return 1
    fi
    update_env_file "$file" TG_BOT_TOKEN "$token"
}

# 返回 0 表示写入了新凭据，2 表示用现有配置，1 表示取消。
ask_simple_bot_secrets() {
    local file="$1" choice="" token bot_id bot_secret ids usable=0
    if env_key_set "$file" TG_BOT_TOKEN; then
        usable=1
        if [[ "$UI_LANG" == "en" ]]; then
            info "A Telegram token is already in the config."
        else
            info "配置里已经有 Telegram token。"
        fi
    fi
    if env_key_set "$file" WECOM_BOT_ID && env_key_set "$file" WECOM_BOT_SECRET; then
        usable=1
        if [[ "$UI_LANG" == "en" ]]; then
            info "WeCom credentials are already in the config."
        else
            info "配置里已经有企业微信凭据。"
        fi
    fi
    if [[ "$UI_LANG" == "en" ]]; then
        echo "The simple bot only forwards chat. It does not run commands."
        echo "Personal WeChat is not connected. An empty WeCom allowlist only returns the userid."
        echo "  1) Telegram"
        echo "  2) WeCom"
        echo "  3) Both"
        if [[ "$usable" == 1 ]]; then
            read -r -p "Choose, or press Enter to keep the current config: " choice
            if [[ -z "$choice" ]]; then
                return 2
            fi
        else
            choice=$(ask "Choose")
        fi
    else
        echo "简单聊天机器人只把消息转给模型，不在机器上执行命令。"
        echo "个人微信不接入。企业微信允许名单留空时，只回 userid，不调用模型。"
        echo "  1) Telegram"
        echo "  2) 企业微信"
        echo "  3) 两个都填"
        if [[ "$usable" == 1 ]]; then
            read -r -p "选择，直接回车就用现有配置安装: " choice
            if [[ -z "$choice" ]]; then
                return 2
            fi
        else
            choice=$(ask "选择")
        fi
    fi
    case "$choice" in
        0|q|Q) return 1 ;;
        1|2|3) ;;
        *)
            if [[ "$UI_LANG" == "en" ]]; then
                err "No such option: ${choice}"
            else
                err "没有这个选项: ${choice}"
            fi
            return 1
            ;;
    esac
    if [[ "$choice" == "1" || "$choice" == "3" ]]; then
        prompt_secret token "TG_BOT_TOKEN"
        if [[ -z "$token" ]]; then
            if [[ "$UI_LANG" == "en" ]]; then
                err "The token is empty."
            else
                err "token 是空的。"
            fi
            return 1
        fi
        update_env_file "$file" TG_BOT_TOKEN "$token"
        unset token
    fi
    if [[ "$choice" == "2" || "$choice" == "3" ]]; then
        prompt_secret bot_id "WECOM_BOT_ID"
        prompt_secret bot_secret "WECOM_BOT_SECRET"
        if [[ -z "$bot_id" || -z "$bot_secret" ]]; then
            unset bot_id bot_secret
            if [[ "$UI_LANG" == "en" ]]; then
                err "The WeCom Bot ID or Secret is empty."
            else
                err "企业微信 BotID 或 Secret 是空的。"
            fi
            return 1
        fi
        if [[ "$UI_LANG" == "en" ]]; then
            read -r -p "Allowed WeCom userids, comma-separated. Enter replies with the userid only: " ids
        else
            read -r -p "允许的企业微信 userid，逗号分隔。直接回车则先只回 userid: " ids
        fi
        update_env_file "$file" WECOM_BOT_ID "$bot_id" WECOM_BOT_SECRET "$bot_secret" WECOM_ALLOWED_IDS "$ids"
        unset bot_id bot_secret ids
    fi
}

colab_upload_quiet() {
    local session="$1" src="$2" dest="$3" log
    log=$(mktemp)
    if ! "$COLAB_BIN" upload -s "$session" "$src" "$dest" >"$log" 2>&1; then
        cat "$log" >&2
        rm -f "$log"
        return 1
    fi
    rm -f "$log"
}

# 下载虚拟机上的配置。没有文件时在本地写一份空模板，并把 changed 设为 1。
fetch_remote_env() {
    local session="$1" file="$2"
    REMOTE_ENV_CHANGED=0
    if "$COLAB_BIN" download -s "$session" /root/colab-bot.env "$file" >/dev/null 2>&1 && env_file_ok "$file"; then
        chmod 600 "$file"
        return 0
    fi
    write_env_template "$file"
    REMOTE_ENV_CHANGED=1
}

push_remote_env() {
    local session="$1" file="$2"
    if [[ "$REMOTE_ENV_CHANGED" != 1 ]]; then
        rm -f "$file"
        return 0
    fi
    if [[ "$UI_LANG" == "en" ]]; then
        info "Uploading the bot config"
    else
        info "上传机器人配置"
    fi
    if ! colab_upload_quiet "$session" "$file" /root/colab-bot.env; then
        rm -f "$file"
        if [[ "$UI_LANG" == "en" ]]; then
            err "Could not upload the bot config"
        else
            err "机器人配置上传失败"
        fi
        return 1
    fi
    rm -f "$file"
    printf '%s\n' '!chmod 600 /root/colab-bot.env' | "$COLAB_BIN" exec -s "$session" --timeout 60
}

choose_running_session() {
    local i choice n=0 indexes=()
    load_session_lines
    for i in "${!SESS_NAMES[@]}"; do
        if [[ "${SESS_SSH[$i]}" == 1 ]]; then
            indexes+=("$i")
        fi
    done
    if [[ ${#indexes[@]} -eq 0 ]]; then
        if [[ "$UI_LANG" == "en" ]]; then
            err "No VM can be logged into. Open one first."
        else
            err "现在没有可以登录的机器。先开机并安装模型。"
        fi
        return 1
    fi
    if [[ ${#indexes[@]} -eq 1 ]]; then
        apply_session_line "${SESS_LINES[${indexes[0]}]}"
        return 0
    fi
    echo
    if [[ "$UI_LANG" == "en" ]]; then
        echo "=== Running VMs ==="
    else
        echo "=== 正在运行的机器 ==="
    fi
    for i in "${indexes[@]}"; do
        n=$((n + 1))
        echo "  ${n}) ${SESS_LABELS[$i]}"
        echo "      ${SESS_LINES[$i]}"
    done
    if [[ "$UI_LANG" == "en" ]]; then
        echo "  0) Back"
        choice=$(ask "Which VM")
    else
        echo "  0) 返回"
        choice=$(ask "哪一台")
    fi
    if [[ "$choice" == "0" || "$choice" == "q" || "$choice" == "Q" ]]; then
        return 1
    fi
    if [[ "$choice" =~ ^[0-9]+$ ]] && (( choice >= 1 && choice <= ${#indexes[@]} )); then
        apply_session_line "${SESS_LINES[${indexes[$((choice - 1))]}]}"
        return 0
    fi
    for i in "${indexes[@]}"; do
        if [[ "${SESS_NAMES[$i]}" == "$choice" ]]; then
            apply_session_line "${SESS_LINES[$i]}"
            return 0
        fi
    done
    if [[ "$UI_LANG" == "en" ]]; then
        err "No such VM: ${choice}"
    else
        err "没有这台机器: ${choice}"
    fi
    return 1
}

install_hermes_local() {
    local status=0
    require_sibling hermes.sh || return 1
    if [[ ! -w /root ]]; then
        if [[ "$UI_LANG" == "en" ]]; then
            err "root is required to write /root/colab-bot.env"
        else
            err "需要 root 才能写 /root/colab-bot.env"
        fi
        return 1
    fi
    if [[ ! -f /root/colab-bot.env ]]; then
        write_env_template /root/colab-bot.env
    fi
    chmod 600 /root/colab-bot.env
    ask_hermes_token /root/colab-bot.env || status=$?
    if [[ "$status" != 0 && "$status" != 2 ]]; then
        return 1
    fi
    if [[ -n "${WIZARD_MODEL:-}" ]]; then
        update_env_file /root/colab-bot.env HERMES_MODEL "$WIZARD_MODEL"
    fi
    if [[ "$UI_LANG" == "en" ]]; then
        info "Installing Hermes. This takes a few minutes."
    else
        info "开始安装 Hermes。这一步要几分钟。"
    fi
    bash "$DIR/hermes.sh" --daemon
}

install_bot_local() {
    local status=0
    require_sibling bot.sh || return 1
    require_sibling bot.py || return 1
    if [[ ! -w /root ]]; then
        if [[ "$UI_LANG" == "en" ]]; then
            err "root is required to write /root/colab-bot.env"
        else
            err "需要 root 才能写 /root/colab-bot.env"
        fi
        return 1
    fi
    if [[ ! -f /root/colab-bot.env ]]; then
        write_env_template /root/colab-bot.env
    fi
    chmod 600 /root/colab-bot.env
    ask_simple_bot_secrets /root/colab-bot.env || status=$?
    if [[ "$status" != 0 && "$status" != 2 ]]; then
        return 1
    fi
    if [[ -n "${WIZARD_MODEL:-}" ]]; then
        update_env_file /root/colab-bot.env OLLAMA_MODEL "$WIZARD_MODEL"
    fi
    if [[ "$UI_LANG" == "en" ]]; then
        info "Starting the chat bot."
    else
        info "开始安装聊天机器人。"
    fi
    bash "$DIR/bot.sh" --daemon
}

enter_chat_local() {
    if [[ -x /usr/local/bin/chat ]]; then
        exec /usr/local/bin/chat
    fi
    if [[ "$UI_LANG" == "en" ]]; then
        err "chat is not installed yet. Install a model first."
    else
        err "还没有 chat。先安装模型。"
    fi
    return 1
}

install_models_remote() {
    choose_running_session || return 0
    bash "$DIR/init.sh" --session "$SESSION" --lang "$UI_LANG" || true
}

install_hermes_remote() {
    local tmp status=0
    if [[ "${WIZARD_SESSION:-}" != 1 ]]; then
        choose_running_session || return 0
    fi
    require_sibling hermes.sh || return 0
    tmp=$(mktemp)
    chmod 600 "$tmp"
    fetch_remote_env "$SESSION" "$tmp"
    ask_hermes_token "$tmp" || status=$?
    if [[ "$status" != 0 && "$status" != 2 ]]; then
        rm -f "$tmp"
        return 0
    fi
    if [[ "$status" == 0 || -n "${WIZARD_MODEL:-}" ]]; then
        REMOTE_ENV_CHANGED=1
    fi
    if [[ -n "${WIZARD_MODEL:-}" ]]; then
        update_env_file "$tmp" HERMES_MODEL "$WIZARD_MODEL"
    fi
    push_remote_env "$SESSION" "$tmp" || return 0
    if [[ "$UI_LANG" == "en" ]]; then
        info "Uploading Hermes"
    else
        info "上传 Hermes"
    fi
    if ! colab_upload_quiet "$SESSION" "$DIR/hermes.sh" /tmp/hermes.sh; then
        if [[ "$UI_LANG" == "en" ]]; then
            err "Could not upload Hermes"
        else
            err "Hermes 上传失败"
        fi
        return 0
    fi
    if [[ "$UI_LANG" == "en" ]]; then
        info "Installing Hermes on ${SESSION}. This takes a few minutes."
    else
        info "在 ${SESSION} 上安装 Hermes。这一步要几分钟。"
    fi
    printf '%s\n' '!bash /tmp/hermes.sh --daemon' | "$COLAB_BIN" exec -s "$SESSION" --timeout 0
}

install_bot_remote() {
    local tmp status=0
    if [[ "${WIZARD_SESSION:-}" != 1 ]]; then
        choose_running_session || return 0
    fi
    require_sibling bot.sh || return 0
    require_sibling bot.py || return 0
    tmp=$(mktemp)
    chmod 600 "$tmp"
    fetch_remote_env "$SESSION" "$tmp"
    ask_simple_bot_secrets "$tmp" || status=$?
    if [[ "$status" != 0 && "$status" != 2 ]]; then
        rm -f "$tmp"
        return 0
    fi
    if [[ "$status" == 0 || -n "${WIZARD_MODEL:-}" ]]; then
        REMOTE_ENV_CHANGED=1
    fi
    if [[ -n "${WIZARD_MODEL:-}" ]]; then
        update_env_file "$tmp" OLLAMA_MODEL "$WIZARD_MODEL"
    fi
    push_remote_env "$SESSION" "$tmp" || return 0
    if [[ "$UI_LANG" == "en" ]]; then
        info "Uploading the chat bot"
    else
        info "上传聊天机器人"
    fi
    if ! colab_upload_quiet "$SESSION" "$DIR/bot.sh" /tmp/bot.sh \
        || ! colab_upload_quiet "$SESSION" "$DIR/bot.py" /tmp/bot.py; then
        if [[ "$UI_LANG" == "en" ]]; then
            err "Could not upload the chat bot"
        else
            err "聊天机器人上传失败"
        fi
        return 0
    fi
    if [[ "$UI_LANG" == "en" ]]; then
        info "Starting the chat bot on ${SESSION}."
    else
        info "在 ${SESSION} 上安装聊天机器人。"
    fi
    printf '%s\n' '!bash /tmp/bot.sh --daemon' | "$COLAB_BIN" exec -s "$SESSION" --timeout 0
}

edit_local_code() {
    local proj
    if [[ ! -f "$CONFIG_FILE" ]]; then
        if [[ "$UI_LANG" == "en" ]]; then
            err "No model is configured yet. Open a VM, or install models on a running one."
        else
            err "还没有装过模型。先开机，或给已经开着的机器安装模型。"
        fi
        return 0
    fi
    if [[ "$UI_LANG" == "en" ]]; then
        proj=$(ask "Project directory" "$PWD")
    else
        proj=$(ask "项目目录" "$PWD")
    fi
    proj=${proj/#\~/$HOME}
    if [[ ! -d "$proj" ]]; then
        if [[ "$UI_LANG" == "en" ]]; then
            err "No such directory: ${proj}"
        else
            err "没有这个目录: ${proj}"
        fi
        return 0
    fi
    ( cd "$proj" && bash "$DIR/code.sh" ) || true
}

show_sessions_detail() {
    local i
    show_runtime_status
    echo
    if [[ ${#SESS_LINES[@]} -eq 0 ]]; then
        return 0
    fi
    for i in "${!SESS_LINES[@]}"; do
        echo "  ${SESS_LINES[$i]}"
    done
}

stop_from_panel() {
    load_session_lines
    if [[ ${#SESS_NAMES[@]} -eq 0 ]]; then
        if [[ "$UI_LANG" == "en" ]]; then
            err "No VM is running."
        else
            err "现在没有正在运行的机器。"
        fi
        return 0
    fi
    stop_one_session || true
}

# 方向键全屏菜单。结果是从 0 开始的序号，q 或 Esc 返回 -1。
wizard_choose() {
    local section="$1" description="$2" result selected="" choice n=1 hint
    shift 2
    if [[ $# -eq 0 ]]; then
        printf '%s\n' "-1"
        return 0
    fi
    if [[ "$UI_LANG" == "en" ]]; then
        hint="up/down move    Enter confirm    q back"
    else
        hint="↑↓ 移动    回车确认    q 返回"
    fi
    result=$(mktemp)
    python3 - "$result" "$section" "$hint" "$description" "$@" <<'PY' || true
import curses
import locale
import os
import sys

locale.setlocale(locale.LC_ALL, "")
result_path, section, hint, description = sys.argv[1:5]
choices = sys.argv[5:]
selected = -2

def draw(stdscr):
    curses.curs_set(0)
    try:
        curses.use_default_colors()
    except curses.error:
        pass
    if curses.has_colors():
        curses.init_pair(1, curses.COLOR_MAGENTA, -1)
        curses.init_pair(2, curses.COLOR_CYAN, -1)
        curses.init_pair(3, curses.COLOR_YELLOW, -1)
    mag = curses.color_pair(1) if curses.has_colors() else 0
    cyn = (curses.color_pair(2) | curses.A_BOLD) if curses.has_colors() else curses.A_BOLD
    yel = (curses.color_pair(3) | curses.A_BOLD) if curses.has_colors() else curses.A_BOLD
    idx = 0
    while True:
        stdscr.erase()
        height, width = stdscr.getmaxyx()
        y = 1

        def add(text, attr=0, indent=0):
            nonlocal y
            if y >= height - 1:
                return
            room = max(1, width - indent - 1)
            try:
                stdscr.addnstr(y, indent, text, room, attr)
            except curses.error:
                pass
            y += 1

        title = "Colab Setup"
        inner = 57
        pad = max(0, inner - len(title))
        left = pad // 2
        right = pad - left
        add("┌" + "─" * inner + "┐", mag)
        add("│" + " " * left + title + " " * right + "│", mag)
        add("└" + "─" * inner + "┘", mag)
        y += 1
        add("◆ " + section, cyn)
        if description:
            y += 1
            for line in description.split("\n"):
                add(line, 0, 2)
        y += 1
        for i, choice in enumerate(choices):
            if i == idx:
                add("→  " + choice, yel, 2)
            else:
                add("   " + choice, 0, 2)
        y += 1
        add(hint, curses.A_DIM, 2)
        stdscr.refresh()
        key = stdscr.getch()
        if key in (curses.KEY_UP, ord("k")):
            idx = (idx - 1) % len(choices)
        elif key in (curses.KEY_DOWN, ord("j")):
            idx = (idx + 1) % len(choices)
        elif key in (10, 13, curses.KEY_ENTER):
            return idx
        elif key in (27, ord("q")):
            return -1

try:
    saved_out = os.dup(1)
    tty = os.open("/dev/tty", os.O_RDWR)
    os.dup2(tty, 0)
    os.dup2(tty, 1)
    try:
        selected = curses.wrapper(draw)
    finally:
        os.dup2(saved_out, 1)
        os.close(saved_out)
except KeyboardInterrupt:
    selected = -1
except Exception:
    selected = -2
with open(result_path, "w", encoding="utf-8") as handle:
    handle.write(str(selected) + "\n")
PY
    if [[ -s "$result" ]]; then
        selected=$(tr -d '[:space:]' <"$result" || true)
    fi
    rm -f "$result"
    if [[ "$selected" == "-1" || "$selected" =~ ^[0-9]+$ ]]; then
        printf '%s\n' "$selected"
        return 0
    fi
    echo >&2
    if [[ "$UI_LANG" == "en" ]]; then
        echo "◆ ${section}" >&2
    else
        echo "◆ ${section}" >&2
    fi
    if [[ -n "$description" ]]; then
        printf '%s\n' "$description" >&2
    fi
    for choice in "$@"; do
        echo "  ${n}) ${choice}" >&2
        n=$((n + 1))
    done
    if [[ "$UI_LANG" == "en" ]]; then
        echo "  0) Back" >&2
        choice=$(ask "Choose")
    else
        echo "  0) 返回" >&2
        choice=$(ask "选择")
    fi
    if [[ "$choice" == "0" || "$choice" == "q" || "$choice" == "Q" ]]; then
        printf '%s\n' "-1"
        return 0
    fi
    if [[ "$choice" =~ ^[0-9]+$ ]] && (( choice >= 1 && choice <= $# )); then
        printf '%s\n' "$((choice - 1))"
        return 0
    fi
    if [[ "$UI_LANG" == "en" ]]; then
        err "No such option: ${choice}"
    else
        err "没有这个选项: ${choice}"
    fi
    printf '%s\n' "-1"
}

wizard_pause() {
    local hold
    if [[ "$UI_LANG" == "en" ]]; then
        read -r -p "Press Enter to return to setup. " hold
    else
        read -r -p "按回车返回配置界面。 " hold
    fi
}

collect_model_names() {
    local raw="$1" name
    MODEL_NAMES=()
    while IFS= read -r name; do
        [[ -n "$name" && "$name" != *-code && "$name" == *:* ]] || continue
        MODEL_NAMES+=("$name")
    done <<<"$(printf '%s\n' "$raw" | awk 'NR>1 { print $1 }')"
}

promote_named_model() {
    local want="$1" name found=""
    local next=()
    [[ ${#MODEL_NAMES[@]} -gt 0 ]] || return 0
    for name in "${MODEL_NAMES[@]}"; do
        if [[ -z "$found" && "$name" == "$want" ]]; then
            found="$name"
        else
            next+=("$name")
        fi
    done
    if [[ -z "$found" ]]; then
        return 0
    fi
    if [[ ${#next[@]} -eq 0 ]]; then
        MODEL_NAMES=("$found")
    else
        MODEL_NAMES=("$found" "${next[@]}")
    fi
}

load_local_models() {
    local raw=""
    MODEL_NAMES=()
    if ! curl -sf --max-time 2 http://127.0.0.1:11434/api/version >/dev/null; then
        return 1
    fi
    raw=$(ollama list 2>/dev/null || true)
    collect_model_names "$raw"
    promote_named_model "qwen3:14b"
    [[ ${#MODEL_NAMES[@]} -gt 0 ]]
}

load_remote_models() {
    local raw=""
    MODEL_NAMES=()
    raw=$(printf '%s\n' '!ollama list' | "$COLAB_BIN" exec -s "$SESSION" --timeout 60 2>/dev/null || true)
    collect_model_names "$raw"
    promote_named_model "qwen3:14b"
    [[ ${#MODEL_NAMES[@]} -gt 0 ]]
}

model_is_listed() {
    local want="$1" name
    [[ ${#MODEL_NAMES[@]} -gt 0 ]] || return 1
    for name in "${MODEL_NAMES[@]}"; do
        [[ "$name" == "$want" ]] && return 0
    done
    return 1
}

install_wizard_model() {
    local tag="$1"
    require_sibling remote-init.sh || return 1
    if on_gpu_vm; then
        bash "$DIR/remote-init.sh" --model "$tag" --lang "$UI_LANG"
        return
    fi
    bash "$DIR/init.sh" --session "$SESSION" --model "$tag" --lang "$UI_LANG"
}

pick_wizard_model() {
    local where="$1" labels=() tags=() actions=() sel tag desc back
    MODEL_NAMES=()
    if [[ "$where" == "local" ]]; then
        load_local_models || true
    else
        load_remote_models || true
    fi
    if [[ ${#MODEL_NAMES[@]} -gt 0 ]]; then
        for tag in "${MODEL_NAMES[@]}"; do
            labels+=("$tag")
            tags+=("$tag")
            actions+=(use)
        done
    fi
    for tag in qwen3:14b qwen3:32b; do
        if ! model_is_listed "$tag"; then
            if [[ "$UI_LANG" == "en" ]]; then
                labels+=("Install ${tag}")
            else
                labels+=("安装 ${tag}")
            fi
            tags+=("$tag")
            actions+=(install)
        fi
    done
    if [[ "$UI_LANG" == "en" ]]; then
        labels+=("Back")
        desc=$'Enter uses the highlighted model.\nHermes on this GPU uses this model.'
    else
        labels+=("返回")
        desc=$'回车就是高亮的那个。\n这台 GPU 上的 Hermes 用这个模型。'
    fi
    sel=$(wizard_choose "模型" "$desc" "${labels[@]}")
    if [[ ! "$sel" =~ ^[0-9]+$ ]]; then
        return 1
    fi
    if (( sel < 0 || sel >= ${#labels[@]} )); then
        return 1
    fi
    back="${labels[$sel]}"
    if [[ "$back" == "返回" || "$back" == "Back" ]]; then
        return 1
    fi
    tag="${tags[$sel]}"
    if [[ "${actions[$sel]}" == "install" ]]; then
        install_wizard_model "$tag" || return 1
    fi
    WIZARD_MODEL="$tag"
}

wizard_pick_session() {
    local i sel n=0 indexes=() labels=()
    WIZARD_SESSION=0
    load_session_lines
    for i in "${!SESS_NAMES[@]}"; do
        if [[ "${SESS_SSH[$i]}" == 1 ]]; then
            indexes+=("$i")
            labels+=("${SESS_LABELS[$i]}")
        fi
    done
    if [[ ${#indexes[@]} -eq 0 ]]; then
        if [[ "$UI_LANG" == "en" ]]; then
            err "No VM can be logged into. Open one first."
        else
            err "现在没有可以登录的机器。先开机并安装模型。"
        fi
        return 1
    fi
    if [[ ${#indexes[@]} -eq 1 ]]; then
        apply_session_line "${SESS_LINES[${indexes[0]}]}"
        WIZARD_SESSION=1
        return 0
    fi
    if [[ "$UI_LANG" == "en" ]]; then
        sel=$(wizard_choose "Which GPU" "The setup is written to this VM." "${labels[@]}")
    else
        sel=$(wizard_choose "哪一台 GPU" "配置会写到这台机器上。" "${labels[@]}")
    fi
    if [[ ! "$sel" =~ ^[0-9]+$ ]]; then
        return 1
    fi
    if (( sel < 0 || sel >= ${#indexes[@]} )); then
        return 1
    fi
    apply_session_line "${SESS_LINES[${indexes[$sel]}]}"
    WIZARD_SESSION=1
}

hermes_quick_local() {
    WIZARD_MODEL=""
    pick_wizard_model local || return 1
    install_hermes_local
}

hermes_quick_remote() {
    WIZARD_MODEL=""
    WIZARD_SESSION=0
    wizard_pick_session || return 1
    pick_wizard_model remote || return 1
    install_hermes_remote
}

hermes_wizard_local() {
    local sel desc
    while true; do
        if [[ "$UI_LANG" == "en" ]]; then
            desc=$'This script is on the Colab GPU.\nHermes is installed here and uses the model on this GPU.\nTelegram needs only the bot token. Personal WeChat is not connected.'
            sel=$(wizard_choose "How should Hermes be installed?" "$desc" \
                "Quick setup — model and Hermes (recommended)" \
                "Quit")
        else
            desc=$'当前在 Colab GPU 上。\nHermes 装在这台机器上，用这里的模型。\nTelegram 只填 token。个人微信不接入。'
            sel=$(wizard_choose "怎样安装 Hermes？" "$desc" \
                "快速配置 — 模型 + Hermes（推荐）" \
                "退出")
        fi
        case "$sel" in
            0)
                if hermes_quick_local; then
                    exit 0
                fi
                wizard_pause
                ;;
            *) exit 0 ;;
        esac
    done
}

hermes_wizard_outside() {
    local sel desc has_vm=0
    load_session_lines
    if [[ ${#SESS_NAMES[@]} -gt 0 ]]; then
        has_vm=1
    fi
    while true; do
        if [[ "$UI_LANG" == "en" ]]; then
            desc=$'This is an outside computer. The GPU stays on Colab.\nHermes is installed on that GPU and uses the model there.\nTelegram needs only the bot token. Personal WeChat is not connected.'
            if [[ "$has_vm" == 1 ]]; then
                sel=$(wizard_choose "How should Hermes be installed?" "$desc" \
                    "Quick setup — model and Hermes (recommended)" \
                    "Open a GPU and install models" \
                    "Quit")
            else
                sel=$(wizard_choose "How should Hermes be installed?" "$desc" \
                    "Open a GPU and install models" \
                    "Quit")
            fi
        else
            desc=$'当前在外部电脑上。GPU 在 Colab 里。\nHermes 装到那台 GPU 上，用那台机器上的模型。\nTelegram 只填 token。个人微信不接入。'
            if [[ "$has_vm" == 1 ]]; then
                sel=$(wizard_choose "怎样安装 Hermes？" "$desc" \
                    "快速配置 — 模型 + Hermes（推荐）" \
                    "开机并安装模型" \
                    "退出")
            else
                sel=$(wizard_choose "怎样安装 Hermes？" "$desc" \
                    "开机并安装模型" \
                    "退出")
            fi
        fi
        if [[ "$has_vm" == 1 && "$sel" == 0 ]]; then
            if hermes_quick_remote; then
                exit 0
            fi
            wizard_pause
            continue
        fi
        if [[ "$has_vm" == 1 && "$sel" == 1 ]]; then
            LANG_SET=1
            return 0
        fi
        if [[ "$has_vm" == 0 && "$sel" == 0 ]]; then
            LANG_SET=1
            return 0
        fi
        exit 0
    done
}

run_on_gpu() {
    local args=()
    if [[ -t 0 && "$GPU_SET" == 0 && -z "$MODEL_ARG" && "$INSTALL_ALL" == 0 ]]; then
        hermes_wizard_local
        exit 0
    fi
    require_sibling remote-init.sh
    if [[ -n "$MODEL_ARG" ]]; then
        args+=(--model "$MODEL_ARG")
    fi
    if [[ "$INSTALL_ALL" == 1 ]]; then
        args+=(--all)
    fi
    if [[ "$LANG_SET" == 1 ]]; then
        args+=(--lang "$UI_LANG")
    fi
    # bash 3.2 在 set -u 下展开空数组会报 unbound variable。
    if [[ ${#args[@]} -eq 0 ]]; then
        exec bash "$DIR/remote-init.sh"
    fi
    exec bash "$DIR/remote-init.sh" "${args[@]}"
}

if on_gpu_vm; then
    run_on_gpu
fi

if [[ -t 0 && "$GPU_SET" == 0 && -z "$MODEL_ARG" && "$INSTALL_ALL" == 0 ]]; then
    prepare_colab
    hermes_wizard_outside
fi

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

if [[ -t 0 && "$GPU_SET" == 0 ]]; then
    choose_gpu
fi
CTX=8192
if (( VRAM >= 40 )); then
    CTX=16384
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

# 大卡走公开接口。网页那条排队接口命令行登不进去；旧的 colab new 对大卡大约 30 秒就 503。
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

# Google 暂时没有这张卡，或网关 502/503/504、分配超时。名额被旧机器占满不是这类失败。
allocation_retryable() {
    local log="$1"
    if allocation_blocked "$log"; then
        return 1
    fi
    grep -Eiq 'HTTP 50[234]|capacity|temporarily unavailable|timed out|NO_RUNTIMES' "$log"
}

allocation_blocked() {
    local log="$1"
    grep -Eiq 'Too many active sessions|precondition failed|Allocation refused' "$log"
}

# 旧机器占着名额时，关掉后再申请。关掉了返回 0。
offer_stop_then_retry() {
    local choice id
    load_session_lines
    echo
    if [[ "$UI_LANG" == "en" ]]; then
        warn "Google refused a new ${GPU} because other VMs are already running. This is not a capacity problem."
    else
        warn "不是容量不足。已经有别的机器开着，Google 拒绝再开一台 ${GPU}。"
    fi
    if [[ ${#SESS_NAMES[@]} -eq 0 ]]; then
        if [[ "$UI_LANG" == "en" ]]; then
            echo "No session is listed. Wait a minute and try again, or stop it in the browser."
        else
            echo "命令行列不出来。等一分钟再试，或在网页的「正在进行的会话」里终止。"
        fi
        return 1
    fi
    local i
    for i in "${!SESS_NAMES[@]}"; do
        echo "  $((i + 1))) ${SESS_LABELS[$i]}"
        echo "      ${SESS_LINES[$i]}"
    done
    if [[ "$UI_LANG" == "en" ]]; then
        echo "  1) Stop these VMs, then request ${GPU} again"
        echo "  0) Quit"
        choice=$(ask "Choose" "1")
    else
        echo "  1) 关掉这些机器，然后重新申请 ${GPU}"
        echo "  0) 退出"
        choice=$(ask "选择" "1")
    fi
    if [[ "$choice" == "0" || "$choice" == "q" || "$choice" == "Q" ]]; then
        return 1
    fi
    for id in "${SESS_NAMES[@]}"; do
        "$COLAB_BIN" stop -s "$id" || true
    done
    return 0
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
            warn "The command-line interface still cannot get ${GPU}. The website uses a different queue."
            if grep -q 'Terms of Service' "$log"; then
                warn "If this account is new, open https://colab.research.google.com/ and accept the Terms of Service, then continue."
            fi
            echo "  1) Start again now"
            echo "  2) Keep starting until one is free (every ${ALLOCATE_RETRY_SECONDS}s, Ctrl+C to stop)"
            echo "  0) Quit"
            choice=$(ask "Choose" "1")
        else
            warn "命令行这条接口申请不到 ${GPU}。网页那条排队接口，脚本登不进去。"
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
        if allocation_blocked "$ALLOCATE_LOG"; then
            if [[ -t 0 ]] && offer_stop_then_retry; then
                rm -f "$ALLOCATE_LOG"
                attempt=$((attempt + 1))
                continue
            fi
            rm -f "$ALLOCATE_LOG"
            exit "$status"
        fi
        if [[ "$loop" == 1 && "$attempt" -gt 1 ]] && allocation_retryable "$ALLOCATE_LOG"; then
            if [[ "$UI_LANG" == "en" ]]; then
                warn "Still cannot get ${GPU} on the command-line interface."
            else
                warn "命令行接口还是申请不到 ${GPU}。"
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
    info "GPU ${GPU} (${VRAM}GB), session ${SESSION}"
    if [[ -n "$MODEL_ARG" ]]; then
        info "Models: ${MODEL_ARG}"
    elif [[ "$INSTALL_ALL" == 1 ]]; then
        info "Models: every model that fits the GPU that actually starts"
    else
        info "After it starts, choose a model. Enter uses the default for the actual GPU."
    fi
else
    info "显卡 ${GPU}（${VRAM}GB），会话 ${SESSION}"
    if [[ -n "$MODEL_ARG" ]]; then
        info "模型: ${MODEL_ARG}"
    elif [[ "$INSTALL_ALL" == 1 ]]; then
        info "模型: 实际开出来的这张卡放得下的全部"
    else
        info "开机后选择模型。直接回车就是这张实际显卡的默认模型。"
    fi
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

# 模型在 init.sh 里选。那时会话行上已经是实际显卡，默认值按那张卡来。
init_args=(--session "$SESSION" --lang "$UI_LANG")
if [[ "$INSTALL_ALL" == 1 ]]; then
    init_args+=(--all)
elif [[ -n "$MODEL_ARG" ]]; then
    init_args+=(--model "$MODEL_ARG")
fi
bash "$DIR/init.sh" "${init_args[@]}"

echo
show_connect_panel
echo
exec "$COLAB_BIN" ssh -s "$SESSION"
