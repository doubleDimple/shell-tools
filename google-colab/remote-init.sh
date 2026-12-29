#!/usr/bin/env bash
# 在 Colab 虚拟机里执行：装环境、Ollama，并拉取 setup.sh 选中的模型。
# 这台机器没有 systemd，Docker 起不来，这里不装 Docker。
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
export TZ=Asia/Shanghai

info() { printf '\n[init] %s\n' "$*"; }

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

info "安装基础软件包"
apt-get update -y
apt-get install -y \
    ca-certificates curl wget git vim nano htop tree unzip zip \
    net-tools dnsutils build-essential gnupg lsb-release pciutils zstd

info "时区 Asia/Shanghai"
ln -sfn /usr/share/zoneinfo/Asia/Shanghai /etc/localtime
printf 'Asia/Shanghai\n' >/etc/timezone
date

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
export TZ=Asia/Shanghai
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
fi

if ! command -v speedtest >/dev/null 2>&1; then
    info "安装 speedtest"
    tmp=$(mktemp -d)
    curl -fL --retry 3 -o "$tmp/speedtest.tgz" \
        https://install.speedtest.net/app/cli/ookla-speedtest-1.2.0-linux-x86_64.tgz
    tar -xzf "$tmp/speedtest.tgz" -C "$tmp"
    install -m 755 "$tmp/speedtest" /usr/local/bin/speedtest
    rm -rf "$tmp"
fi
speedtest --version

if ! command -v ollama >/dev/null 2>&1; then
    info "安装 Ollama"
    tmp=$(mktemp -d)
    curl -fL --retry 3 -o "$tmp/ollama.tar.zst" \
        https://github.com/ollama/ollama/releases/latest/download/ollama-linux-amd64.tar.zst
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
for _ in $(seq 1 60); do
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

FIRST=""
CODE_MODEL=""
for tag in $MODELS; do
    info "下载模型 $tag"
    ollama pull "$tag"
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
import json, sys, urllib.request
model = sys.argv[1]
body = json.dumps({
    "model": model,
    "messages": [{"role": "user", "content": "用 Python 写函数 add(a, b)，只输出代码"}],
    "stream": False,
    "options": {"num_predict": 80, "temperature": 0.2},
}).encode()
req = urllib.request.Request(
    "http://127.0.0.1:11434/api/chat",
    data=body,
    headers={"Content-Type": "application/json"},
)
with urllib.request.urlopen(req, timeout=300) as resp:
    data = json.load(resp)
msg = data.get("message") or {}
content = (msg.get("content") or "").strip()
print(content)
if not content:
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
