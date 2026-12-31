#!/usr/bin/env bash
# 在已经登录的 Colab 虚拟机里执行：装环境、Ollama，并按这台机器的显卡下载开源模型。
# 从 GitHub 下载后直接跑（不要用 curl | bash，那样选不了模型）:
#   bash <(curl -fsSL https://raw.githubusercontent.com/doubleDimple/shell-tools/master/google-colab/remote-init.sh)
# 这台机器没有 systemd，Docker 起不来，这里不装 Docker。
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive

# colab exec 不是终端，stdout 会攒着不刷。阶段提示走 stderr，马上能看见。
info() { printf '\n[init] %s\n' "$*" >&2; }

# tag|最低显存GB|中文说明|English。和 init.sh 的菜单保持一致。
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

OLLAMA_ONLY=0
MODEL_ARG=""
INSTALL_ALL=0
LANG_ARG=""
CTX_ARG=""
while [[ $# -gt 0 ]]; do
    case "$1" in
        --ollama-only) OLLAMA_ONLY=1; shift ;;
        --model) MODEL_ARG="$2"; shift 2 ;;
        --all) INSTALL_ALL=1; shift ;;
        --ctx) CTX_ARG="$2"; shift 2 ;;
        --lang)
            case "$2" in
                en|EN|english|English) LANG_ARG=en ;;
                zh|ZH|cn|CN|chinese|Chinese) LANG_ARG=zh ;;
                *) echo "未知语言 / Unknown language: $2" >&2; exit 1 ;;
            esac
            shift 2
            ;;
        -h|--help)
            cat <<'EOF'
用法: bash <(curl -fsSL https://raw.githubusercontent.com/doubleDimple/shell-tools/master/google-colab/remote-init.sh)
已经登录这台机器时运行。它会读实际显卡，再让你选开源模型。直接回车安装默认模型。
Run this on the VM you are already logged into. It reads the real GPU, then asks which models to install. Press Enter for the default.
--model 标签   跳过菜单，多个用逗号分隔
--all          安装这张卡放得下的全部模型
--ollama-only  只准备本机 Ollama，供 Hermes 复用
--lang zh|en
EOF
            exit 0
            ;;
        *) echo "未知参数 / Unknown argument: $1" >&2; exit 1 ;;
    esac
done

if [[ "$OLLAMA_ONLY" == 0 && -f /tmp/google-colab.env ]]; then
    # shellcheck disable=SC1091
    source /tmp/google-colab.env
fi
UI_LANG=${LANG_ARG:-${UI_LANG:-}}
MODELS=${MODELS:-}
CTX=${CTX:-}
GPU=""
VRAM=0

ask_line() {
    local prompt="$1" default="${2:-}" var
    if [[ -n "$default" ]]; then
        read -r -p "$prompt [$default]: " var
        printf '%s\n' "${var:-$default}"
    else
        while true; do
            read -r -p "$prompt: " var
            if [[ -n "$var" ]]; then
                printf '%s\n' "$var"
                return
            fi
            echo "不能为空，请重新输入 / This cannot be empty." >&2
        done
    fi
}

detect_gpu() {
    local line name mem
    GPU="GPU"
    VRAM=16
    if ! command -v nvidia-smi >/dev/null 2>&1; then
        info "没有 nvidia-smi，按 16GB 列出模型"
        return
    fi
    line=$(nvidia-smi --query-gpu=name,memory.total --format=csv,noheader,nounits 2>/dev/null || true)
    line=${line%%$'\n'*}
    if [[ -z "$line" ]]; then
        info "读不到显卡，按 16GB 列出模型"
        return
    fi
    name=${line%%,*}
    mem=${line##*,}
    mem=$(printf '%s' "$mem" | tr -d ' [:alpha:]')
    [[ "$mem" =~ ^[0-9]+$ ]] || mem=0
    # nvidia-smi 报的是 MiB，比标称容量小一截。按显卡型号用菜单里的档位。
    case "$name" in
        *A100*)
            GPU=A100
            if (( mem >= 70000 )); then VRAM=80; else VRAM=40; fi
            ;;
        *H100*) GPU=H100; VRAM=80 ;;
        *L40*)
            GPU=GPU
            if (( mem >= 40000 )); then VRAM=40; else VRAM=24; fi
            ;;
        *L4*) GPU=L4; VRAM=24 ;;
        *T4*) GPU=T4; VRAM=16 ;;
        *6000*|*Blackwell*) GPU=G4; VRAM=96 ;;
        *)
            if (( mem >= 70000 )); then VRAM=80
            elif (( mem >= 35000 )); then VRAM=40
            elif (( mem >= 20000 )); then VRAM=24
            else VRAM=16
            fi
            ;;
    esac
    info "实际显卡 ${name}，按 ${GPU} ${VRAM}GB 选模型"
}

recommend_tag() {
    case "$GPU" in
        A100) echo "qwen3:32b" ;;
        L4) echo "gemma4:26b" ;;
        G4|H100) echo "llama3.1:70b" ;;
        *)
            if (( VRAM >= 80 )); then echo "llama3.1:70b"
            elif (( VRAM >= 40 )); then echo "qwen3:32b"
            elif (( VRAM >= 24 )); then echo "gemma4:26b"
            else echo "qwen3:14b"
            fi
            ;;
    esac
}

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

apply_default_context() {
    if [[ -n "$CTX_ARG" ]]; then
        CTX=$CTX_ARG
    elif [[ -z "$CTX" ]]; then
        if (( VRAM >= 40 )); then
            CTX=16384
        else
            CTX=8192
        fi
    fi
}

models_that_fit() {
    refresh_visible
    if [[ ${#visible_tags[@]} -eq 0 ]]; then
        echo "这张卡没有放得下的推荐模型" >&2
        exit 1
    fi
    MODELS="${visible_tags[*]}"
}

choose_models() {
    local rec i choice token
    refresh_visible
    if [[ ${#visible_tags[@]} -eq 0 ]]; then
        echo "这张 ${GPU} ${VRAM}GB 放不下推荐列表里的模型。用 --model 自己填 Ollama 标签。" >&2
        exit 1
    fi
    rec=$(recommend_tag)
    promote_recommended "$rec"
    if [[ "${visible_tags[0]}" != "$rec" ]]; then
        rec="${visible_tags[0]}"
    fi
    echo
    if [[ "$UI_LANG" == "en" ]]; then
        echo "=== Models for this machine: ${GPU} ${VRAM}GB ==="
        echo "Default: 1) ${rec}    ${visible_desc[0]}"
        echo "Press Enter to install this one."
    else
        echo "=== 模型（这台机器实际是 ${GPU} ${VRAM}GB）==="
        echo "默认: 1) ${rec}    ${visible_desc[0]}"
        echo "直接回车就装这个。"
    fi
    echo
    for i in "${!visible_tags[@]}"; do
        printf '  %2d) %-22s %s\n' "$((i + 1))" "${visible_tags[$i]}" "${visible_desc[$i]}"
    done
    if [[ "$UI_LANG" == "en" ]]; then
        echo "   a) Install all of the above"
        echo "   c) Custom Ollama tag"
        echo "   0) Quit"
        choice=$(ask_line "Choose. Separate several numbers with a comma or space" "1")
    else
        echo "   a) 安装上面全部"
        echo "   c) 自己填 Ollama 标签"
        echo "   0) 退出"
        choice=$(ask_line "选择，多个编号用逗号或空格" "1")
    fi
    if [[ "$choice" == "0" || "$choice" == "q" || "$choice" == "Q" ]]; then
        exit 0
    fi
    choice=${choice//,/ }
    if [[ "$choice" == "a" || "$choice" == "all" || "$choice" == "A" ]]; then
        MODELS="${visible_tags[*]}"
        return
    fi
    if [[ "$choice" == "c" || "$choice" == "custom" || "$choice" == "C" ]]; then
        if [[ "$UI_LANG" == "en" ]]; then
            choice=$(ask_line "Ollama tag, for example qwen3:14b")
        else
            choice=$(ask_line "Ollama 标签，例如 qwen3:14b")
        fi
        choice=${choice//,/ }
    fi
    MODELS=""
    for token in $choice; do
        if [[ "$token" =~ ^[0-9]+$ ]]; then
            if (( token < 1 || token > ${#visible_tags[@]} )); then
                echo "编号超出范围: $token" >&2
                exit 1
            fi
            MODELS+="${visible_tags[$((token - 1))]} "
        elif [[ "$token" =~ ^[A-Za-z0-9][A-Za-z0-9_.:/-]*$ ]]; then
            MODELS+="$token "
        else
            echo "模型标签不合法: $token" >&2
            exit 1
        fi
    done
    MODELS=${MODELS% }
    if [[ -z "$MODELS" ]]; then
        echo "没有选择模型" >&2
        exit 1
    fi
}

if [[ -z "$UI_LANG" && -t 0 ]]; then
    echo
    echo "=== Language / 语言 ==="
    echo "  1) 中文"
    echo "  2) English"
    echo "  0) 退出 / Quit"
    choice=$(ask_line "选择 / Choose" "1")
    case "$choice" in
        0|q|Q) exit 0 ;;
        2|en|EN) UI_LANG=en ;;
        *) UI_LANG=zh ;;
    esac
fi
UI_LANG=${UI_LANG:-zh}

if [[ "$OLLAMA_ONLY" == 1 ]]; then
    detect_gpu
    apply_default_context
elif [[ -t 0 && -z "$MODEL_ARG" && "$INSTALL_ALL" != 1 ]]; then
    detect_gpu
    choose_models
    CTX=""
    apply_default_context
elif [[ "$INSTALL_ALL" == 1 ]]; then
    detect_gpu
    models_that_fit
    apply_default_context
elif [[ -n "$MODEL_ARG" ]]; then
    detect_gpu
    MODELS=${MODEL_ARG//,/ }
    apply_default_context
elif [[ -z "$MODELS" ]]; then
    detect_gpu
    MODELS=$(recommend_tag)
    apply_default_context
    info "没有终端，按这台 ${GPU} 的默认模型安装: ${MODELS}"
else
    apply_default_context
fi
if [[ "$OLLAMA_ONLY" != 1 ]]; then
    for tag in $MODELS; do
        if [[ ! "$tag" =~ ^[A-Za-z0-9][A-Za-z0-9_.:/-]*$ ]]; then
            echo "模型标签不合法 / Invalid model tag: $tag" >&2
            exit 2
        fi
    done
    info "将安装: ${MODELS}，上下文 ${CTX}"
fi

if [[ "$(id -u)" -ne 0 ]]; then
    echo "需要 root，当前是 $(id -un)" >&2
    exit 1
fi

install_shell_tools() {
    info "安装基础软件包"
    apt-get update -y -o APT::Get::Show-Progress=false
    apt-get install -y -o APT::Get::Show-Progress=false \
        ca-certificates curl wget git vim nano htop tree unzip zip \
        net-tools dnsutils build-essential gnupg lsb-release pciutils zstd

    if [[ "$UI_LANG" == "zh" ]]; then
        export TZ=Asia/Shanghai
        info "时区 Asia/Shanghai"
        ln -sfn /usr/share/zoneinfo/Asia/Shanghai /etc/localtime
        printf 'Asia/Shanghai\n' >/etc/timezone
        date
    fi

    bashrc=/root/.bashrc
    touch "$bashrc"
    if ! grep -q '^force_color_prompt=yes' "$bashrc"; then
        if grep -q '^#force_color_prompt=yes' "$bashrc"; then
            sed -i 's/^#force_color_prompt=yes/force_color_prompt=yes/' "$bashrc"
        else
            printf '\nforce_color_prompt=yes\n' >>"$bashrc"
        fi
    fi
    if ! grep -q '自定义彩色配置 (由 google-colab 添加)' "$bashrc"; then
        cat >>"$bashrc" <<'BASHRC_EOF'

# === 自定义彩色配置 (由 google-colab 添加) ===
export PS1='\[\033[01;32m\]\u@\h\[\033[00m\]:\[\033[01;34m\]\w\[\033[00m\]\$ '
alias ls='ls --color=auto'
alias ll='ls -alF --color=auto'
alias la='ls -A --color=auto'
alias l='ls -CF --color=auto'
alias grep='grep --color=auto'
alias ..='cd ..'
alias ...='cd ../..'
alias h='history'
alias c='clear'
alias df='df -h'
alias du='du -h'
alias free='free -h'
alias top='htop'

BASHRC_EOF
        if [[ "$UI_LANG" == "zh" ]]; then
            printf 'export TZ=Asia/Shanghai\n' >>"$bashrc"
        fi
    fi
}

if [[ "$OLLAMA_ONLY" == 1 ]]; then
    # Hermes 走最小安装，不改时区、shell 配置或 chat，不安装测速等工具。
    if ! command -v git >/dev/null || ! command -v curl >/dev/null || ! command -v zstd >/dev/null; then
        apt-get update -qq
        apt-get install -y -qq --no-install-recommends ca-certificates curl git zstd
    fi
else
    install_shell_tools
fi

download_file() {
    local url="$1" dest="$2" label="$3"
    info "$label"
    if [[ -t 2 ]]; then
        curl --progress-bar -fL --retry 3 -o "$dest" "$url"
    else
        curl -fsSL --retry 3 -o "$dest" "$url"
    fi
}

if [[ "$OLLAMA_ONLY" != 1 ]] && ! command -v speedtest >/dev/null 2>&1; then
    tmp=$(mktemp -d)
    download_file \
        "https://install.speedtest.net/app/cli/ookla-speedtest-1.2.0-linux-x86_64.tgz" \
        "$tmp/speedtest.tgz" \
        "下载 speedtest"
    tar -xzf "$tmp/speedtest.tgz" -C "$tmp"
    install -m 755 "$tmp/speedtest" /usr/local/bin/speedtest
    rm -rf "$tmp"
fi
if [[ "$OLLAMA_ONLY" != 1 ]]; then speedtest --version; fi

if ! command -v ollama >/dev/null 2>&1; then
    tmp=$(mktemp -d)
    download_file \
        "https://github.com/ollama/ollama/releases/latest/download/ollama-linux-amd64.tar.zst" \
        "$tmp/ollama.tar.zst" \
        "下载 Ollama"
    tar --zstd -C /usr -xf "$tmp/ollama.tar.zst"
    rm -rf "$tmp"
fi
ollama --version

info "启动 Ollama（只监听 127.0.0.1:11434，上下文 ${CTX}）"
if curl -sf --max-time 2 http://127.0.0.1:11434/api/version >/dev/null; then
    if [[ "$OLLAMA_ONLY" == 1 ]]; then exit 0; fi
    # 仅重启本脚本管理的服务以应用新的上下文。不要杀掉无关的客户端或导入进程。
    pid=$(cat /var/run/ollama.pid 2>/dev/null || true)
    if [[ "$pid" =~ ^[1-9][0-9]*$ ]] && grep -Eq '(^|/)ollama serve( |$)' < <(ps -p "$pid" -o args=); then
        kill "$pid"
        for _ in $(seq 1 15); do
            if ! kill -0 "$pid" 2>/dev/null; then break; fi
            sleep 1
        done
    else
        info "复用现有的 Ollama 服务，保留当前上下文"
    fi
fi
if ! curl -sf --max-time 2 http://127.0.0.1:11434/api/version >/dev/null; then
    mkdir -p /var/log
    nohup env \
        OLLAMA_HOST=127.0.0.1:11434 \
        OLLAMA_MAX_LOADED_MODELS=1 \
        OLLAMA_NUM_PARALLEL=1 \
        OLLAMA_KEEP_ALIVE=-1 \
        OLLAMA_CONTEXT_LENGTH="$CTX" \
        ollama serve </dev/null >>/var/log/ollama.log 2>&1 &
    echo $! >/var/run/ollama.pid
fi
ready=0
info "等待 Ollama 就绪"
for i in $(seq 1 60); do
    if curl -sf --max-time 2 http://127.0.0.1:11434/api/version >/dev/null; then
        ready=1
        break
    fi
    sleep 1
done
if [[ "$ready" != 1 ]]; then
    echo "Ollama 没有启动。日志：" >&2
    tail -n 40 /var/log/ollama.log >&2 || true
    exit 1
fi

info "Ollama 已就绪"
if [[ "$OLLAMA_ONLY" == 1 ]]; then exit 0; fi

code_name_for() {
    local tag="$1"
    local safe
    safe=$(printf '%s' "$tag" | tr ':/' '--')
    printf '%s-code' "$safe"
}

# Qwen3 默认会先推理。编程模型强制 /no_think，避免思考文字混进补丁。
make_code_model() {
    local base="$1" dest="$2"
    python3 - "$base" "$dest" <<'PY'
import subprocess, sys
base, dest = sys.argv[1], sys.argv[2]
raw = subprocess.check_output(["ollama", "show", base, "--modelfile"], text=True)
lines = [line for line in raw.splitlines(True) if not line.startswith("#")]
text = "".join(lines)
old_user = """{{- if and $.IsThinkSet (eq $i $lastUserIdx) }}
   {{- if $.Think -}}
      {{- " "}}/think
   {{- else -}}
      {{- " "}}/no_think
   {{- end -}}
{{- end }}"""
new_user = """{{- if eq $i $lastUserIdx }} /no_think{{- end }}"""
old_asst = """{{ if and $.IsThinkSet (not $.Think) -}}
<think>

</think>

{{ end -}}"""
new_asst = """<think>

</think>

"""
if old_user not in text or old_asst not in text:
    sys.exit(2)
text = text.replace(old_user, new_user, 1).replace(old_asst, new_asst, 1)
out = []
replaced = False
for line in text.splitlines(True):
    if not replaced and line.startswith("FROM "):
        out.append(f"FROM {base}\n")
        replaced = True
        continue
    out.append(line)
if not replaced:
    sys.exit(2)
path = "/tmp/Modelfile.google-colab-code"
with open(path, "w") as fh:
    fh.write("".join(out))
subprocess.check_call(["ollama", "create", dest, "-f", path])
PY
}

# ollama 会按文件分片推送进度。这里按总字节合成一条，每增加 5% 打一行。
pull_model() {
    python3 - "$1" <<'PY'
import json, sys, urllib.request

tag = sys.argv[1]
req = urllib.request.Request(
    "http://127.0.0.1:11434/api/pull",
    data=json.dumps({"name": tag, "stream": True}).encode(),
    headers={"Content-Type": "application/json"},
)

def human(n):
    n = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{int(n)}B" if unit == "B" else f"{n:.1f}{unit}"
        n /= 1024
    return f"{n:.1f}GB"

try:
    resp = urllib.request.urlopen(req)
except Exception as exc:
    print(f"下载失败: {exc}", file=sys.stderr, flush=True)
    sys.exit(1)

layers = {}
last_pct = -1
saw_bytes = False
bar_drawn = False

def emit(done, total, label, final=False):
    global last_pct, bar_drawn
    if not total:
        return
    pct = 100 if final else min(99, int(done * 100 / total))
    if pct != 100 and pct < last_pct + 5:
        return
    if pct == last_pct:
        return
    last_pct = pct
    filled = min(20, pct // 5)
    bar = "#" * filled + "-" * (20 - filled)
    prefix = "" if not bar_drawn else "\033[1A\r"
    bar_drawn = True
    print(
        f"{prefix}  [{bar}] {pct:3d}%  {human(done)}/{human(total)}  {label}\033[K",
        file=sys.stderr,
        flush=True,
    )

with resp:
    for raw in resp:
        raw = raw.strip()
        if not raw:
            continue
        try:
            ev = json.loads(raw.decode())
        except json.JSONDecodeError:
            continue
        if ev.get("error"):
            print(ev["error"], file=sys.stderr, flush=True)
            sys.exit(1)
        status = ev.get("status") or ""
        digest = ev.get("digest") or ""
        total = ev.get("total") or 0
        done = ev.get("completed") or 0
        if digest and total:
            saw_bytes = True
            layers[digest] = (done, total)
            all_done = sum(item[0] for item in layers.values())
            all_total = sum(item[1] for item in layers.values())
            emit(all_done, all_total, "下载模型")
        elif status == "success":
            if saw_bytes:
                all_done = sum(item[0] for item in layers.values())
                all_total = sum(item[1] for item in layers.values()) or all_done
                emit(all_total, all_total, "下载完成", final=True)
            else:
                print("  下载完成", flush=True)
        elif status and not saw_bytes:
            print(f"  {status}", flush=True)
PY
}

FIRST=""
CODE_MODEL=""
for tag in $MODELS; do
    info "下载模型 $tag"
    pull_model "$tag"
    if [[ -z "$FIRST" ]]; then
        FIRST="$tag"
    fi
    dest=$(code_name_for "$tag")
    if make_code_model "$tag" "$dest"; then
        info "已生成不带推理的编程模型 $dest"
        if [[ -z "$CODE_MODEL" ]]; then
            CODE_MODEL="$dest"
        fi
    else
        info "$tag 没有 Qwen3 推理开关，编程时直接用它"
        if [[ -z "$CODE_MODEL" ]]; then
            CODE_MODEL="$tag"
        fi
    fi
done

CHAT_MODEL=${CODE_MODEL:-$FIRST}
cat >/usr/local/bin/chat <<EOF
#!/bin/bash
exec ollama run ${CHAT_MODEL} "\$@"
EOF
chmod 755 /usr/local/bin/chat

info "试跑 ${CHAT_MODEL}"
python3 - "$CHAT_MODEL" <<'PY'
import json, sys, threading, time, urllib.request

model = sys.argv[1]
started = time.time()
stop = False
got = False
drawn = False
lock = threading.Lock()

def show(pct, label):
    global drawn
    pct = max(0, min(100, int(pct)))
    filled = min(20, pct // 5)
    bar = "#" * filled + "-" * (20 - filled)
    elapsed = int(time.time() - started)
    with lock:
        prefix = "" if not drawn else "\033[1A\r"
        drawn = True
        print(
            f"{prefix}  [{bar}] {pct:3d}%  {elapsed:3d}s  {label}\033[K",
            file=sys.stderr,
            flush=True,
        )

def beat():
    while not stop:
        elapsed = int(time.time() - started)
        pct = min(90, elapsed * 90 // 90)
        show(pct, "正在把模型载入显存")
        time.sleep(1)

threading.Thread(target=beat, daemon=True).start()
body = json.dumps({
    "model": model,
    "messages": [{"role": "user", "content": "用 Python 写函数 add(a, b)，只输出代码"}],
    "stream": True,
    **({"think": False} if model.startswith(("qwen3:", "qwen3.5:")) else {}),
    "options": {"num_predict": 80, "temperature": 0.2},
}).encode()
req = urllib.request.Request(
    "http://127.0.0.1:11434/api/chat",
    data=body,
    headers={"Content-Type": "application/json"},
)
try:
    resp = urllib.request.urlopen(req, timeout=600)
except Exception as exc:
    stop = True
    print(f"试跑失败: {exc}", file=sys.stderr, flush=True)
    sys.exit(1)
with resp:
    for raw in resp:
        raw = raw.strip()
        if not raw:
            continue
        ev = json.loads(raw.decode())
        if ev.get("error"):
            stop = True
            print(ev["error"], file=sys.stderr, flush=True)
            sys.exit(1)
        total = ev.get("total") or 0
        done = ev.get("completed") or 0
        if total and not got:
            show(done * 100 / total, ev.get("status") or "正在把模型载入显存")
        piece = ((ev.get("message") or {}).get("content") or "")
        if piece and not got:
            got = True
            stop = True
            show(100, "模型已载入，开始输出示例代码")
        if piece:
            print(piece, end="", flush=True)
        if ev.get("done"):
            break
stop = True
print(flush=True)
if not got:
    raise SystemExit("模型没有返回文字")
PY

printf 'CHAT_MODEL=%q\nCODE_MODEL=%q\nBASE_MODEL=%q\n' \
    "$CHAT_MODEL" "$CODE_MODEL" "$FIRST" >/tmp/google-colab-result.env

echo
ollama list
echo
nvidia-smi --query-gpu=name,memory.used,memory.total --format=csv
info "完成。对话命令: chat"
info "机器被清掉之后，登录新机器再执行: bash <(curl -fsSL https://raw.githubusercontent.com/doubleDimple/shell-tools/master/google-colab/remote-init.sh)"
date
