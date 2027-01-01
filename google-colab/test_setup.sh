#!/usr/bin/env bash
# macOS Bash 3.2 和 Linux 上均可离线测试。所有 CLI、SSH 和文件都在临时目录里。
set -euo pipefail
cd "$(dirname "$0")"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
real_python=$(command -v python3)
export REAL_PYTHON="$real_python"
export HOME="$tmp/home" COLAB="$tmp/colab" TMPDIR="$tmp" NO_COLOR=1
export COLAB_CLOUD_PROJECT=old-project COLAB_CLI_PUBLIC_API=1
unset REQUEST_TIMEOUT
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
    logout) exit 0 ;;
    whoami) echo 'Email: test@example.org' ;;
    sessions)
        [[ "${FAIL_SESSIONS:-}" != 1 ]] || exit 39
        cat "$TMPDIR/sessions"
        ;;
    exec)
        if [[ "$2 $3 $4 $5" == "-s a100 --timeout 0" ]]; then
            cat >"$TMPDIR/kernel.py"
            [[ "${FAIL_KERNEL:-}" != 1 ]] || exit 45
            cp "$TMPDIR/received" "$TMPDIR/prepared"
            exec "$REAL_PYTHON" "$TMPDIR/kernel.py"
        fi
        [[ "$2 $3 $4 $5" == "-s a100 --timeout 15" ]] || exit 43
        grep -q -- '--query-gpu=memory.total' || exit 44
        echo "COLAB_VRAM_MIB=${MOCK_VRAM:-unknown}"
        ;;
    ls)
        [[ "$2" == -s && "$3" == a100 && "$4" == /content/drive ]] || exit 42
        [[ "${MOUNTED:-}" == 1 || -f "$TMPDIR/mounted" ]] || exit 1
        echo 'MyDrive/'
        ;;
    drivemount)
        [[ "$2" == -s && "$3" == a100 ]] || exit 40
        echo "${REQUEST_TIMEOUT:-}" >>"$TMPDIR/mount-timeouts"
        echo 'Please authorize Drive'
        case "${MOUNT_CASE:-}" in
            denied) echo 'Authorization failed' >&2; exit 41 ;;
            cancelled) exit 130 ;;
            no-drive) exit 0 ;;
            granted-late|granted-no-drive|granted-ok)
                echo '[colab] Credentials propagated. Resuming mount...'
                if [[ "$MOUNT_CASE" == granted-no-drive ]]; then exit 0; fi
                if [[ "$MOUNT_CASE" == granted-late && ! -e "$TMPDIR/lost" ]]; then
                    touch "$TMPDIR/lost"
                    echo 'TimeoutError' >&2
                    exit 1
                fi
                ;;
            lost|lost-once|lost-after-mount)
                if [[ "$MOUNT_CASE" != lost-once || ! -e "$TMPDIR/lost" ]]; then
                    touch "$TMPDIR/lost"
                    if [[ "$MOUNT_CASE" == lost-after-mount ]]; then touch "$TMPDIR/mounted"; fi
                    echo 'RuntimeError: Connection was lost.' >&2
                    exit 1
                fi
                ;;
        esac
        touch "$TMPDIR/mounted"
        ;;
    upload)
        [[ "$3" == a100 ]] || exit 32
        [[ "${FAIL_UPLOAD:-}" != 1 ]] || exit 33
        cp "$4" "$TMPDIR/package"
        tar -tzf "$4" >"$TMPDIR/files"
        ;;
    ssh)
        if [[ "$#" == 3 && "$2" == -s ]]; then
            grep -Fq "[$3] " "$TMPDIR/sessions" || exit 55
            echo "$3" >"$TMPDIR/connected"
            exit 0
        fi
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
if [[ "${1##*/}" == menu.py || "$1" == - ]]; then exec "$REAL_PYTHON" "$@"; fi
if [[ "${1##*/}" == telegram_manager.py ]]; then
    [[ -f "$1" ]] || exit 60
    shift
    if [[ "$1" == --summary ]]; then echo 'unbound'; exit 0; fi
    echo "$*" >"$TMPDIR/manager"
    exit 0
fi
if [[ "${1##*/}" == kernel_gateway.py ]]; then
    [[ -f "$1" && "$2 $3" == '--session a100' ]] || exit 57
    [[ "${REQUEST_TIMEOUT:-}" == 60 ]] || exit 58
    shift
    echo "$*" >>"$TMPDIR/background"
    if [[ " $* " == *' --check '* ]]; then
        echo check >>"$TMPDIR/actions"
        if [[ "${!#}" == --switch-model && "${KERNEL_BUSY:-0}" == 1 ]]; then
            echo "existing-kernel"
            exit 0
        fi
        exit "${KERNEL_BUSY:-0}"
    fi
    echo submit >>"$TMPDIR/actions"
    exit "${SUBMIT_STATUS:-0}"
fi
if [[ "${1##*/}" == alloc.py ]]; then
    if [[ "$2" == attach ]]; then
        [[ "$3" == --endpoint && "$5" == --session && "$7" == --lang ]] || exit 50
        echo attach >>"$TMPDIR/actions"
        echo "$4 $6" >"$TMPDIR/attachment"
        [[ "${FAIL_ATTACH:-}" != 1 ]] || exit 51
        grep -Fq "[?] $4 |" "$TMPDIR/sessions" || exit 52
        sed "s/^\\[?\\] $4 |/[$6] $4 |/" "$TMPDIR/sessions" >"$TMPDIR/updated"
        mv "$TMPDIR/updated" "$TMPDIR/sessions"
        exit 0
    fi
    [[ "$2 $3 $4 $5 $6" == "new --gpu A100 --session a100" ]] || exit 38
    [[ "$COLAB_CLI_PUBLIC_API" == 0 && "$COLAB_CLI_ASSIGN_RETRIES" == 0 && "$*" != *--project* ]] || exit 61
    echo allocated >> "$TMPDIR/actions"
    shape=Standard
    if [[ "${*:7}" == *--high-mem* ]]; then shape=High-RAM; fi
    echo "$shape" >>"$TMPDIR/attempts"
    if [[ "${HANG_ALLOC:-}" == 1 ]]; then
        echo "$$" >"$TMPDIR/allocate-pid"
        exec /bin/sleep 50
    fi
    if [[ "$shape" == High-RAM && ( "${FAIL_HIGH:-}" == 1 || -e "$TMPDIR/fail_once" ) ]]; then
        rm -f "$TMPDIR/fail_once"
        echo '[colab] A100 High-RAM (NO_RUNTIMES)'
        exit 3
    fi
    if [[ -n "${REFUSAL:-}" ]]; then
        echo "[colab] Allocation failed for A100: $REFUSAL"
        exit 1
    fi
    echo "[a100] local | Hardware: A100 | Shape: ${FORCE_SHAPE:-$shape} | Variant: GPU" >"$TMPDIR/sessions"
    exit 0
fi
[[ "$1" == -u && "${2##*/}" == hermes_colab.py ]] || exit 37
shift 2
printf '%s\n' "$*" > "$TMPDIR/received"
exit "${AGENT_STATUS:-0}"
EOF
chmod +x "$COLAB" "$tmp/interpreter" "$tmp/python3"
# 加快模拟的开机轮询和重试倒计时。
cat > "$tmp/sleep" <<'EOF'
#!/bin/bash
exec /bin/sleep 0.02
EOF
chmod +x "$tmp/sleep"
check_status() {
    local expected="$1" status=0
    shift
    bash setup.sh "$@" </dev/null >"$tmp/log" 2>&1 || status=$?
    if [[ "$status" != "$expected" ]] || LC_ALL=C grep -q 'unbound variable' "$tmp/log"; then
        cat "$tmp/log"
        echo "Expected $expected, got $status for $*" >&2
        exit 1
    fi
}

# 帮助必须离线可用，所有机型都有可单独复制的 Telegram 命令。
check_status 0 --help
cp "$tmp/log" "$tmp/help"
check_status 0
cmp "$tmp/help" "$tmp/log"
check_status 0 -h
cmp "$tmp/help" "$tmp/log"
grep -Fxq '  colab-setup --gpu A100 --telegram-setup --drive' "$tmp/help"
grep -Fxq '  colab-setup --session a100 --telegram --drive' "$tmp/help"
grep -Fxq '  colab-setup --gpu A100 --telegram-setup --drive --background-execution' "$tmp/help"
grep -Fxq '  colab-setup --session a100 --telegram-setup --drive --background-execution' "$tmp/help"
grep -Fq '授权成功后未挂载，会在原会话重试一次' "$tmp/help"
grep -Fxq '  colab-setup --session a100 --telegram --drive --background-execution' "$tmp/help"
grep -Fxq '  colab-setup --session a100 --telegram --choose-model --drive --background-execution' "$tmp/help"
grep -Fq '/idle 10' "$tmp/help"
grep -Fq '默认连续空闲 10 分钟' "$tmp/help"
grep -Fq '/idle off' "$tmp/help"
grep -Fq '/lang both' "$tmp/help"
grep -Fxq '  colab-setup --manager-setup --background' "$tmp/help"
grep -Fxq '  colab-setup --manager --background' "$tmp/help"
grep -Fxq '  colab-setup --gpu A100 --telegram-setup --drive --background-execution --telegram-lang both' "$tmp/help"
grep -Fq '/uptime off' "$tmp/help"
grep -Fq '/uptime on' "$tmp/help"
grep -Fq '@DemoBot 请执行 pwd' "$tmp/help"
grep -Fxq '  /whoami@DemoBot' "$tmp/help"
grep -Fq '/task@DemoBot' "$tmp/help"
check_status 0 --lang en --help
grep -Fq 'Show this guide' "$tmp/log"
grep -Fq '/lang both' "$tmp/log"
grep -Fxq '  colab-setup --gpu A100 --telegram-setup --foreground --drive' "$tmp/log"
for gpu in T4 L4 A100 G4 H100; do
    session=$(printf '%s' "$gpu" | tr '[:upper:]' '[:lower:]')
    grep -Fxq "  colab-setup --gpu $gpu --telegram-setup --foreground --drive" "$tmp/help"
    grep -Fxq "  colab-setup --session $session --telegram-setup --foreground --drive" "$tmp/help"
    grep -Fxq "  colab-setup --session $session --telegram --foreground --drive" "$tmp/help"
done
for gpu in A100 T4; do
    grep -Fxq "  colab-setup --gpu $gpu --high-mem --telegram-setup --foreground --drive" "$tmp/help"
done
[[ ! -e "$tmp/actions" ]]
check_status 0 --logout
grep -Fxq logout "$tmp/actions"
rm "$tmp/actions"

check_status 2 --manager-setup
check_status 2 --manager --manager-setup
check_status 2 --manager --gpu A100
check_status 2 --manager --telegram
check_status 2 --manager --foreground
check_status 2 --manager --session a100
check_status 2 --manager --drive
check_status 2 --manager --manager-stop
check_status 2 --manager-status --background
check_status 2 --manager-stop --telegram-lang both
check_status 2 --background
check_status 2 --telegram --background
check_status 0 --manager-status
grep -Fxq -- '--status --lang zh' "$tmp/manager"
check_status 0 --manager-stop
grep -Fxq -- '--stop --lang zh' "$tmp/manager"
[[ ! -e "$tmp/actions" ]]
check_status 0 --manager --lang en --telegram-lang both
grep -Fxq -- '--lang en --telegram-lang both' "$tmp/manager"
check_status 0 --manager --background
grep -Fxq -- '--lang zh --background' "$tmp/manager"
if grep -vx 'version' "$tmp/actions"; then exit 1; fi
rm "$tmp/actions"

check_status 2 --hermes --model
check_status 2 --hermes --gpu L100
check_status 2 --hermes --model 'bad;echo'
check_status 2 --gpu A100 --session foo --hermes
check_status 2 --session a100 --high-mem
check_status 2 --gpu L4 --high-mem
check_status 2 --telegram --no-launch
check_status 2 --session a100 --choose-model
check_status 2 --choose-model --model gemma4:26b --telegram
check_status 2 --choose-model --drive-backup
check_status 2 --foreground
check_status 2 --connect --foreground
check_status 2 --session a100 --foreground --hermes
check_status 2 --telegram --foreground --no-launch
check_status 2 --background-execution
check_status 2 --session a100 --hermes --background-execution
check_status 2 --telegram-setup --foreground --background-execution
check_status 2 --telegram --no-launch --background-execution
check_status 2 --connect --telegram --background-execution
check_status 2 --telegram --drive-backup --background-execution
check_status 2 --telegram-lang both --session a100
check_status 2 --telegram-setup --telegram-lang invalid
check_status 2 --telegram --telegram-lang
check_status 2 --telegram-setup --no-launch
check_status 2 --telegram-setup --drive-backup
check_status 2 --drive --drive-backup
check_status 2 --drive-restore --gpu A100
check_status 2 --drive-backup --telegram
check_status 2 --drive --profile ../bad
check_status 2 --connect --gpu L4
check_status 2 --session l4 --connect --telegram-setup
check_status 2 --connect --model qwen3:14b
# macOS Bash 3.2 在 UTF-8 环境下可能把紧邻变量的中文标点当作变量名的一部分。
utf8_locale=C.UTF-8
if [[ "$OSTYPE" == darwin* ]]; then utf8_locale=en_US.UTF-8; fi
LC_ALL="$utf8_locale" check_status 1 --gpu UNKNOWN --hermes --lang zh
grep -Fq 'UNKNOWN（可选' "$tmp/log"
[[ ! -e "$tmp/actions" ]]
echo '[colab] No active sessions found on server.' >"$tmp/sessions"
check_status 1 --connect
LC_ALL="$utf8_locale" check_status 1 --session a100 --telegram-setup --lang zh
grep -Fq '当前没有运行中的机器' "$tmp/log"
grep -Fq -- '--gpu A100' "$tmp/log"
check_status 1 --session a100 --drive-backup
if grep -q -- '--gpu' "$tmp/log"; then exit 1; fi
echo '[cpu] local | Hardware: CPU | Shape: Standard | Variant: CPU' >"$tmp/sessions"
LC_ALL="$utf8_locale" check_status 1 --telegram-setup --lang en
grep -Fq 'No available GPU session.' "$tmp/log"
echo '[a100] local | Hardware: A100 | Shape: Standard | Variant: GPU' >"$tmp/sessions"
LC_ALL="$utf8_locale" check_status 1 --session h100 --telegram-setup --lang zh
grep -Fq '会话 h100。' "$tmp/log"
LC_ALL="$utf8_locale" check_status 1 --session h100 --telegram-setup --lang en
grep -Fq 'named h100. Check colab sessions.' "$tmp/log"
if grep -Eq '^(allocated|new|stop|ssh|upload|drivemount)$' "$tmp/actions"; then exit 1; fi

# 网页端开的机器只在选中后登记。已登记的会话可重复连接，失败时不另开或更换机器。
web_l4='[?] gpu-l4-test | Hardware: L4 | Shape: Standard | Variant: GPU'
printf '%s\n' '[colab] Pruned 1 stale local session(s).' "$web_l4" >"$tmp/sessions"
check_status 1 --connect --session a100
if grep -q '^attach$' "$tmp/actions"; then exit 1; fi
FAIL_ATTACH=1 check_status 1 --connect
FAIL_ATTACH=1 check_status 1 --gpu L4 --hermes
if grep -Eq '^(allocated|new|stop|ssh|upload|drivemount)$' "$tmp/actions"; then exit 1; fi
: >"$tmp/actions"
check_status 0 --connect
grep -qx 'gpu-l4-test l4' "$tmp/attachment"
grep -qx l4 "$tmp/connected"
check_status 0 --session l4 --connect
[[ $(grep -c '^attach$' "$tmp/actions") == 1 ]]
if grep -Eq '^(allocated|new|stop|upload|download|drivemount)$' "$tmp/actions"; then exit 1; fi
printf '%s\n' "$web_l4" "${web_l4/test/next}" >"$tmp/sessions"
: >"$tmp/actions"
check_status 1 --connect
check_status 1 --gpu L4 --hermes
if grep -Eq '^(allocated|new|stop|ssh|attach|upload)$' "$tmp/actions"; then exit 1; fi
check_status 0 --connect --session gpu-l4-next
grep -q '^gpu-l4-next l4-' "$tmp/attachment"
grep -Fq '[?] gpu-l4-test ' "$tmp/sessions"
check_status 1 --gpu L4 --hermes
grep -Fq '[?] gpu-l4-test ' "$tmp/sessions"
echo '[l4] existing | Hardware: L4 | Shape: Standard | Variant: GPU' >"$tmp/sessions"
echo "$web_l4" >>"$tmp/sessions"
: >"$tmp/actions"
check_status 0 --connect --session l4
if grep -q '^attach$' "$tmp/actions"; then exit 1; fi
# 模拟终端里的「会话管理」回车连接。选择退出时不能登记或新开机器。
echo "$web_l4" >"$tmp/sessions"
"$real_python" - <<'PY'
import os, pty, subprocess
from pathlib import Path
root = Path(os.environ["TMPDIR"])
for keys, connect in ((b"3\n0\n", False), (b"3\n\n", True)):
    master, slave = pty.openpty()
    try:
        (root / "actions").write_text("")
        os.write(master, keys)
        result = subprocess.run(["bash", "setup.sh"], stdin=slave, capture_output=True, timeout=15)
    finally:
        os.close(slave)
        os.close(master)
    assert result.returncode == 0, (result.stdout, result.stderr)
    assert "连接时登记到本机" in result.stdout.decode()
    actions = (root / "actions").read_text().splitlines()
    assert ("attach" in actions) == connect and ("ssh" in actions) == connect, actions
    assert not {"stop", "new", "allocated", "upload"}.intersection(actions), actions
assert (root / "connected").read_text().strip() == "l4"
PY
# 控制台打开、返回时不自动登录。模拟选择内核后台、模型和 Drive 操作。
"$real_python" - <<'PY'
import os, pty, subprocess
from pathlib import Path
root = Path(os.environ["TMPDIR"])
vm = "[a100] local | Hardware: A100 | Shape: Standard | Variant: GPU\n"
def panel(keys, sessions=vm):
    (root / "actions").write_text("")
    (root / "sessions").write_text(sessions)
    (root / "received").write_text("")
    master, slave = pty.openpty()
    try:
        os.write(master, keys)
        run = subprocess.run(["bash", "setup.sh"], stdin=slave, capture_output=True, timeout=15,
                             env={**os.environ, "MOUNTED": "1", "TERM": "dumb"})
    finally:
        os.close(slave)
        os.close(master)
    assert run.returncode == 0, (run.stdout, run.stderr)
    actions = (root / "actions").read_text().splitlines()
    assert not {"new", "allocated", "stop", "drivemount"}.intersection(actions), actions
    return actions, (root / "received").read_text()

for keys in (b"q\n", b"2\nq\nq\n", b"2\n1\nq\nq\n", b"2\n1\n1\nq\nq\n", b"5\nq\nq\n"):
    assert panel(keys) == ([], "")
actions, args = panel(b"2\n3\n1\n1\n")
assert "--telegram --drive --foreground --gateway-stage prepare" in args and "--choose-model" in args, args
assert "submit" in actions
actions, args = panel(b"2\n2\n3\n2\n")
assert args.strip() == "--lang zh --telegram", args
actions, args = panel(b"5\n2\n")
assert "--drive-backup" in args and "--telegram" not in args, args
actions, args = panel(b"5\n3\n")
assert "--drive-restore" in args, args
for keys in (b"2\n2\n1\n1\n\nq\n", b"5\n2\n\nq\n", b"4\nq\nq\n"):
    assert panel(keys, "")[1] == ""
PY
: >"$tmp/actions"
web_a100='[?] gpu-a100-test | Hardware: A100 | Shape: Standard | Variant: GPU'
echo "$web_a100" >"$tmp/sessions"
check_status 0 --session a100 --telegram-setup
grep -qx 'gpu-a100-test a100' "$tmp/attachment"
grep -qx -- '--lang zh --telegram-setup' "$tmp/received"
echo "$web_a100" >"$tmp/sessions"
check_status 0 --gpu A100 --hermes
if grep -Eq '^(allocated|new|stop)$' "$tmp/actions"; then exit 1; fi
check_status 0 --hermes --no-launch --lang en --profile coder --model qwen3.5:35b
grep -qx -- '--lang en --model qwen3.5:35b --profile coder --no-launch' "$tmp/received"
for f in menu.py hermes_colab.py hermes_drive.py telegram_roles.py remote-init.sh hermes.sh; do
    grep -qx "$f" "$tmp/files"
done
check_status 0 --gpu A100 --hermes
check_status 0 --hermes --session a100 --telegram
grep -qx -- '--lang zh --telegram' "$tmp/received"
check_status 0 --drive --telegram --session a100
grep -qx -- '--lang zh --telegram --drive' "$tmp/received"
check_status 0 --session a100 --telegram-setup --profile coder --drive
grep -qx -- '--lang zh --profile coder --telegram-setup --drive' "$tmp/received"
[[ ! -e "$tmp/kernel.py" ]]
AGENT_STATUS=7 check_status 7 --session a100 --telegram --foreground
[[ ! -e "$tmp/kernel.py" ]]
FAIL_KERNEL=1 check_status 45 --session a100 --telegram --foreground
TG_BOT_TOKEN=123:private check_status 0 --session a100 --telegram-setup --foreground --profile coder --drive
grep -qx -- '--lang zh --profile coder --telegram-setup --drive --foreground --gateway-stage prepare' "$tmp/prepared"
grep -qx -- '--lang zh --telegram --foreground --gateway-stage run --profile coder --drive' "$tmp/received"
if grep -Eq '123:private|TG_BOT_TOKEN|telegram-setup' "$tmp/kernel.py"; then exit 1; fi
check_status 0 --session a100 --lang en --telegram-setup --telegram-lang both
grep -qx -- '--lang en --telegram-setup --telegram-lang both' "$tmp/received"
check_status 0 --session a100 --lang en --telegram --foreground
grep -qx -- '--lang en --telegram --telegram-lang en --foreground --gateway-stage prepare' "$tmp/prepared"
grep -qx -- '--lang en --telegram --foreground --gateway-stage run' "$tmp/received"
FAIL_SSH=1 check_status 255 --session a100 --telegram --foreground
grep -q -- 'hermes.sh --lang zh --telegram --foreground$' "$tmp/log"
# 后台执行先查内核，SSH 只负责配置。只在准备成功后提交一次，失败不得切换成普通后台模式。
[[ ! -e "$tmp/background" ]]
: >"$tmp/actions"
KERNEL_BUSY=1 check_status 1 --session a100 --telegram-setup --drive --background-execution
grep -qx check "$tmp/actions"
if grep -Eq '^(upload|ssh|submit|drivemount)$' "$tmp/actions"; then exit 1; fi
AGENT_STATUS=7 check_status 7 --session a100 --telegram --background-execution
FAIL_SSH=1 check_status 255 --session a100 --telegram --background-execution
FAIL_UPLOAD=1 check_status 1 --session a100 --telegram --background-execution
if grep -qx submit "$tmp/actions"; then exit 1; fi
: >"$tmp/background"
TG_BOT_TOKEN=123:private check_status 0 --gpu A100 --telegram-setup --profile coder --drive --background-execution
grep -qx -- '--lang zh --profile coder --telegram-setup --drive --foreground --gateway-stage prepare' "$tmp/received"
[[ "$(cat "$tmp/background")" == $'--session a100 --lang zh --profile coder --drive --check\n--session a100 --lang zh --profile coder --drive' ]]
SUBMIT_STATUS=13 check_status 13 --session a100 --telegram --background-execution --lang en
grep -qx -- '--lang en --telegram --telegram-lang en --foreground --gateway-stage prepare' "$tmp/received"
grep -qx -- '--session a100 --lang en' "$tmp/background"
[[ $(grep -c '^submit$' "$tmp/actions") == 2 ]]
if grep -Eq '^(exec|allocated|stop|new)$' "$tmp/actions"; then exit 1; fi
"$real_python" - <<'PY'
import os, pty, subprocess
from pathlib import Path
root = Path(os.environ["TMPDIR"])
master, slave = pty.openpty()
def launch(*args, busy=False, status=0):
    (root/"actions").write_text("")
    result = subprocess.run(
        ["bash", "setup.sh", "--session", "a100", *args], stdin=slave, capture_output=True, timeout=15,
        env={**os.environ, "KERNEL_BUSY": str(int(busy)), "AGENT_STATUS": str(status), "MOUNTED": "1"},
    )
    assert result.returncode == status, (result.stdout, result.stderr)
    actions = (root/"actions").read_text().splitlines()
    assert not {"new", "allocated", "stop"}.intersection(actions)
    if status:
        assert "submit" not in actions
    return (root/"received").read_text().split()
try:
    assert "--choose-model" in launch("--telegram-setup", "--drive", "--background-execution")
    assert "--choose-model" in launch("--hermes")
    assert "--choose-model" not in launch("--telegram")
    assert "--choose-model" not in launch("--no-launch")
    assert "--choose-model" not in launch("--telegram-setup", "--model", "gemma4:26b")
    switch = ["--telegram", "--drive", "--background-execution", "--choose-model"]
    args = launch(*switch, busy=True)
    assert "--choose-model" in args and args[-2:] == ["--switch-kernel", "existing-kernel"], args
    launch(*switch, busy=True, status=130)
finally:
    os.close(slave)
    os.close(master)
PY
check_status 0 --drive-restore --profile coder
grep -qx -- '--lang zh --profile coder --drive-restore' "$tmp/received"
if grep -qx drivemount "$tmp/actions"; then exit 1; fi

# 只有交互式 Drive 启动才请求授权。挂载失败时不能继续上传、SSH 或开新机器。
"$real_python" - <<'PY'
import os, pty, subprocess
from pathlib import Path
root = Path(os.environ["TMPDIR"])
master, slave = pty.openpty()
for case, status, attempts in [
    ("denied", 1, 1), ("cancelled", 130, 1), ("no-drive", 1, 1),
    ("lost-once", 0, 2), ("lost", 1, 2), ("lost-after-mount", 0, 1),
    ("granted-late", 0, 2), ("granted-no-drive", 1, 2), ("granted-ok", 0, 1),
    ("success", 0, 1), ("already-mounted", 0, 0),
]:
    for path in ("mounted", "lost", "mount-timeouts"):
        (root / path).unlink(missing_ok=True)
    before = len((root / "actions").read_text().splitlines())
    env = {**os.environ, "MOUNT_CASE": case, "MOUNTED": str(int(case == "already-mounted"))}
    if case == "success":
        env["REQUEST_TIMEOUT"] = "90"
    result = subprocess.run(["bash", "setup.sh", "--drive-backup", "--session", "a100"],
        stdin=slave, capture_output=True, env=env, timeout=15, text=True)
    actions = (root / "actions").read_text().splitlines()[before:]
    assert result.returncode == status, (case, result.stdout, result.stderr)
    assert actions.count("drivemount") == attempts, (case, actions)
    assert actions[actions.index("ls") + 1:].count("ls") >= int(bool(attempts) and status != 130)
    assert result.stdout.count("Please authorize Drive") == attempts
    assert ("2 分钟内" in result.stdout) == bool(attempts)
    if attempts:
        assert (root / "mount-timeouts").read_text().splitlines() == [env.get("REQUEST_TIMEOUT", "60")] * attempts
    assert not {"allocated", "new", "stop"}.intersection(actions)
    if status:
        assert not {"upload", "ssh"}.intersection(actions)
    else:
        assert actions[-2:] == ["upload", "ssh"]
    if case == "lost":
        assert "--session a100" in result.stderr and "Connection was lost" not in result.stderr
    if case == "no-drive":
        assert "授权可能已超时" in result.stderr and "--session a100" in result.stderr
    if case.startswith("granted-"):
        assert result.stdout.count("Credentials propagated.") == attempts
        assert ("Google 已确认授权" in result.stdout) == (attempts == 2)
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

# 两种 A100 都叫 a100，复用和开机后都要核对规格。
: >"$tmp/actions"
check_status 1 --gpu A100 --high-mem --drive
grep -q 'Standard.*High-RAM' "$tmp/log"
grep -q -- '--session a100' "$tmp/log"
: >"$tmp/sessions"
FAIL_SESSIONS=1 check_status 1 --gpu A100 --high-mem --drive
if grep -Eq '^(allocated|upload|ssh|stop)$' "$tmp/actions"; then exit 1; fi
FORCE_SHAPE=Standard check_status 1 --gpu A100 --high-mem --drive
grep -q 'Standard.*High-RAM' "$tmp/log"
if grep -Eq '^(upload|ssh|stop)$' "$tmp/actions"; then exit 1; fi
: >"$tmp/sessions"
FAIL_HIGH=1 check_status 3 --gpu A100 --high-mem --drive
grep -q 'NO_RUNTIMES' "$tmp/log"
[[ ! -s "$tmp/sessions" ]]
check_status 0 --gpu A100 --high-mem --drive
check_status 0 --gpu A100 --high-mem --drive
check_status 1 --gpu A100 --hermes
grep -q 'High-RAM.*Standard' "$tmp/log"
check_status 0 --session a100 --drive
[[ $(cat "$tmp/attempts") == $'Standard\nHigh-RAM\nHigh-RAM\nHigh-RAM' ]]

# 用真实菜单在伪终端选择 3 重选、3 标准版，再核对 Hermes 参数。达到上限时默认退出。
"$real_python" - <<'PY'
import os, pty, subprocess
from pathlib import Path
root = Path(os.environ["TMPDIR"])

def run(keys, **settings):
    master, slave = pty.openpty()
    try:
        os.write(master, keys)
        return subprocess.run(
            ["bash", "setup.sh", "--gpu", "A100", "--high-mem", "--drive", "--profile", "coder"],
            stdin=slave, capture_output=True, text=True,
            env={**os.environ, "MOUNTED": "1", **settings}, timeout=20,
        )
    finally:
        os.close(slave)
        os.close(master)

(root / "sessions").write_text("")
(root / "attempts").write_text("")
result = run(b"3\n3\n", FAIL_HIGH="1")
assert result.returncode == 0, (result.stdout, result.stderr)
assert (root / "attempts").read_text().splitlines() == ["High-RAM", "Standard"]
assert (root / "received").read_text().strip() == "--lang zh --choose-model --profile coder --drive"
for key in (b"1\n", b"2\n"):
    (root / "sessions").write_text("")
    (root / "attempts").write_text("")
    (root / "fail_once").touch()
    result = run(key)
    assert result.returncode == 0, (result.stdout, result.stderr)
    assert (root / "attempts").read_text().splitlines() == ["High-RAM", "High-RAM"]
    assert ("下次申请" in result.stdout) == (key == b"2\n")
for key, expected in ((b"\n", 1), (b"2\n", 3), (b"1\n1\n1\n", 3)):
    (root / "sessions").write_text("")
    (root / "attempts").write_text("")
    result = run(key, FAIL_HIGH="1")
    assert result.returncode == 3, (result.stdout, result.stderr)
    assert (root / "attempts").read_text().splitlines() == ["High-RAM"] * expected
    assert ("已到申请上限" in result.stderr) == (expected == 3)
(root / "attempts").write_text("")
result = run(b"2\n", HANG_ALLOC="1", COLAB_SETUP_ALLOCATE_TIMEOUT="2")
assert result.returncode == 124 and "申请超时" in result.stderr, (result.stdout, result.stderr)
assert (root / "attempts").read_text().splitlines() == ["High-RAM"]
try:
    os.kill(int((root / "allocate-pid").read_text()), 0)
except ProcessLookupError:
    pass
else:
    raise AssertionError("Allocation client still running")
(root / "sessions").write_text("[l4] local | Hardware: L4 | Shape: Standard | Variant: GPU\n")
for reason in ("TOO_MANY_ACTIVE_RUNTIMES", "precondition failed"):
    result = run(b"\n", REFUSAL=reason)
    assert result.returncode == 1, (result.stdout, result.stderr)
    assert ("停止以上全部机器" in result.stdout) == (reason == "TOO_MANY_ACTIVE_RUNTIMES")
assert "stop" not in (root / "actions").read_text().splitlines()
PY

# 普通模型按实测显存筛选。模拟上传失败，让测试停在选完模型这一步。
echo '[?] gpu-init | Hardware: A100 | Shape: High-RAM | Variant: GPU' >"$tmp/sessions"
for mem in 40960 81920 unknown; do
    status=0
    MOCK_VRAM="$mem" FAIL_UPLOAD=1 bash init.sh --session a100 --all </dev/null >"$tmp/log" 2>&1 || status=$?
    [[ "$status" == 1 ]]
    grep -q 'qwen3:32b' "$tmp/log"
    if [[ "$mem" == 81920 ]]; then
        grep -q 'llama3.1:70b' "$tmp/log"
    elif grep -q 'llama3.1:70b' "$tmp/log"; then
        exit 1
    fi
done
grep -qx 'gpu-init a100' "$tmp/attachment"
grep -q '无法读取 A100' "$tmp/log"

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
