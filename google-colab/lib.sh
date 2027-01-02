#!/usr/bin/env bash
# shellcheck disable=SC2034
# google-colab 公共函数。由 setup.sh / init.sh / code.sh source，不要直接执行。

GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
CYAN='\033[0;36m'
BOLD='\033[1m'
BRIGHT_GREEN='\033[1;92m'
BRIGHT_YELLOW='\033[1;93m'
BRIGHT_CYAN='\033[1;96m'
NC='\033[0m'

if [[ ! -t 1 || -n "${NO_COLOR:-}" ]]; then
    GREEN="" YELLOW="" RED="" CYAN="" BOLD="" NC=""
    BRIGHT_GREEN="" BRIGHT_CYAN="" BRIGHT_YELLOW=""
fi

# zh 或 en。setup.sh 每次运行都可以改。
UI_LANG="${UI_LANG:-zh}"

t() {
    local key="$1"
    shift
    if [[ "$UI_LANG" == "en" ]]; then
        case "$key" in
            empty_input) printf 'This cannot be empty. Try again.' ;;
            colab_missing) printf 'colab was not found: %s' "$1" ;;
            colab_run_setup) printf 'Run setup.sh first. It installs Colab and signs in.' ;;
            no_python_dist) printf 'No usable Python 3.12+ with venv, and there is no prebuilt package for this system.' ;;
            download_py) printf 'Downloading Python 3.12. The Python already on this machine cannot install the Colab CLI.' ;;
            bad_python_tar) printf 'The Python 3.12 archive has no python/bin/python3.' ;;
            no_python_cli) printf 'No usable Python, so the Colab CLI cannot be installed.' ;;
            install_cli) printf 'Installing the Google Colab CLI into %s' "$1" ;;
            cli_broken) printf 'The Colab CLI still does not run after installation.' ;;
            cli_installed) printf 'Colab CLI installed: %s' "$1" ;;
            logged_in) printf 'Colab is signed in: %s' "$1" ;;
            whoami_failed) printf 'A Colab login is stored, but colab whoami did not return an account. Check the proxy and run this again.' ;;
            login_need_tty) printf 'Colab is not signed in. Run this script again in a terminal.' ;;
            login_need_tty2) printf 'Colab prints a link. Sign in in the browser, then paste the code back here.' ;;
            login_start) printf 'Colab is not signed in. Next is its own sign-in: open the link, sign in, and paste the code.' ;;
            logged_in_ok) printf 'Colab is signed in' ;;
            cli_ready) printf 'Colab CLI is installed: %s' "$1" ;;
            cli_install_start) printf 'No working colab command was found. Installing it.' ;;
            *) printf '%s' "$key" ;;
        esac
    else
        case "$key" in
            empty_input) printf '不能为空，请重新输入' ;;
            colab_missing) printf '找不到 colab：%s' "$1" ;;
            colab_run_setup) printf '先运行 setup.sh，它会安装并登录' ;;
            no_python_dist) printf '没有支持 venv 的 Python 3.12 或更高版本，当前系统也没有现成的安装包' ;;
            download_py) printf '下载 Python 3.12（本机现有的 Python 装不了 Colab CLI）' ;;
            bad_python_tar) printf 'Python 3.12 压缩包里没有 python/bin/python3' ;;
            no_python_cli) printf '没有可用的 Python，装不了 Colab CLI' ;;
            install_cli) printf '安装 Google Colab CLI 到 %s' "$1" ;;
            cli_broken) printf 'Colab CLI 装完后仍无法运行' ;;
            cli_installed) printf 'Colab CLI 已安装：%s' "$1" ;;
            logged_in) printf 'Colab 已登录: %s' "$1" ;;
            whoami_failed) printf '本机有 Colab 登录信息，但 colab whoami 没有返回账号。请检查代理后再运行。' ;;
            login_need_tty) printf 'Colab 还没登录。请在终端里重新运行本脚本。' ;;
            login_need_tty2) printf 'Colab 会给出一个链接，用浏览器登录后，把页面上的授权码粘贴回来。' ;;
            login_start) printf 'Colab 还没登录。下面按它自己的方式授权：打开链接，登录后把授权码粘贴回来。' ;;
            logged_in_ok) printf 'Colab 已登录' ;;
            cli_ready) printf 'Colab CLI 已安装：%s' "$1" ;;
            cli_install_start) printf '没有找到可用的 colab，开始安装' ;;
            *) printf '%s' "$key" ;;
        esac
    fi
}

info() { printf '%b[INFO]%b %s\n' "$CYAN" "$NC" "$*"; }

ok()   { printf '%b[OK]%b %s\n' "$GREEN" "$NC" "$*"; }
warn() { printf '%b[WARN]%b %s\n' "$YELLOW" "$NC" "$*"; }
err()  { printf '%b[ERR]%b %s\n' "$RED" "$NC" "$*" >&2; }

CONFIG_DIR="${HOME}/.config/google-colab"
CONFIG_FILE="${CONFIG_DIR}/config"
COLAB_BIN="${COLAB:-${HOME}/.local/bin/colab}"

# 快照和本机启动器共用同一组文件。独立运行 init.sh 时允许没有管理界面。
copy_colab_files() {
    local src="$1" dest="$2" mode="${3:-optional}" file
    mkdir -p "$dest"
    for file in lib.sh setup.sh init.sh code.sh remote-init.sh alloc.py colab_keyring.py kernel_gateway.py telegram_manager.py vm_models.py \
                hermes.sh hermes_colab.py hermes_drive.py telegram_roles.py menu.py bot.sh bot.py README.md; do
        if [[ -f "$src/$file" && ! -L "$src/$file" ]]; then
            cp "$src/$file" "$dest/$file"
        elif [[ "$mode" == required ]]; then
            err "安装包缺少文件 / Missing installer file: $file"
            return 1
        fi
    done
}

# 远程结果是三项模型名，不能在本机作为 shell 脚本执行。
load_model_result() {
    local key tag base="" chat="" code=""
    while IFS='=' read -r key tag; do
        [[ "$tag" =~ ^[a-zA-Z0-9][a-zA-Z0-9_.:/-]*$ ]] || return 1
        case "$key" in
            BASE_MODEL) base="$tag" ;;
            CHAT_MODEL) chat="$tag" ;;
            CODE_MODEL) code="$tag" ;;
            *) return 1 ;;
        esac
    done <"$1"
    [[ -n "$base" && -n "$chat" && -n "$code" ]] || return 1
    BASE_MODEL="$base"
    CHAT_MODEL="$chat"
    CODE_MODEL="$code"
}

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
            warn "$(t empty_input)"
        done
    fi
}

ask_yn() {
    local prompt="$1" default="${2:-n}" var
    read -r -p "$prompt (y/n) [$default]: " var
    var=${var:-$default}
    [[ "$var" =~ ^[Yy]$ ]]
}

setup_proxy() {
    local http_url="" socks_url="" custom="${COLAB_PROXY:-}"
    if [[ -n "$custom" ]]; then
        http_url="$custom"
        socks_url="$custom"
    elif [[ -n "${HTTPS_PROXY:-${https_proxy:-${ALL_PROXY:-${all_proxy:-}}}}" ]]; then
        export no_proxy="127.0.0.1,localhost,::1"
        export NO_PROXY="127.0.0.1,localhost,::1"
        return 0
    elif nc -z -G 1 127.0.0.1 7897 >/dev/null 2>&1; then
        http_url="http://127.0.0.1:7897"
        socks_url="socks5h://127.0.0.1:7897"
    elif nc -z -G 1 127.0.0.1 10809 >/dev/null 2>&1; then
        http_url="http://127.0.0.1:10809"
        socks_url="socks5h://127.0.0.1:10808"
    else
        # Colab CLI 也能在直连或已有系统代理的环境运行。
        return 0
    fi
    export http_proxy="$http_url" https_proxy="$http_url"
    export HTTP_PROXY="$http_url" HTTPS_PROXY="$http_url"
    export ALL_PROXY="$socks_url" all_proxy="$socks_url"
    export no_proxy="127.0.0.1,localhost,::1"
    export NO_PROXY="127.0.0.1,localhost,::1"
}

need_colab() {
    if [[ ! -x "$COLAB_BIN" ]]; then
        err "$(t colab_missing "$COLAB_BIN")"
        err "$(t colab_run_setup)"
        exit 1
    fi
    configure_colab_keyring
}

# macOS 11 x86_64：新版 cryptography 没有 Intel wheel，pyarrow 16+ 一导入就崩。
colab_needs_pins() {
    [[ "$(uname -s)" == "Darwin" && "$(uname -m)" == "x86_64" ]] || return 1
    local major
    major=$(sw_vers -productVersion 2>/dev/null | cut -d. -f1)
    [[ -n "$major" && "$major" -lt 12 ]]
}

colab_python_ok() {
    local py="$1" max=14
    [[ -x "$py" ]] || return 1
    if colab_needs_pins; then
        max=12
    fi
    # google-colab-cli 0.8.1 要求 Python 3.12+，精简版 Debian 可能还缺 ensurepip。
    "$py" -c "import ensurepip, sys, venv; v=sys.version_info[:2]; raise SystemExit(0 if (3, 12) <= v <= (3, ${max}) else 1)" \
        >/dev/null 2>&1
}

find_colab_python() {
    local c path
    COLAB_PY=""
    if colab_python_ok "${HOME}/.local/share/python-3.12/bin/python3"; then
        COLAB_PY="${HOME}/.local/share/python-3.12/bin/python3"
        return 0
    fi
    for c in python3.12 python3.13 python3.14 python3; do
        path=$(command -v "$c" 2>/dev/null || true)
        if [[ -n "$path" ]] && colab_python_ok "$path"; then
            COLAB_PY="$path"
            return 0
        fi
    done
    return 1
}

install_python312() {
    local triple url tmp dest
    case "$(uname -s)-$(uname -m)" in
        Darwin-x86_64) triple="x86_64-apple-darwin" ;;
        Darwin-arm64) triple="aarch64-apple-darwin" ;;
        Linux-x86_64) triple="x86_64-unknown-linux-gnu" ;;
        Linux-aarch64|Linux-arm64) triple="aarch64-unknown-linux-gnu" ;;
        *)
            err "$(t no_python_dist)"
            exit 1
            ;;
    esac
    dest="${HOME}/.local/share/python-3.12"
    if colab_python_ok "${dest}/bin/python3"; then
        COLAB_PY="${dest}/bin/python3"
        return 0
    fi
    url="https://github.com/astral-sh/python-build-standalone/releases/download/20261201/cpython-3.12.16+20261201-${triple}-install_only.tar.gz"
    info "$(t download_py)"
    tmp=$(mktemp -d)
    curl -fL --retry 3 -o "${tmp}/py.tgz" "$url"
    tar -xzf "${tmp}/py.tgz" -C "$tmp"
    if [[ ! -x "${tmp}/python/bin/python3" ]]; then
        rm -rf "$tmp"
        err "$(t bad_python_tar)"
        exit 1
    fi
    mkdir -p "${HOME}/.local/share"
    rm -rf "$dest"
    mv "${tmp}/python" "$dest"
    rm -rf "$tmp"
    COLAB_PY="${dest}/bin/python3"
}

resolve_colab_bin() {
    local found
    if [[ -n "${COLAB:-}" && -x "$COLAB" ]]; then
        COLAB_BIN="$COLAB"
        return 0
    fi
    if [[ -x "${HOME}/.local/bin/colab" ]]; then
        COLAB_BIN="${HOME}/.local/bin/colab"
        return 0
    fi
    found=$(command -v colab 2>/dev/null || true)
    if [[ -n "$found" && -x "$found" ]]; then
        COLAB_BIN="$found"
        return 0
    fi
    return 1
}

install_colab_cli() {
    local py venv="${HOME}/.local/share/google-colab-cli" pip
    if ! find_colab_python; then
        install_python312
    fi
    py="$COLAB_PY"
    if [[ -z "$py" || ! -x "$py" ]]; then
        err "$(t no_python_cli)"
        exit 1
    fi
    info "$(t install_cli "$venv")"
    "$py" -m venv "$venv"
    pip="${venv}/bin/python"
    "$pip" -m pip install -U pip
    if colab_needs_pins; then
        # 先钉住，避免装 CLI 时拉到没有 wheel 的新版本。
        "$pip" -m pip install 'cryptography==46.0.3' 'pyarrow==15.0.2'
    fi
    "$pip" -m pip install google-colab-cli cryptography
    if colab_needs_pins; then
        "$pip" -m pip install 'cryptography==46.0.3' 'pyarrow==15.0.2'
    fi
    mkdir -p "${HOME}/.local/bin"
    ln -sfn "${venv}/bin/colab" "${HOME}/.local/bin/colab"
    COLAB_BIN="${HOME}/.local/bin/colab"
    if ! "$COLAB_BIN" version >/dev/null 2>&1; then
        err "$(t cli_broken)"
        exit 1
    fi
    ok "$(t cli_installed "$("$COLAB_BIN" version 2>/dev/null | tr -d '\r')")"
}

# 无桌面钥匙串的 Linux VPS 只给本脚本及其子进程指定后端，不改系统配置。
configure_colab_keyring() {
    [[ "$(uname -s)" == Linux && -z "${PYTHON_KEYRING_BACKEND:-}" ]] || return 0
    local py module_dir backend
    module_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
    [[ -f "$module_dir/colab_keyring.py" ]] || return 0
    py=$(colab_python)
    if [[ ! -f "$HOME/.config/google-colab/auth/colab.enc" ]]; then
        backend=$("$py" -c 'import keyring; print(type(keyring.get_keyring()).__module__)' 2>/dev/null) || return 0
        [[ "$backend" == keyring.backends.fail ]] || return 0
    fi
    export PYTHONPATH="$module_dir${PYTHONPATH:+:$PYTHONPATH}"
    export PYTHON_KEYRING_BACKEND=colab_keyring.ColabKeyring
}

# 只判断钥匙串里的令牌能不能用，不弹出登录。0 表示已经登录。
colab_token_valid() {
    local py line
    line=$(head -n 1 "$COLAB_BIN" 2>/dev/null || true)
    line=${line#\#!}
    line=${line#"${line%%[![:space:]]*}"}
    if [[ "$line" == *"/env "* || "$line" == "env "* ]]; then
        py=${line#*env }
        py=${py%% *}
        py=$(command -v "$py" 2>/dev/null || true)
    else
        py=${line%% *}
    fi
    [[ -n "$py" && -x "$py" ]] || return 1
    "$py" - <<'PY'
import json, os, sys
try:
    import keyring
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
except Exception:
    sys.exit(1)
raw = None
try:
    raw = keyring.get_password("google-colab-cli", "oauth_token")
except Exception:
    raw = None
if not raw:
    path = os.path.expanduser("~/.config/colab-cli/token.json")
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as fh:
            raw = fh.read()
if not raw:
    sys.exit(1)
try:
    creds = Credentials.from_authorized_user_info(json.loads(raw))
except Exception:
    sys.exit(1)
if not creds.valid:
    if not (creds.expired and creds.refresh_token):
        sys.exit(1)
    try:
        creds.refresh(Request())
    except Exception:
        sys.exit(1)
sys.exit(0 if creds.valid else 1)
PY
}

ensure_colab_login() {
    local email
    if [[ "${PYTHON_KEYRING_BACKEND:-}" == colab_keyring.ColabKeyring ]]; then
        "$(colab_python)" "$DIR/telegram_manager.py" --login --lang "$UI_LANG"
        return
    fi
    if colab_token_valid; then
        email=$("$COLAB_BIN" whoami </dev/null 2>/dev/null | awk -F: '/^Email:/ {gsub(/^[ \t]+/, "", $2); print $2; exit}') || email=""
        if [[ -n "$email" && "$email" != *unavailable* ]]; then
            ok "$(t logged_in "$email")"
            return 0
        fi
        err "$(t whoami_failed)"
        exit 1
    fi
    if [[ ! -t 0 ]]; then
        err "$(t login_need_tty)"
        err "$(t login_need_tty2)"
        exit 1
    fi
    info "$(t login_start)"
    "$COLAB_BIN" whoami
    ok "$(t logged_in_ok)"
}

ensure_colab_cli() {
    if resolve_colab_bin && "$COLAB_BIN" version >/dev/null 2>&1; then
        ok "$(t cli_ready "$("$COLAB_BIN" version 2>/dev/null | tr -d '\r')")"
    else
        info "$(t cli_install_start)"
        install_colab_cli
    fi
    configure_colab_keyring
}

ensure_colab() {
    ensure_colab_cli
    ensure_colab_login
}

gpu_vram() {
    case "$1" in
        T4) echo 16 ;;
        L4) echo 24 ;;
        A100) echo 40 ;;
        H100) echo 80 ;;
        G4) echo 96 ;;
        *) echo 0 ;;
    esac
}

session_name_for() {
    echo "$1" | tr '[:upper:]' '[:lower:]'
}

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

# [?] 表示本机没有会话名。浏览列表时只拟定名称，选中后才向 CLI 登记。
# SESS_IDS 始终保留原始的 CLI 标识，未登记的机器仍可用 endpoint 终止。
load_session_lines() {
    SESS_NAMES=()
    SESS_IDS=()
    SESS_LINES=()
    SESS_LABELS=()
    SESS_HW=()
    local raw line name id hw i j base suffix preferred=()
    raw=$("$COLAB_BIN" sessions) || return 1
    while IFS= read -r line; do
        # CLI 的空列表、清理过期记录等提示也以 [colab] 开头。
        [[ "$line" == \[*\]*" | Hardware: "* ]] || continue
        name=${line%%]*}
        name=${name#\[}
        [[ -n "$name" ]] || continue
        hw=$(printf '%s\n' "$line" | sed -n 's/.*Hardware: \([^|]*\).*/\1/p' | awk '{$1=$1; print}')
        id=$name
        if [[ "$name" == "?" ]]; then
            id=${line#*] }
            id=${id%%|*}
            id=$(printf '%s' "$id" | awk '{$1=$1; print}')
            [[ -n "$id" ]] || continue
            name=$(session_name_for "$hw")
            [[ "$name" =~ ^[a-z0-9][a-z0-9_-]*$ ]] || name=vm
        fi
        preferred+=("$name")
        SESS_IDS+=("$id")
        SESS_HW+=("$hw")
        SESS_LINES+=("$line")
    done <<<"$raw"

    for i in "${!SESS_IDS[@]}"; do
        base=${preferred[$i]}
        name=$base
        if [[ "${SESS_LINES[$i]}" == '[?]'* ]]; then
            # 同型号多台时不按瞬时列表顺序分配名称，也不抢占已有名称。
            for j in "${!preferred[@]}"; do
                if [[ "$i" != "$j" && ( "${preferred[$j]}" == "$base" || "${SESS_HW[$i]}" == "${SESS_HW[$j]}" ) ]]; then
                    suffix=$(printf '%s' "${SESS_IDS[$i]}" | LC_ALL=C tr -cd 'A-Za-z0-9' | tail -c 8)
                    name="${base}-${suffix}"
                    break
                fi
            done
            if [[ "$UI_LANG" == en ]]; then
                SESS_LABELS+=("$name (register locally on connection)")
            else
                SESS_LABELS+=("${name}（连接时登记到本机）")
            fi
        else
            SESS_LABELS+=("$name")
        fi
        SESS_NAMES+=("$name")
    done
}

# setup.sh 和独立运行的 init.sh 都必须先精确匹配选中的机器，再上传文件或打开 SSH。
use_session() {
    local i="$1" py
    SESSION=${SESS_NAMES[$i]}
    if [[ "${SESS_LINES[$i]}" == '[?]'* ]]; then
        py=$(colab_python)
        if ! "$py" "$DIR/alloc.py" attach --endpoint "${SESS_IDS[$i]}" --session "$SESSION" --lang "$UI_LANG"; then
            return 1
        fi
        if [[ "$UI_LANG" == en ]]; then
            ok "Registered existing VM as ${SESSION} on this computer"
        else
            ok "已将现有机器登记为本机会话 ${SESSION}"
        fi
    fi
    GPU=$(printf '%s' "${SESS_HW[$i]}" | tr '[:lower:]' '[:upper:]')
    GPU_KNOWN=0
    if [[ -n "$GPU" ]]; then GPU_KNOWN=1; fi
    VRAM=$(gpu_vram "$GPU")
    if [[ "$VRAM" == 0 && "$GPU" != CPU && -n "$GPU" ]]; then VRAM=16; fi
    case "${SESS_LINES[$i]}" in
        *"Shape: High-RAM"*) HIGH_MEM=1 ;;
        *"Shape: Standard"*) HIGH_MEM=0 ;;
        *) HIGH_MEM=unknown ;;
    esac
}
