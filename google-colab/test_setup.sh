#!/usr/bin/env bash
# macOS Bash 3.2 和 Linux 上均可离线测试。所有 CLI、SSH 和文件都在临时目录里。
set -euo pipefail
cd "$(dirname "$0")"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
real_python=$(command -v python3)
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
    ls)
        [[ "$2" == -s && "$3" == a100 && "$4" == /content/drive ]] || exit 42
        [[ "${MOUNTED:-}" == 1 ]] || exit 1
        echo 'MyDrive/'
        ;;
    drivemount)
        [[ "$2" == -s && "$3" == a100 ]] || exit 40
        [[ "${FAIL_MOUNT:-}" != 1 ]] || exit 41
        ;;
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
check_status 2 --drive --drive-backup
check_status 2 --drive-restore --gpu A100
check_status 2 --drive-backup --telegram
check_status 2 --drive --profile ../bad
[[ ! -e "$tmp/actions" ]]
echo '[a100] local | Hardware: A100 | Shape: Standard | Variant: GPU' >"$tmp/sessions"
check_status 0 --hermes --no-launch --lang en --profile coder --model qwen3.5:35b
grep -qx -- '--lang en --model qwen3.5:35b --profile coder --no-launch' "$tmp/received"
for f in menu.py hermes_colab.py hermes_drive.py remote-init.sh hermes.sh; do
    grep -qx "$f" "$tmp/files"
done
check_status 0 --gpu A100 --hermes
check_status 0 --hermes --session a100 --telegram
grep -qx -- '--lang zh --telegram' "$tmp/received"
check_status 0 --drive --telegram --session a100
grep -qx -- '--lang zh --telegram --drive' "$tmp/received"
check_status 0 --drive-restore --profile coder
grep -qx -- '--lang zh --profile coder --drive-restore' "$tmp/received"
if grep -qx drivemount "$tmp/actions"; then exit 1; fi

# 只有交互式 Drive 启动才请求授权。挂载失败时不能继续上传、SSH 或开新机器。
"$real_python" - <<'PY'
import os, pty, subprocess
from pathlib import Path
root = Path(os.environ["TMPDIR"])
master, slave = pty.openpty()
for fail, mounted in ((True, False), (False, False), (False, True)):
    before = len((root / "actions").read_text().splitlines())
    result = subprocess.run(["bash", "setup.sh", "--drive-backup", "--session", "a100"],
        stdin=slave, capture_output=True,
        env={**os.environ, "FAIL_MOUNT": str(int(fail)), "MOUNTED": str(int(mounted))}, timeout=15)
    actions = (root / "actions").read_text().splitlines()[before:]
    assert result.returncode == int(fail), (result.stdout, result.stderr)
    expected = ["ls"] + ([] if mounted else ["drivemount"]) + ([] if fail else ["upload", "ssh"])
    assert actions[actions.index("ls"):] == expected
    assert "allocated" not in actions
assert (root / "received").read_text().strip() == "--lang zh --drive-backup"
os.close(slave)
os.close(master)
PY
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
