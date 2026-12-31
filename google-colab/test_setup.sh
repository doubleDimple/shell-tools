#!/usr/bin/env bash
# macOS Bash 3.2 和 Linux 上均可离线测试。所有 CLI、SSH 和文件都在临时目录里。
set -euo pipefail
cd "$(dirname "$0")"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
export HOME="$tmp/home" COLAB="$tmp/colab" TMPDIR="$tmp" NO_COLOR=1
export PATH="$tmp:$PATH"
mkdir -p "$HOME/.ssh"
touch "$HOME/.ssh/id_ed25519"
cat > "$tmp/interpreter" <<'EOF'
#!/bin/bash
if [[ "$1" == - ]]; then cat >/dev/null; exit 0; fi
exec bash "$@"
EOF
printf '#!%s/interpreter\n' "$tmp" >"$COLAB"
cat >>"$COLAB" <<'EOF'
set -eu
echo "$1" >>"$TMPDIR/actions"
case "$1" in
    version) echo mock ;;
    whoami) echo 'Email: test@example.org' ;;
    sessions) cat "$TMPDIR/sessions" ;;
    upload)
        [[ "$3" == a100 ]] || exit 32
        [[ "${FAIL_UPLOAD:-}" != 1 ]] || exit 33
        cp "$4" "$TMPDIR/package"
        tar -tzf "$4" >"$TMPDIR/files"
        ;;
    ssh)
        [[ "$3" == a100 && "$4" == -- ]] || exit 34
        shift 4
        [[ "$1" == bash && "$2" == -c && "$4" == colab-agent ]] || exit 35
        if [[ "${FAIL_SSH:-}" == 1 ]]; then exit 255; fi
        bash -c "$3" "$4" "$TMPDIR/package" "${@:6}"
        ;;
    *) exit 36 ;;
esac
EOF
cat > "$tmp/python3" <<'EOF'
#!/bin/bash
if [[ "${1##*/}" == alloc.py ]]; then
    [[ "$2 $3 $4 $5 $6" == "new --gpu A100 --session a100" ]] || exit 38
    echo allocated >> "$TMPDIR/actions"
    echo '[a100] local | Hardware: A100 | Shape: Standard | Variant: GPU' >"$TMPDIR/sessions"
    exit 0
fi
[[ "$1" == -u && "${2##*/}" == hermes_colab.py ]] || exit 37
shift 2
printf '%s\n' "$*" > "$TMPDIR/received"
exit "${AGENT_STATUS:-0}"
EOF
chmod +x "$COLAB" "$tmp/interpreter" "$tmp/python3"
check_status() {
    local expected="$1" status=0
    shift
    bash setup.sh "$@" </dev/null >"$tmp/log" 2>&1 || status=$?
    if [[ "$status" != "$expected" ]]; then
        cat "$tmp/log"
        echo "Expected $expected, got $status for $*" >&2
        exit 1
    fi
}

check_status 2 --hermes --model
check_status 2 --hermes --gpu L100
check_status 2 --hermes --model 'bad;echo'
check_status 2 --gpu A100 --session foo --hermes
check_status 2 --telegram --no-launch
[[ ! -e "$tmp/actions" ]]
echo '[a100] local | Hardware: A100 | Shape: Standard | Variant: GPU' >"$tmp/sessions"
check_status 0 --hermes --no-launch --lang en --profile coder --model qwen3.5:35b
grep -qx -- '--lang en --model qwen3.5:35b --profile coder --no-launch' "$tmp/received"
for f in menu.py hermes_colab.py remote-init.sh hermes.sh; do
    grep -qx "$f" "$tmp/files"
done
check_status 0 --gpu A100 --hermes
check_status 0 --hermes --session a100 --telegram
grep -qx -- '--lang zh --telegram' "$tmp/received"
AGENT_STATUS=47 check_status 47 --hermes
FAIL_SSH=1 check_status 255 --hermes
grep -q 'HTTP 429' "$tmp/log"
FAIL_UPLOAD=1 check_status 1 --hermes
echo '[l4] local | Hardware: L4 | Shape: Standard | Variant: GPU' >>"$tmp/sessions"
check_status 1 --hermes
check_status 0 --hermes --session a100
: >"$tmp/sessions"
check_status 1 --hermes
if grep -Eq '^(allocated|download|new|stop)$' "$tmp/actions"; then exit 1; fi
check_status 0 --gpu A100 --hermes --model qwen3.5:35b
grep -qx 'allocated' "$tmp/actions"
grep -qx -- '--lang zh --model qwen3.5:35b' "$tmp/received"

# 不允许 GPU 传回的模型标签在本机执行。
source ./lib.sh
printf 'BASE_MODEL=qwen3:14b\nCODE_MODEL=code\nCHAT_MODEL=chat\n' >"$tmp/result"
load_model_result "$tmp/result"
[[ "$BASE_MODEL" == qwen3:14b ]]
# shellcheck disable=SC2016
echo 'BASE_MODEL=$(touch "$HOME/injected")' >>"$tmp/result"
if load_model_result "$tmp/result"; then exit 1; fi
[[ ! -e "$HOME/injected" ]]
echo "setup.sh OK"
