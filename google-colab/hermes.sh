#!/usr/bin/env bash
# 在 Colab 里直接运行。独立下载时补齐同目录的依赖。
set -euo pipefail
DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
if [[ ! -f "$DIR/hermes_colab.py" || ! -f "$DIR/hermes_drive.py" || ! -f "$DIR/telegram_roles.py" || ! -f "$DIR/menu.py" || ! -f "$DIR/remote-init.sh" ]]; then
    DIR="$HOME/.config/google-colab/agent"
    mkdir -p "$DIR"
    for file in hermes_colab.py hermes_drive.py telegram_roles.py menu.py remote-init.sh; do
        curl -fsSL --retry 3 -o "$DIR/$file" \
            "https://raw.githubusercontent.com/doubleDimple/shell-tools/master/google-colab/$file"
    done
fi
export PATH="$HOME/.local/bin:$PATH"
export OLLAMA_HOST=127.0.0.1:11434
export NO_PROXY="127.0.0.1,localhost,::1,${NO_PROXY:-${no_proxy:-}}"
export no_proxy="$NO_PROXY"
exec python3 -u "$DIR/hermes_colab.py" "$@"
