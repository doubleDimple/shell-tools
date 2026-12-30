#!/usr/bin/env bash
# 在 Colab 虚拟机里执行：装环境、Ollama，并拉取 setup.sh 选中的模型。
# 这台机器没有 systemd，Docker 起不来，这里不装 Docker。
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive

# colab exec 不是终端，stdout 会攒着不刷。阶段提示走 stderr，马上能看见。
info() { printf '\n[init] %s\n' "$*" >&2; }

# 进度画在同一行。colab exec 要看到换行才会把内容送出来，所以用上移一行再重画。
PROGRESS_DRAWN=0
progress_line() {
    if [[ "$PROGRESS_DRAWN" == 0 ]]; then
        printf '  %s\033[K\n' "$1" >&2
        PROGRESS_DRAWN=1
    else
        printf '\033[1A\r  %s\033[K\n' "$1" >&2
    fi
}
progress_reset() {
    PROGRESS_DRAWN=0
}
repeat_char() {
    local char="$1" count="$2" i out=""
    for ((i=0; i<count; i++)); do
        out+="$char"
    done
    printf '%s' "$out"
}
progress_bar() {
    local pct="$1" label="$2" filled bar empty
    if (( pct < 0 )); then pct=0; fi
    if (( pct > 100 )); then pct=100; fi
    filled=$(( pct / 5 ))
    bar=$(repeat_char '#' "$filled")
    empty=$(repeat_char '-' "$((20 - filled))")
    progress_line "[${bar}${empty}]  ${pct}%  ${label}"
}

if [[ "$(id -u)" -ne 0 ]]; then
    echo "需要 root，当前是 $(id -un)" >&2
    exit 1
fi

if [[ -f /tmp/google-colab.env ]]; then
    # shellcheck disable=SC1091
    source /tmp/google-colab.env
fi
MODELS=${MODELS:-qwen3:14b}
CTX=${CTX:-8192}
UI_LANG=${UI_LANG:-}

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

download_file() {
    local url="$1" dest="$2" label="$3" pid start elapsed pct
    info "$label"
    progress_reset
    curl -fL --retry 3 -sS -o "$dest" "$url" &
    pid=$!
    start=$(date +%s)
    elapsed=0
    while kill -0 "$pid" 2>/dev/null; do
        elapsed=$(( $(date +%s) - start ))
        pct=$(( elapsed * 90 / 30 ))
        if (( pct > 90 )); then
            pct=90
        fi
        progress_bar "$pct" "${elapsed}s  ${label}"
        sleep 1
    done
    if ! wait "$pid"; then
        echo "下载失败: $url" >&2
        exit 1
    fi
    progress_bar 100 "${elapsed}s  下载完成"
    progress_reset
}

if ! command -v speedtest >/dev/null 2>&1; then
    tmp=$(mktemp -d)
    download_file \
        "https://install.speedtest.net/app/cli/ookla-speedtest-1.2.0-linux-x86_64.tgz" \
        "$tmp/speedtest.tgz" \
        "下载 speedtest"
    tar -xzf "$tmp/speedtest.tgz" -C "$tmp"
    install -m 755 "$tmp/speedtest" /usr/local/bin/speedtest
    rm -rf "$tmp"
fi
speedtest --version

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
if pgrep -x ollama >/dev/null 2>&1; then
    pkill -x ollama >/dev/null 2>&1 || true
    sleep 1
fi
mkdir -p /var/log
nohup env \
    OLLAMA_HOST=127.0.0.1:11434 \
    OLLAMA_MAX_LOADED_MODELS=1 \
    OLLAMA_NUM_PARALLEL=1 \
    OLLAMA_KEEP_ALIVE=-1 \
    OLLAMA_CONTEXT_LENGTH="$CTX" \
    ollama serve >>/var/log/ollama.log 2>&1 &
echo $! >/var/run/ollama.pid
ready=0
info "等待 Ollama 就绪"
progress_reset
for i in $(seq 1 60); do
    if curl -sf --max-time 2 http://127.0.0.1:11434/api/version >/dev/null; then
        ready=1
        break
    fi
    pct=$(( i * 90 / 60 ))
    if (( pct > 90 )); then
        pct=90
    fi
    progress_bar "$pct" "${i}s  正在启动 Ollama"
    sleep 1
done
if [[ "$ready" == 1 ]]; then
    progress_bar 100 "Ollama 已就绪"
fi
progress_reset
if [[ "$ready" != 1 ]]; then
    echo "Ollama 没有启动。日志：" >&2
    tail -n 40 /var/log/ollama.log >&2 || true
    exit 1
fi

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
date
