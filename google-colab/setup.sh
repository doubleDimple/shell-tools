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
    for f in lib.sh setup.sh init.sh remote-init.sh code.sh alloc.py README.md; do
        curl -fsSL -o "$DIR/$f" "$BASE/$f"
    done
    chmod 755 "$DIR/setup.sh" "$DIR/init.sh" "$DIR/code.sh" "$DIR/remote-init.sh" "$DIR/alloc.py"
    exec bash "$DIR/setup.sh" "$@"
fi
# 安装要跑很久。若这时改了正在执行的脚本，bash 会读到半截引号然后报 unexpected EOF。
# 先复制到临时目录再执行，后面的修改不影响这一次。
if [[ -z "${COLAB_SETUP_SNAPSHOT:-}" ]]; then
    snap=$(mktemp -d "${TMPDIR:-/tmp}/google-colab-setup.XXXXXX")
    cp "$DIR/lib.sh" "$DIR/setup.sh" "$DIR/init.sh" "$DIR/remote-init.sh" "$DIR/code.sh" "$DIR/alloc.py" "$snap/"
    if [[ -f "$DIR/README.md" ]]; then
        cp "$DIR/README.md" "$snap/"
    fi
    chmod 755 "$snap/setup.sh" "$snap/init.sh" "$snap/code.sh" "$snap/remote-init.sh" "$snap/alloc.py"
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

不带参数时会先选语言，再选显卡。机器开出来后，再按实际显卡选模型。
With no arguments it asks for a language, then a GPU. After the VM is up, it asks for a model using that GPU.
--model 可以写多个，用逗号分隔，例如 qwen3:14b,qwen2.5-coder:14b。写了就不再询问。
--model accepts several tags separated by commas. Passing it skips the menu.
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
