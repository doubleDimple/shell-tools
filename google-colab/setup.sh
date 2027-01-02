#!/usr/bin/env bash
# 一个入口。自己判断是在 Colab GPU 上，还是在外面的电脑上，然后打开配置界面。
# 方向键选择，回车确认。Hermes 和模型都运行在 GPU 上。
# 空闲或达到平台限制时会话可能被回收。
#
# 用法:
#   bash setup.sh
#   bash setup.sh --gpu T4 --model qwen3:14b
#   bash setup.sh --hermes --session a100
#   bash setup.sh --gpu A100 --hermes --drive
#   bash setup.sh --gpu A100 --hermes
#   bash setup.sh --gpu A100 --high-mem --drive
set -euo pipefail

# 统一通过官方 CLI 的个人 Colab 会话接口操作。重试由下方菜单控制。
export COLAB_CLI_PUBLIC_API=0 COLAB_CLI_ASSIGN_RETRIES=0
export COLAB_CLI_REQUEST_TIMEOUT="${COLAB_CLI_REQUEST_TIMEOUT:-60}"

ensure_proxy() {
    if [[ -n "${COLAB_PROXY:-}" ]]; then
        export http_proxy="$COLAB_PROXY" https_proxy="$COLAB_PROXY"
        export HTTP_PROXY="$COLAB_PROXY" HTTPS_PROXY="$COLAB_PROXY"
        export ALL_PROXY="$COLAB_PROXY" all_proxy="$COLAB_PROXY"
    elif [[ -n "${HTTPS_PROXY:-${https_proxy:-${ALL_PROXY:-${all_proxy:-}}}}" ]]; then
        :
    elif nc -z -G 1 127.0.0.1 7897 >/dev/null 2>&1; then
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
# install.sh 的命令是软链接，配套文件在脚本实际所在的目录。
if [[ -L "$SRC" && "$SRC" != /dev/fd/* ]]; then
    target=$(readlink "$SRC")
    if [[ "$target" == /* ]]; then SRC="$target"; else SRC="$(dirname "$SRC")/$target"; fi
fi
DIR=$(cd "$(dirname "$SRC")" 2>/dev/null && pwd || true)
if [[ -z "$DIR" || ! -f "$DIR/lib.sh" ]]; then
    ensure_proxy
    DIR="${HOME}/.config/google-colab/src"
    mkdir -p "$DIR"
    BASE="https://raw.githubusercontent.com/doubleDimple/shell-tools/master/google-colab"
    for f in lib.sh setup.sh init.sh remote-init.sh code.sh alloc.py colab_keyring.py kernel_gateway.py telegram_manager.py vm_models.py bot.sh hermes.sh hermes_colab.py hermes_drive.py telegram_roles.py menu.py bot.py README.md; do
        curl -fsSL --retry 3 -o "$DIR/$f" "$BASE/$f"
    done
    chmod 755 "$DIR/setup.sh" "$DIR/init.sh" "$DIR/code.sh" "$DIR/remote-init.sh" "$DIR/alloc.py" "$DIR/bot.sh" "$DIR/hermes.sh"
    exec bash "$DIR/setup.sh" "$@"
fi
# 安装要跑很久。若这时改了正在执行的脚本，bash 会读到半截引号然后报 unexpected EOF。
# 先复制到临时目录再执行，后面的修改不影响这一次。
# shellcheck disable=SC1091
source "$DIR/lib.sh"
if [[ -z "${COLAB_SETUP_SNAPSHOT:-}" ]]; then
    snap=$(mktemp -d "${TMPDIR:-/tmp}/google-colab-setup.XXXXXX")
    trap 'rm -rf "$snap"' EXIT
    copy_colab_files "$DIR" "$snap"
    COLAB_SETUP_SNAPSHOT=1 bash "$snap/setup.sh" "$@"
    exit 0
fi

GPU="T4"
GPU_SET=0
HIGH_MEM=0
MODEL_ARG=""
INSTALL_ALL=0
LANG_SET=0
HERMES=0
HERMES_CHOOSE=0
CHOOSE_MODEL=0
NO_LAUNCH=0
TELEGRAM=0
TELEGRAM_SETUP=0
TELEGRAM_LANG=""
MANAGER=""
MANAGER_BACKGROUND=0
FOREGROUND=0
BACKGROUND_EXECUTION=0
SESSION_ARG=""
CONNECT=0
PROFILE=""
DRIVE=""

localize() {
    if [[ "$UI_LANG" == en ]]; then printf '%s' "$2"; else printf '%s' "$1"; fi
}

usage() {
    local gpu mode
    local help_gpus=(T4 L4 A100 G4 H100)
    cat <<EOF
colab-setup  ·  Google Colab / Hermes / Telegram

  colab-setup             $(localize '打开控制台 · 选 1 管理机器人，选 2 聊天机器人，选 3 管理 GPU' 'Open the control panel · 1 manager bot, 2 chat bot, 3 GPU sessions')
  colab-setup --help      $(localize '查看命令速查表' 'Show this guide')
  colab sessions          $(localize '查看运行中的会话' 'List running VMs')
  colab usage             $(localize '查看余额和用量' 'Check usage')
  $(localize '开机默认只申请一次。单次最多等 90 秒，超时先核对会话。手动选择自动重试后，间隔 30 秒，含首次最多 3 次，5 分钟后不再提交。' 'One GPU request by default. Wait up to 90s per attempt. Check sessions after a timeout. Optional retries run 30s apart, at most 3 attempts total and no new requests after 5 minutes.')

VPS  ·  $(localize 'Telegram 管理菜单（独立机器人，只接受管理员私聊）' 'Telegram management menu (dedicated bot, admin DM only)')
  $(localize '使用个人 Colab 额度，无需 Cloud 项目。绑定时不开 GPU，授权后自动转到后台。' 'Uses personal Colab allowance. No Cloud project required. Binding starts the manager in the background without starting a GPU.')
  colab-setup --manager-setup --background
  $(localize 'VPS 无系统钥匙串时，脚本为当前用户加密保存 Colab 登录。Drive 挂载单独授权。' 'On a VPS without a system keyring, the script stores encrypted credentials for this user. Drive access is separate.')
  colab-setup --logout    $(localize '清除本地 Colab 登录，先停止管理机器人。不会关闭 GPU。' 'Clear local Colab credentials after stopping the manager. GPUs stay running.')
  $(localize '私聊 /menu 可选 GPU 开机、查余额、查看运行中实例或关机。' 'DM /menu to start a GPU, check usage, inspect sessions or stop a VM.')
  $(localize '安装模型 → 选择运行中的 GPU → 选择模型 → 确认安装。仅下载到该实例，不切换 Hermes。' 'Install model → choose a running GPU → choose a model → confirm. Downloads to that VM and keeps the current Hermes model.')
  $(localize '更新后运行 colab-setup，选 1 管理机器人 → 重启管理机器人，然后重新发送 /menu。' 'After updating, run colab-setup → 1 Manager bot → Restart manager. Then send /menu again.')
  $(localize '查看管理进程、停止管理进程、使用已保存的配置启动（按需执行一条）' 'Check, stop, or start the manager with saved settings. Run one as needed.')
  colab-setup --manager-status
  colab-setup --manager-stop
  colab-setup --manager --background
  $(localize '省略 --background 在当前终端运行。停止管理进程不会释放 GPU。' 'Omit --background to run in the terminal. Stopping the manager does not release a GPU.')

Telegram  ·  $(localize 'Colab 内核后台执行（Ultra / Pro+，按需选一条）' 'Background execution in the Colab kernel (Ultra / Pro+, choose one)')
  $(localize '开机并配置机器人' 'Start a VM and set up Telegram')
  colab-setup --gpu A100 --telegram-setup --drive --background-execution
  $(localize '开机成功后挂载 Drive 断线，先用 colab sessions 确认会话名，在原机器继续安装' 'If Drive disconnects after startup, check colab sessions and resume setup on the existing VM')
  colab-setup --session a100 --telegram-setup --drive --background-execution
  $(localize '机器人已配置，沿用原权限启动' 'Start with saved Telegram access')
  colab-setup --session a100 --telegram --drive --background-execution
  $(localize '弹出 Drive 授权页后，请在 2 分钟内授权并回终端按回车。内核连接默认等 60 秒。挂载时断线或授权成功后未挂载，会在原会话重试一次。' 'Grant Drive access and press Enter in the terminal within 2 minutes of the prompt. Kernel connections allow 60 seconds by default. A disconnect or a missing mount after successful authorization gets one retry on the same VM.')
  $(localize '其他机型可将下方命令中的 --foreground 换成 --background-execution。' 'For other GPUs replace --foreground with --background-execution in the examples below.')
  $(localize '等脚本确认 Telegram 已连接且断开后内核仍在执行，再关 Mac。持续消耗算力，不能保证运行 24 小时。' 'Wait for Telegram and kernel confirmation before closing your Mac. Compute units are used while running. 24 hours is not guaranteed.')
  $(localize '更新前先通过 SSH 停止旧网关，见下方第 5 项。换机后需要重新设置机器人。' 'Stop the gateway over SSH before updating (section 5). Configure Telegram again on a new VM.')

Telegram  ·  $(localize '虚拟机后台进程（内核可能空闲）' 'VM background process (the kernel can be idle)')
  $(localize '开机并配置' 'Start and set up')
  colab-setup --gpu A100 --telegram-setup --drive
  $(localize '已有机器，复用配置' 'Reuse saved access on an existing VM')
  colab-setup --session a100 --telegram --drive
  $(localize '退出终端后网关仍在虚拟机运行，内核空闲时机器可能很快被回收。' 'The gateway stays on the VM after exit. Colab may reclaim the VM soon if the kernel is idle.')

Telegram  ·  $(localize '管理员私聊提醒（所有运行模式）' 'Admin reminders in all modes')
  $(localize '私聊 /lang 查看系统消息语言。用 /lang zh 切换中文，/lang en 切换英文，/lang both 中英同显。' 'DM /lang for the system language. Use /lang zh for Chinese, /lang en for English or /lang both for both.')
  $(localize '启动时指定 --lang zh 或 --lang en 会同步设置机器人语言。省略时保留原选择。' 'Use --lang zh or --lang en at startup to set the bot language too. Omit it to keep your choice.')
  $(localize '安装时让机器人中英同显，终端继续使用中文' 'Start with bilingual Telegram messages and the default Chinese terminal')
  colab-setup --gpu A100 --telegram-setup --drive --background-execution --telegram-lang both
  $(localize '每满一小时自动私聊管理员。/uptime 查看开机时长和 24 小时参考倒计时，/uptime off 关闭，/uptime on 开启。' 'Hourly admin DMs follow VM uptime. /uptime shows uptime and a 24-hour estimate. Use /uptime off or /uptime on.')
  $(localize '默认连续空闲 10 分钟就静默私聊管理员，收到有效聊天后重新计时。/idle 查看，/idle off 关闭，/idle 10 恢复。提醒不保证保活。' 'By default the admin gets a silent DM every 10 idle minutes. Chats reset the timer. Use /idle to check, /idle off to stop or /idle 10 to resume. Notices do not guarantee uptime.')

Telegram  ·  $(localize '前台运行 + Google Drive 自动备份' 'Foreground + Google Drive backup')
  $(localize '在 Mac 或 VPS 上按需只执行一条。GPU 会消耗个人 Colab 额度，前台运行仍有时长限制。' 'Run one command on your Mac or VPS. Uses personal Colab compute units. Runtime limits apply.')

1  $(localize '开机或复用同规格 GPU，配置机器人' 'Start or reuse a GPU and set up Telegram')
EOF
    for gpu in "${help_gpus[@]}"; do
        printf '  colab-setup --gpu %s --telegram-setup --foreground --drive\n' "$gpu"
        if [[ "$gpu" == T4 || "$gpu" == A100 ]]; then
            printf '  colab-setup --gpu %s --high-mem --telegram-setup --foreground --drive\n' "$gpu"
        fi
    done
    for mode in --telegram-setup --telegram; do
        if [[ "$mode" == --telegram-setup ]]; then
            printf '\n2  %s\n' "$(localize '已有机器，首次配置或修改权限' 'Set up or edit access on an existing VM')"
        else
            printf '\n3  %s\n' "$(localize '同一台机器，沿用已保存的权限' 'Start with saved access on the same VM')"
        fi
        for gpu in "${help_gpus[@]}"; do
            printf '  colab-setup --session %s %s --foreground --drive\n' "$(session_name_for "$gpu")" "$mode"
        done
    done
    cat <<EOF

  $(localize '会话名以 colab sessions 为准。高内存版沿用 t4 或 a100。换机后需重新配置机器人。' 'Check names with colab sessions. Set up Telegram again on a new VM.')

4  $(localize '开启群问答和管理员任务（把 DemoBot 换成实际用户名）' 'Enable group Q&A and admin tasks (replace DemoBot with your bot username)')
  $(localize '管理员先私聊发送 /start，再在群里发送 /id@DemoBot。' 'As admin, send /start in DM, then /id@DemoBot in the group.')
  $(localize '在私聊中点击「开启本群问答」，再回群里测试。' 'Confirm in DM, then test in the group.')
  $(localize '在已开启的群里查询自己的机器人权限，直接按账号核验。' 'Check your bot permissions in an enabled group using your Telegram account.')
  /whoami@DemoBot
  /ask@DemoBot $(localize '你好' 'Hello')
  $(localize '仅管理员本人能在已开启的群发起 Hermes 任务。结果群内可见，敏感操作请私聊。' 'Only the configured admin can start Hermes tasks in enabled groups. Results are visible to members. Keep sensitive tasks in DMs.')
  @DemoBot $(localize '请执行 pwd，返回实际输出' 'Run pwd and return its output')
  /task@DemoBot $(localize '请执行 nvidia-smi，只返回显卡型号' 'Run nvidia-smi and return only the GPU name')
  $(localize '管理员可直接回复机器人执行任务。@、/task 或回复后 3 分钟内，同一话题的普通文字也可用工具。其他人插话即结束。' 'Admin replies to the bot can run tasks. For 3 minutes after a mention, /task or reply, plain follow-ups in the same topic can also use tools until someone else joins in.')
  $(localize '普通 @ 没反应时用 /task@DemoBot。/ask@DemoBot 始终只做文字问答。' 'Use /task@DemoBot if mentions do not arrive. /ask@DemoBot always uses text-only Q&A.')

5  $(localize '连接、备份和关机（以 a100 为例）' 'Connect, back up and stop (example session a100)')
  $(localize '登录 GPU' 'Connect     ')    colab-setup --connect --session a100
  $(localize '停止网关' 'Stop gateway')    hermes -p default gateway stop
  $(localize '回到 Mac' 'Back to Mac ')    exit
  $(localize '手动备份' 'Back up     ')    colab-setup --session a100 --drive-backup
  $(localize '恢复文件' 'Restore     ')    colab-setup --session a100 --drive-restore
  $(localize '释放机器' 'Delete VM   ')    colab stop -s a100
  $(localize '停止网关后 GPU 仍会消耗 Colab 额度。释放机器会清空虚拟机磁盘，请先备份。' 'The running GPU still uses Colab units after the gateway stops. Back up before deleting the VM.')

6  $(localize 'Hermes 和模型' 'Hermes and models')
  $(localize '交互安装和 --telegram-setup 会出现模型菜单。可选择已安装的模型、下载新模型或输入 Ollama 标签。' 'Interactive installs and --telegram-setup show installed models, downloads and a custom tag option.')
  $(localize '已有机器人，保留权限并重新选模型' 'Select another model without entering Telegram credentials again')
  colab-setup --session a100 --telegram --choose-model --drive --background-execution
  $(localize '已知模型标签时可跳过菜单' 'Skip the menu with an exact model tag')
  colab-setup --session a100 --telegram --model gemma4:26b --drive --background-execution
  colab-setup --session a100 --hermes
  colab-setup --session a100 --profile coder --hermes --drive
  colab-setup --gpu A100 --hermes --model qwen3.5:35b
  colab-setup --gpu T4 --model qwen3:14b,qwen3:8b

$(localize '参数（未配置快捷命令时，在脚本目录用 bash setup.sh 代替 colab-setup）' 'Options (from this folder, bash setup.sh also works)')
  --gpu GPU         $(localize '创建或复用 T4、L4、A100、G4、H100' 'Start or reuse T4, L4, A100, G4 or H100')
  --high-mem        $(localize 'T4 或 A100 申请高系统内存，显存以实际分配为准' 'High system RAM on T4 or A100')
  --session NAME    $(localize '只用已有会话，与 --gpu 二选一' 'Existing VM only. Omit --gpu.')
  --connect         $(localize '只登录已有机器，可加 --session NAME' 'SSH only, optionally specify --session NAME')
  --manager-setup   $(localize '在 VPS 绑定并启动管理机器人，可加 --telegram-lang both' 'Bind and run a management bot on a VPS. Optionally add --telegram-lang both')
  --manager         $(localize '在 VPS 启动已绑定的管理机器人' 'Run the saved management bot on the VPS')
  --background      $(localize '搭配 --manager-setup 或 --manager，授权后在 VPS 后台运行管理菜单' 'Detach the VPS manager after sign-in. Use with --manager-setup or --manager')
  --manager-status  $(localize '查看管理进程状态' 'Check the manager process')
  --manager-stop    $(localize '停止管理进程，保留 GPU' 'Stop only the manager, keeping the GPU')
  --telegram-setup  $(localize '设置管理员、用户和群并启动' 'Edit access and start Telegram')
  --telegram        $(localize '按已有权限启动机器人' 'Start Telegram with saved access')
  --telegram-lang zh|en|both
                    $(localize '单独指定机器人系统消息语言，优先于 --lang' 'Override --lang for Telegram system messages only')
  --foreground      $(localize '前台运行 Telegram，保留本地终端' 'Run Telegram in foreground and keep the terminal open')
  --background-execution
                    $(localize '由内核运行 Telegram，确认后退出本地命令。与 --foreground 二选一' 'Run Telegram in the kernel and disconnect after verification. Incompatible with --foreground')
  --drive           $(localize '恢复并自动备份智能体，不含机器人凭据' 'Restore and auto-save the agent without credentials')
  --drive-backup    $(localize '只备份' 'Back up only')
  --drive-restore   $(localize '只恢复缺少的文件' 'Restore missing files only')
  --hermes          $(localize '进入智能体，缺少模型时下载' 'Start an agent and download a model if needed')
  --profile NAME    $(localize '选择已有智能体' 'Existing Hermes profile')
  --no-launch       $(localize '只安装、验证和配置' 'Configure without launching')
  --choose-model    $(localize '在终端手动选择 Hermes 模型，可输入自定义标签' 'Choose a Hermes model interactively or type a tag')
  --model TAG       $(localize '聊天模型可用逗号分隔，Hermes 用一个' 'Model tags separated by commas. Use one for Hermes.')
  --all             $(localize '安装显存允许的全部聊天模型' 'Install all fitting chat models')
  --lang zh|en      $(localize '选择语言，英文帮助用 colab-setup --lang en --help' 'Choose a language')
  -h, --help        $(localize '显示帮助' 'Show help')
EOF
}

if [[ $# == 1 && "$1" == --logout ]]; then
    resolve_colab_bin || { err "$(t colab_missing "$COLAB_BIN")"; exit 1; }
    configure_colab_keyring
    exec "$COLAB_BIN" logout
fi

while [[ $# -gt 0 ]]; do
    case "$1" in
        --gpu|--model|--lang|--telegram-lang|--session|--profile)
            if [[ -z "${2:-}" || "$2" == -* ]]; then
                err "缺少参数 / Missing value for $1"
                exit 2
            fi ;;
    esac
    case "$1" in
        --gpu) GPU="$2"; GPU_SET=1; shift 2 ;;
        --high-mem) HIGH_MEM=1; shift ;;
        --model) MODEL_ARG="$2"; shift 2 ;;
        --choose-model) CHOOSE_MODEL=1; HERMES=1; shift ;;
        --all) INSTALL_ALL=1; shift ;;
        --hermes) HERMES=1; shift ;;
        --drive|--drive-backup|--drive-restore)
            if [[ -n "$DRIVE" && "$DRIVE" != "$1" ]]; then
                err "$(localize '只选一个 Google Drive 操作' 'Choose one Google Drive action')"
                exit 2
            fi
            DRIVE="$1"; HERMES=1; shift ;;
        --connect) CONNECT=1; shift ;;
        --session) SESSION_ARG="$2"; shift 2 ;;
        --profile) PROFILE="$2"; HERMES=1; shift 2 ;;
        --telegram) TELEGRAM=1; HERMES=1; shift ;;
        --telegram-setup) TELEGRAM_SETUP=1; TELEGRAM=1; HERMES=1; shift ;;
        --background) MANAGER_BACKGROUND=1; shift ;;
        --manager-setup|--manager|--manager-status|--manager-stop)
            if [[ -n "$MANAGER" ]]; then err "$(localize '只选一个管理模式' 'Choose one manager mode')"; exit 2; fi
            MANAGER="$1"; shift ;;
        --telegram-lang)
            case "$2" in
                zh|en|both) TELEGRAM_LANG="$2" ;;
                *) err "$(localize '--telegram-lang 可选 zh、en 或 both' 'Use --telegram-lang zh, en or both')"; exit 2 ;;
            esac
            shift 2 ;;
        --foreground) FOREGROUND=1; shift ;;
        --background-execution) BACKGROUND_EXECUTION=1; shift ;;
        --no-launch) NO_LAUNCH=1; HERMES=1; shift ;;
        --lang)
            case "$2" in
                en|EN|english|English) UI_LANG=en ;;
                zh|ZH|cn|CN|chinese|Chinese) UI_LANG=zh ;;
                *) err "未知语言 / Unknown language: $2"; usage; exit 2 ;;
            esac
            LANG_SET=1
            shift 2
            ;;
        -h|--help) usage; exit 0 ;;
        *) err "未知参数 / Unknown argument: $1"; usage; exit 2 ;;
    esac
done

if [[ -n "$MANAGER" ]]; then
    if (( GPU_SET || HIGH_MEM || INSTALL_ALL || HERMES || CONNECT || FOREGROUND || BACKGROUND_EXECUTION )) ||
       [[ -n "$MODEL_ARG$SESSION_ARG$PROFILE" ]] ||
       { [[ "$MANAGER" == --manager-status || "$MANAGER" == --manager-stop ]] && [[ "$MANAGER_BACKGROUND" == 1 || -n "$TELEGRAM_LANG" ]]; }; then
        err "$(localize '管理机器人参数不兼容，请查看 colab-setup --help。' 'Incompatible manager options. See colab-setup --help.')"
        exit 2
    fi
elif [[ "$MANAGER_BACKGROUND" == 1 ]]; then
    err "$(localize '--background 只能搭配 --manager-setup 或 --manager。' 'Use --background with --manager-setup or --manager.')"
    exit 2
elif [[ -n "$TELEGRAM_LANG" && "$TELEGRAM" == 0 ]]; then
    err "$(localize '--telegram-lang 需搭配 --telegram 或 --telegram-setup' \
                    'Use --telegram-lang with --telegram or --telegram-setup')"
    exit 2
fi
if [[ "$CHOOSE_MODEL" == 1 ]]; then
    if [[ -n "$MODEL_ARG" || "$DRIVE" == --drive-* ]]; then
        err "$(localize '--choose-model 不能与 --model 或单独备份、恢复搭配' \
                        'Do not combine --choose-model with --model or standalone backup/restore')"
        exit 2
    fi
    if [[ ! -t 0 ]]; then
        err "$(localize '--choose-model 需要交互终端，非交互安装请用 --model TAG' \
                        '--choose-model needs a terminal. Use --model TAG for unattended setup.')"
        exit 2
    fi
fi
if [[ "$BACKGROUND_EXECUTION" == 1 && "$FOREGROUND" == 1 ]]; then
    err "$(localize '--background-execution 和 --foreground 只能选一个' 'Choose --background-execution or --foreground')"
    exit 2
fi
if [[ "$BACKGROUND_EXECUTION" == 1 && "$TELEGRAM" == 0 ]]; then
    err "$(localize '--background-execution 只能搭配 --telegram 或 --telegram-setup' \
                    'Use --background-execution with --telegram or --telegram-setup')"
    exit 2
fi
if [[ "$FOREGROUND" == 1 && "$TELEGRAM" == 0 ]]; then
    err "$(localize '--foreground 只能搭配 --telegram 或 --telegram-setup' \
                    'Use --foreground with --telegram or --telegram-setup')"
    exit 2
fi

if [[ "$CONNECT" == 1 ]]; then
    if [[ "$HERMES" == 1 || "$GPU_SET" == 1 || "$HIGH_MEM" == 1 || -n "$MODEL_ARG" || "$INSTALL_ALL" == 1 ]]; then
        err "$(localize '--connect 只登录已有机器，只能搭配 --session 和 --lang。' \
                        '--connect only opens SSH on a running VM. Only --session and --lang can be combined with it.')"
        exit 2
    fi
elif [[ -n "$SESSION_ARG" ]]; then
    HERMES=1
fi

if [[ "$HERMES" == 1 ]]; then
    if [[ "$DRIVE" == --drive-* && ( "$GPU_SET" == 1 || "$TELEGRAM" == 1 || "$NO_LAUNCH" == 1 || -n "$MODEL_ARG" ) ]]; then
        err "$(localize '单独备份或恢复只需要已有会话和智能体，可指定 --session 和 --profile' \
                        'Use --session and --profile for a standalone backup or restore on an existing VM')"
        exit 2
    fi
    if [[ "$INSTALL_ALL" == 1 || ( -n "$MODEL_ARG" && ! "$MODEL_ARG" =~ ^[a-zA-Z0-9][a-zA-Z0-9_.:/-]*$ ) ]]; then
        err "$(localize '每个智能体使用一个本地模型。请指定单个 --model 标签或省略。' \
                        'Use a single --model tag for Hermes or omit the option.')"
        exit 2
    fi
    if [[ "$MODEL_ARG" == *..* || "$MODEL_ARG" == *:cloud || "$MODEL_ARG" == *-cloud ]]; then
        err "$(localize '只支持本地 Ollama 模型标签' 'Use a local Ollama tag')"
        exit 2
    fi
    if [[ -n "$PROFILE" && ! "$PROFILE" =~ ^[a-z0-9][a-z0-9_-]{0,63}$ ]]; then
        err "$(localize '请使用 hermes profile list 中的智能体名称' 'Use a name from hermes profile list')"
        exit 2
    fi
    if [[ -n "$SESSION_ARG" && "$GPU_SET" == 1 ]]; then
        err "$(localize '--session 和 --gpu 只能选一个' 'Choose --session or --gpu')"
        exit 2
    fi
    if [[ "$TELEGRAM" == 1 && "$NO_LAUNCH" == 1 ]]; then
        err "$(localize '--telegram 和 --no-launch 只能选一个' 'Choose --telegram or --no-launch')"
        exit 2
    fi
fi

GPU=$(printf '%s' "$GPU" | tr '[:lower:]' '[:upper:]')
VRAM=$(gpu_vram "$GPU")
if [[ "$GPU" == L100 ]]; then
    err "$(localize 'Colab 不支持 L100，请核对是 L4 还是 H100。已运行的机器可用 --hermes 自动检测。' \
                    'Colab has no L100. Check L4 or H100. Use --hermes to detect an existing GPU.')"
    exit 2
fi
if [[ "$VRAM" == 0 ]]; then
    if [[ "$UI_LANG" == "en" ]]; then
        err "Unsupported GPU: $GPU (choose T4, L4, A100, G4, or H100)"
    else
        err "不支持的 GPU: ${GPU}（可选 T4 L4 A100 G4 H100）"
    fi
    exit 1
fi
if [[ "$HIGH_MEM" == 1 && ( "$GPU_SET" == 0 || ( "$GPU" != A100 && "$GPU" != T4 ) ) ]]; then
    err "$(localize '请用 --gpu A100 或 --gpu T4 搭配 --high-mem。已有会话无法更改规格。' \
                    'Use --high-mem with --gpu A100 or --gpu T4. An existing VM cannot be resized.')"
    exit 2
fi

gpu_label() {
    if [[ "$GPU" == A100 || "$GPU" == T4 ]]; then
        if [[ "$HIGH_MEM" == 1 ]]; then
            localize "$GPU 高内存 (High-RAM)" "$GPU High-RAM"
        elif [[ "$HIGH_MEM" == 0 ]]; then
            localize "$GPU 标准版 (Standard)" "$GPU Standard"
        else
            localize "$GPU 内存规格未知" "$GPU unknown RAM configuration"
        fi
    else
        printf '%s' "$GPU"
    fi
}

show_runtime_status() {
    load_session_lines
    local balance="—" gpus="" hw count
    balance=$("$COLAB_BIN" usage 2>/dev/null | awk -F': ' '/^Current balance:/ {print $2; exit}')
    balance=${balance%% *}
    [[ -n "$balance" ]] || balance="—"
    count=${#SESS_NAMES[@]}
    if [[ "$count" -gt 0 ]]; then
        for hw in "${SESS_HW[@]}"; do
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
    local sel unit description
    HIGH_MEM=0
    unit=$(localize '单元/小时' 'units/hour')
    description=$(localize '高内存指系统 RAM，A100 的 40/80 GB 显存以实测为准。' \
                           'High-RAM means system RAM. Check A100 VRAM on the VM.')
    description+=$'\n'"$(localize '个人 Colab · 空闲也可能消耗计算单元。实际消耗见 colab usage。' \
                                   'Personal Colab · Idle GPUs can use compute units. See colab usage.')"
    sel=$(wizard_choose "$(localize '选择 GPU' 'Choose a GPU')" "$description" \
        "T4       16 GB     1.32 $unit" \
        "L4       24 GB     2.73 $unit" \
        "A100     $(localize '标准版  ' 'Standard')  9.59 $unit" \
        "A100     $(localize '高内存  ' 'High-RAM') 13.10 $unit" \
        "G4       96 GB    12.35 $unit" \
        "H100     80 GB    ≈  18 $unit")
    case "$sel" in
        0) GPU=T4 ;;
        1) GPU=L4 ;;
        2) GPU=A100 ;;
        3) GPU=A100; HIGH_MEM=1 ;;
        4) GPU=G4 ;;
        5) GPU=H100 ;;
        *) if [[ "${1:-}" == menu ]]; then return 1; fi; exit 0 ;;
    esac
    VRAM=$(gpu_vram "$GPU")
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

PREPARED=0

prepare_colab() {
    if [[ "$PREPARED" == 1 ]]; then
        return
    fi
    setup_proxy
    # jupyter_kernel_client 在导入时读取这个值。新内核通过代理握手可能超过默认的 10 秒。
    export REQUEST_TIMEOUT="${REQUEST_TIMEOUT:-60}"
    ensure_colab
    ensure_key
    mkdir -p "$CONFIG_DIR"
    PREPARED=1
}

# 把编号或会话名转换为同一份列表中的下标。
pick_session_index() {
    local choice="$1" i
    if [[ "$choice" =~ ^[0-9]+$ ]] && (( choice >= 1 && choice <= ${#SESS_NAMES[@]} )); then
        echo "$((choice - 1))"
        return 0
    fi
    for i in "${!SESS_NAMES[@]}"; do
        if [[ "$choice" == "${SESS_NAMES[$i]}" || "$choice" == "${SESS_IDS[$i]}" ]]; then
            echo "$i"
            return 0
        fi
    done
    return 1
}

stop_one_session() {
    local target choice confirm index
    if [[ ${#SESS_NAMES[@]} -eq 1 ]]; then
        target="${SESS_IDS[0]}"
    else
        if [[ "$UI_LANG" == "en" ]]; then
            choice=$(ask "Which VM to stop? Number or name")
        else
            choice=$(ask "终止哪一台？编号或会话名")
        fi
        if ! index=$(pick_session_index "$choice"); then
            if [[ "$UI_LANG" == "en" ]]; then
                err "No such VM: $choice"
            else
                err "没有这台机器: $choice"
            fi
            return
        fi
        target="${SESS_IDS[$index]}"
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
    for id in "${SESS_IDS[@]}"; do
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
    local i choice prompt first=1
    while true; do
        load_session_lines || exit 1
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
            echo "  $((i + 1))) $(localize '连接' 'Connect') ${SESS_LABELS[$i]}"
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
        if [[ ${#SESS_NAMES[@]} -eq 1 ]]; then
            choice=$(ask "$prompt" "1")
        else
            choice=$(ask "$prompt" "0")
        fi
        case "$choice" in
            0|q|Q|quit|exit) exit 0 ;;
            n|N|new) return 1 ;;
            k|K) stop_one_session || true; continue ;;
            a|A) stop_all_sessions || true; continue ;;
        esac
        if i=$(pick_session_index "$choice"); then
            use_session "$i" || exit 1
            return 0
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
        load_model_result "$result" || warn "$(localize '已忽略格式不正确的模型配置' 'Ignored an invalid model config')"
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

wizard_choose() {
    python3 "$DIR/menu.py" "$UI_LANG" "$@"
}

# 先选择机器，未登记的会话只在选中后写入本机。
select_session() {
    local i sel labels=() indexes=()
    if [[ "${1:-}" != loaded ]]; then load_session_lines || return 1; fi
    for i in "${!SESS_NAMES[@]}"; do
        [[ -z "$SESSION_ARG" || "${SESS_NAMES[$i]}" == "$SESSION_ARG" || "${SESS_IDS[$i]}" == "$SESSION_ARG" ]] || continue
        if [[ "$HERMES" == 1 && "${SESS_HW[$i]}" == CPU ]]; then
            continue
        fi
        indexes+=("$i")
        labels+=("${SESS_LABELS[$i]}  ·  ${SESS_LINES[$i]#*Hardware: }")
    done
    if [[ ${#indexes[@]} -eq 0 ]]; then
        if [[ "$CONNECT" == 1 ]]; then
            err "$(localize '找不到匹配的运行中会话。请用 colab sessions 查看，或检查网页和 CLI 登录的账号。' \
                            'No matching VM is running. Check colab sessions and the account used in your browser and CLI.')"
        elif [[ ${#SESS_NAMES[@]} -eq 0 && "$DRIVE" != --drive-* ]]; then
            err "$(localize '当前没有运行中的机器。--session 只能连接已有会话。要开机，请指定 GPU 型号，例如 --gpu A100。' \
                            'No VMs are running. --session only connects to an existing VM. To start one, specify a GPU such as --gpu A100.')"
        elif [[ -n "$SESSION_ARG" ]]; then
            err "$(localize "找不到可连接的 GPU 会话 ${SESSION_ARG}。请用 colab sessions 核对会话名。" \
                            "No available GPU session named ${SESSION_ARG}. Check colab sessions.")"
        else
            err "$(localize '没有可连接的 GPU 会话。请用 colab sessions 查看已有会话。' \
                            'No available GPU session. Check colab sessions.')"
        fi
        return 1
    fi
    if [[ ${#indexes[@]} -eq 1 ]]; then
        sel=0
    elif [[ -t 0 ]]; then
        sel=$(wizard_choose "$(localize '选择会话' 'Choose a session')" "" "${labels[@]}")
        [[ "$sel" != -1 ]] || return 1
    else
        err "$(localize '多台机器正在运行，请加 --session 会话名' 'Multiple VMs running. Specify --session NAME')"
        printf '  %s\n' "${labels[@]}" >&2
        return 1
    fi
    use_session "${indexes[$sel]}"
}

# 使用 Colab CLI 自己的 Python 环境。只传会话和启动选项，凭据留在虚拟机上。
background_gateway() {
    local args=(--session "$SESSION" --lang "$UI_LANG")
    if [[ -n "$PROFILE" ]]; then args+=(--profile "$PROFILE"); fi
    if [[ "$DRIVE" == --drive ]]; then args+=(--drive); fi
    "$(colab_python)" "$DIR/kernel_gateway.py" "${args[@]}" "$@"
}

# 在内核中运行已配置好的网关。只传启动参数，凭据和权限始终留在 VM。
run_gateway_in_kernel() {
    local args=(--lang "$UI_LANG" --telegram --foreground --gateway-stage run)
    if [[ -n "$PROFILE" ]]; then args+=(--profile "$PROFILE"); fi
    if [[ "$DRIVE" == --drive ]]; then args+=(--drive); fi
    warn "$(localize '前台网关会占用 Colab 内核，GPU 仍消耗计算单元。另开 SSH 运行 hermes -p default gateway stop 可停止网关。' \
                     'The gateway occupies the Colab kernel. Colab compute unit usage continues. Use hermes -p default gateway stop over SSH.')"
    # --timeout 0 只取消本机 CLI 的输出等待超时。离开终端不保证远端任务已停止。
    python3 - "${args[@]}" <<'PY' | "$COLAB_BIN" exec -s "$SESSION" --timeout 0
import sys
print("import os, subprocess")
print(f"subprocess.run(['bash', os.path.expanduser('~/.config/google-colab/agent/hermes.sh'), *{sys.argv[1:]!r}], check=True)")
PY
}

# 本机决定是否交互。SSH 即使对非交互命令也可能分配伪终端。
interactive_model_setup() {
    [[ "$HERMES" == 1 && -z "$MODEL_ARG" && "$DRIVE" != --drive-* && -t 0 ]] || return 1
    [[ "$CHOOSE_MODEL" == 1 || "$HERMES_CHOOSE" == 1 ]] && return 0
    [[ "$NO_LAUNCH" == 0 && ( "$TELEGRAM_SETUP" == 1 || "$TELEGRAM" == 0 ) ]]
}

drive_mounted() {
    "$COLAB_BIN" ls -s "$SESSION" /content/drive 2>/dev/null | grep -E '^My ?Drive/?[[:space:]]*$' >/dev/null
}

mount_drive() (
    local attempt detail status reason
    drive_mounted && return 0
    info "$(localize '如弹出 Google 授权页，请在 2 分钟内完成授权，并回到这个终端按回车。' \
                     'If prompted by Google, grant access and press Enter in this terminal within 2 minutes.')"
    # 3 保留原终端，4 收集 CLI 错误。授权链接和回车提示实时显示，只提取授权成功标记。
    exec 3>&1
    for attempt in 1 2; do
        status=0
        detail=$({
            "$COLAB_BIN" drivemount -s "$SESSION" 2>&4 |
                tee -a /dev/fd/3 | sed -n '/^\[colab\] Credentials propagated\./s/.*/DRIVE_GRANTED/p'
        } 4>&1) || status=$?
        if [[ "$status" == 130 ]]; then return 130; fi
        # CLI 可能在内核报错时返回 0，也可能在挂载成功后才断线。
        drive_mounted && return 0
        if [[ "$status" == 0 || "$detail" == *DRIVE_GRANTED* || "$detail" == *"Connection was lost."* ]]; then
            sleep 2
            drive_mounted && return 0
        fi
        # 用户回车时，Google 可能刚确认授权，内核中的 drive.mount 却已结束。
        if [[ "$detail" == *DRIVE_GRANTED* ]]; then
            reason=$(localize 'Google 已确认授权，但未检测到 MyDrive。' 'Google granted access, but MyDrive is missing.')
        elif [[ "$detail" == *"Connection was lost."* ]]; then
            reason=$(localize '挂载时内核连接中断。' 'Kernel disconnected during mount.')
        elif [[ "$status" == 0 ]]; then
            reason=$(localize '未检测到 MyDrive，授权可能已超时。' 'MyDrive not found. Authorization may have timed out.')
            break
        else
            reason=$(localize "Drive 挂载失败（退出码 ${status}）。" "Drive mount failed (exit ${status}).")
            break
        fi
        if [[ "$attempt" == 1 ]]; then
            warn "$reason$(localize '正在原会话重试一次。' ' Retrying once on the same VM.')"
        fi
    done
    err "$reason$(localize "请检查网络和 Google 授权，用 --session $SESSION 在原机器上重试。" \
                          " Check your connection and Google authorization, then retry with --session $SESSION.")"
    return 1
)

# 一个包带齐运行时脚本。凭据只在 GPU 上输入和读取，不下载到外部电脑。
run_hermes() {
    local args=(--lang "$UI_LANG") package remote status=0
    if [[ -n "$MODEL_ARG" ]]; then
        args+=(--model "$MODEL_ARG")
    elif [[ "$HERMES_CHOOSE" == 1 ]]; then
        args+=(--choose)
    elif interactive_model_setup; then
        args+=(--choose-model)
    fi
    if [[ -n "$PROFILE" ]]; then args+=(--profile "$PROFILE"); fi
    if [[ "$TELEGRAM_SETUP" == 1 ]]; then
        args+=(--telegram-setup)
    elif [[ "$TELEGRAM" == 1 ]]; then
        args+=(--telegram)
    fi
    # 只有用户主动指定语言时才覆盖 Telegram 私聊保存的偏好。
    if [[ "$TELEGRAM" == 1 && ( "$LANG_SET" == 1 || -n "$TELEGRAM_LANG" ) ]]; then
        args+=(--telegram-lang "${TELEGRAM_LANG:-$UI_LANG}")
    fi
    if [[ "$NO_LAUNCH" == 1 ]]; then args+=(--no-launch); fi
    if [[ -n "$DRIVE" ]]; then args+=("$DRIVE"); fi
    if [[ "$FOREGROUND" == 1 || "$BACKGROUND_EXECUTION" == 1 ]]; then args+=(--foreground); fi
    if on_gpu_vm; then
        exec bash "$DIR/hermes.sh" "${args[@]}"
    fi
    # 交互配置需要 SSH 终端。准备成功后再由内核启动唯一一个网关。
    local ssh_args=("${args[@]}")
    if [[ "$FOREGROUND" == 1 || "$BACKGROUND_EXECUTION" == 1 ]]; then ssh_args+=(--gateway-stage prepare); fi

    info "$(localize "目标会话 $SESSION · Hermes" "Session $SESSION · Hermes")"
    if [[ "$BACKGROUND_EXECUTION" == 1 ]]; then
        warn "$(localize '网关将占用 Colab 内核并持续消耗算力。Colab 仍可能提前回收机器。' \
                         'The gateway will occupy the Colab kernel and use compute units. Colab can reclaim the VM early.')"
        if [[ -n "$SESSION_ARG" && "$TELEGRAM_SETUP" == 0 && ( "$CHOOSE_MODEL" == 1 || -n "$MODEL_ARG" ) ]]; then
            local switch_kernel
            switch_kernel=$(background_gateway --check --switch-model) || return 1
            if [[ -n "$switch_kernel" ]]; then
                ssh_args+=(--switch-kernel "$switch_kernel")
            fi
        else
            background_gateway --check || return 1
        fi
    fi
    if [[ -n "$DRIVE" ]]; then
        warn "$(localize '挂载后，虚拟机上的程序可以访问你的 Google Drive。只在可信会话中授权。' \
                         'Programs on this VM can access mounted Google Drive files. Authorize only trusted VMs.')"
        # 挂载授权需要用户在终端和浏览器中完成。非交互模式仅使用已挂载的网盘。
        if [[ -t 0 ]]; then mount_drive || return $?; fi
    fi
    package=$(mktemp)
    remote="/tmp/colab-agent-${package##*/}.tar.gz"
    COPYFILE_DISABLE=1 tar -czf "$package" -C "$DIR" hermes.sh hermes_colab.py hermes_drive.py telegram_roles.py menu.py remote-init.sh
    if ! "$COLAB_BIN" upload -s "$SESSION" "$package" "$remote"; then
        rm -f "$package"
        err "$(localize '上传失败，未运行安装脚本' 'Upload failed. Installer was not run')"
        return 1
    fi
    rm -f "$package"
    # ssh -- CMD 分配交互终端，远程命令失败时也能获得真实退出码。
    # HOME 和位置参数需要在虚拟机上展开。
    # shellcheck disable=SC2016
    "$COLAB_BIN" ssh -s "$SESSION" -- bash -c '
        set -eu
        dir="$HOME/.config/google-colab/agent"
        mkdir -p "$dir"
        tar -xzf "$1" -C "$dir"
        rm -f "$1"
        shift
        exec bash "$dir/hermes.sh" "$@"
    ' colab-agent "$remote" "${ssh_args[@]}" || status=$?
    if [[ "$status" == 0 && "$BACKGROUND_EXECUTION" == 1 ]]; then
        background_gateway
        return
    fi
    if [[ "$status" == 0 && "$FOREGROUND" == 1 ]]; then
        run_gateway_in_kernel
        return
    fi
    if [[ "$status" == 255 && "$BACKGROUND_EXECUTION" == 1 ]]; then
        err "$(localize 'SSH 准备失败。请检查连接及 SSH 会话上限，未提交内核任务。' \
                        'SSH preparation failed. Check connectivity and SSH session limits. No kernel job submitted.')"
    elif [[ "$status" == 255 ]]; then
        warn "$(localize '若出现 HTTP 429，请退出已有 SSH 后重试，或在已有 SSH 中执行下行命令' \
                         'For HTTP 429, close the other SSH or run this in its terminal')"
        printf '  mkdir -p ~/.config/google-colab/agent && tar -xzf %q -C ~/.config/google-colab/agent && bash ~/.config/google-colab/agent/hermes.sh' "$remote"
        printf ' %q' "${args[@]}"
        printf '\n'
    fi
    return "$status"
}

# 先选聊天机器人的操作及运行方式。用户取消时不要登录或触碰云端。
chat_menu() {
    local action mode save
    action=$(wizard_choose "$(localize 'Telegram 聊天机器人' 'Telegram chat bot')" \
        "$(localize 'Hermes 和模型运行在 GPU 上。请使用独立的聊天机器人令牌。' 'Hermes runs on the GPU. Use a separate chat bot token.')" \
        "$(localize '首次绑定或修改权限 · 选择模型' 'Set up or edit access · choose a model')" \
        "$(localize '沿用已有权限启动' 'Start with saved access')" \
        "$(localize '切换模型 · 保留权限' 'Switch model · keep access')")
    case "$action" in
        0) TELEGRAM_SETUP=1; HERMES_CHOOSE=1 ;;
        1) ;;
        2) CHOOSE_MODEL=1 ;;
        *) return 1 ;;
    esac
    mode=$(wizard_choose "$(localize '聊天机器人运行方式' 'Chat bot run mode')" \
        "$(localize 'GPU 持续消耗 Colab 计算单元，Colab 仍可能提前回收机器。' 'Colab compute unit usage continues. Colab can reclaim the VM early.')" \
        "$(localize '内核后台执行 · Ultra / Pro+' 'Background kernel · Ultra / Pro+')" \
        "$(localize '前台连接 · 保留终端' 'Foreground · keep terminal open')" \
        "$(localize '虚拟机后台进程 · 内核可能空闲' 'VM background process · kernel may be idle')")
    case "$mode" in
        0) BACKGROUND_EXECUTION=1 ;;
        1) FOREGROUND=1 ;;
        2) ;;
        *) return 1 ;;
    esac
    save=$(wizard_choose "Google Drive" \
        "$(localize '挂载后，虚拟机中的程序可访问网盘文件。' 'Programs on the VM can access mounted Drive files.')" \
        "$(localize '恢复智能体并自动备份' 'Restore agent and enable auto-save')" \
        "$(localize '跳过 Google Drive' 'Skip Google Drive')")
    case "$save" in
        0) DRIVE=--drive ;;
        1) ;;
        *) return 1 ;;
    esac
    TELEGRAM=1
}

# 控制台先读本机状态，只在明确选择云端操作后准备 Colab。
setup_menu() {
    local where="$1" sel desc action status items=()
    while true; do
        HERMES=0 HERMES_CHOOSE=0 CHOOSE_MODEL=0
        TELEGRAM=0 TELEGRAM_SETUP=0 BACKGROUND_EXECUTION=0 FOREGROUND=0 DRIVE=""
        if [[ "$where" == local ]]; then
            desc=$(localize '当前在 Colab 虚拟机内 · 工作目录 /content' 'On the Colab VM · workspace /content')
            items=("$(localize '启用 Hermes · 选择智能体和模型' 'Start Hermes · choose agent and model')"
                   "$(localize 'Telegram · 设置管理员、问答用户和群' 'Telegram · admin, chat users and groups')"
                   "$(localize '安装或切换聊天模型' 'Install or switch chat models')"
                   "$(localize '普通聊天' 'Chat with the model')"
                   "$(localize 'Hermes + Google Drive · 恢复并自动备份' 'Hermes + Google Drive · restore and auto-save')")
        else
            status=$(python3 "$DIR/telegram_manager.py" --summary --lang "$UI_LANG") || status="?"
            desc=$(localize "个人 Colab  ·  管理机器人  ·  $status" "Personal Colab  ·  Manager bot  ·  $status")
            items=("$(localize '管理机器人     绑定、启停、日志' 'Manager bot      Bind, start, stop, logs')"
                   "$(localize '聊天机器人     Telegram 权限、启动、换模型' 'Chat bot         Telegram access, launch, model')"
                   "$(localize '会话管理       GPU 开机、连接、关机' 'Sessions         Start, connect or stop a GPU')"
                   "$(localize 'Hermes         选择智能体和模型' 'Hermes           Choose agent and model')"
                   "$(localize 'Google Drive   自动备份、手动备份、恢复' 'Google Drive     Auto-save, back up, restore')"
                   "$(localize '算力用量       运行中的会话、余额和消耗' 'Usage            Sessions, balance and rate')"
                   "$(localize '普通模型       给运行中的机器安装模型' 'Models           Install on a running VM')"
                   "$(localize 'colab-code     编辑当前项目' 'colab-code       Edit this project')")
        fi
        sel=$(wizard_choose "$(localize '控制台' 'Control panel')" "$desc" "${items[@]}" "$(localize '退出' 'Quit')")
        case "$where:$sel" in
            outside:0)
                python3 "$DIR/telegram_manager.py" --panel --lang "$UI_LANG" && continue
                ;;
            outside:1)
                chat_menu || continue
                HERMES=1
                ;;
            outside:2)
                LANG_SET=1
                return 0
                ;;
            outside:3|local:0) HERMES=1 HERMES_CHOOSE=1 ;;
            outside:4)
                action=$(wizard_choose "Google Drive" \
                    "$(localize '备份与恢复操作只使用已有机器。' 'Manual backup and restore use existing VMs only.')" \
                    "$(localize '启动 Hermes · 恢复并自动备份' 'Start Hermes · restore and auto-save')" \
                    "$(localize '立即备份智能体' 'Back up the agent now')" \
                    "$(localize '恢复缺少的文件' 'Restore missing files')")
                case "$action" in
                    0) DRIVE=--drive ;;
                    1) DRIVE=--drive-backup ;;
                    2) DRIVE=--drive-restore ;;
                    *) continue ;;
                esac
                HERMES=1 HERMES_CHOOSE=1
                ;;
            outside:5)
                prepare_colab
                "$COLAB_BIN" sessions && "$COLAB_BIN" usage || warn "$(localize '无法查询用量' 'Could not query usage')"
                ;;
            outside:6)
                prepare_colab
                if select_session; then
                    bash "$DIR/init.sh" --session "$SESSION" --lang "$UI_LANG"
                fi
                ;;
            outside:7) exec bash "$DIR/code.sh" ;;
            local:1) HERMES=1 HERMES_CHOOSE=1 TELEGRAM=1 TELEGRAM_SETUP=1 ;;
            local:2) exec bash "$DIR/remote-init.sh" --lang "$UI_LANG" ;;
            local:3)
                if [[ -x /usr/local/bin/chat ]]; then exec /usr/local/bin/chat; fi
                err "$(localize '请先安装聊天模型' 'Install a chat model first')"
                ;;
            local:4) HERMES=1 HERMES_CHOOSE=1 DRIVE=--drive ;;
            *) exit 0 ;;
        esac
        if [[ "$HERMES" == 1 ]]; then
            if [[ "$where" == local ]]; then run_hermes; fi
            prepare_colab
            if ! load_session_lines; then
                err "$(localize '无法读取会话，未申请机器。' 'Could not list VMs. No allocation attempted.')"
            elif [[ ${#SESS_NAMES[@]} -eq 0 && "$DRIVE" != --drive-* && ( "$TELEGRAM" == 0 || "$TELEGRAM_SETUP" == 1 ) ]]; then
                choose_gpu menu || continue
                GPU_SET=1
                return 0
            elif select_session loaded; then
                SESSION_ARG=$SESSION
                run_hermes
                exit 0
            fi
        fi
        read -r -p "$(localize '按回车返回菜单 ' 'Press Enter to return ')" _ || exit 0
    done
}

if [[ -n "$MANAGER" ]]; then
    if [[ "$MANAGER" == --manager-status || "$MANAGER" == --manager-stop ]]; then
        exec python3 "$DIR/telegram_manager.py" "--${MANAGER#--manager-}" --lang "$UI_LANG"
    fi
    if on_gpu_vm; then
        err "$(localize '请在 VPS 上启动管理机器人。' 'Run the manager on your VPS.')"
        exit 2
    fi
    if [[ "$MANAGER" == --manager-setup && ! -t 0 ]]; then
        err "$(localize '首次绑定需要交互终端。' 'Binding requires a terminal.')"
        exit 2
    fi
    setup_proxy
    ensure_colab_cli
    manager_args=(--lang "$UI_LANG")
    if [[ "$MANAGER" == --manager-setup ]]; then manager_args+=(--setup); fi
    if [[ "$MANAGER_BACKGROUND" == 1 ]]; then manager_args+=(--background); fi
    if [[ -n "$TELEGRAM_LANG" || "$LANG_SET" == 1 ]]; then
        manager_args+=(--telegram-lang "${TELEGRAM_LANG:-$UI_LANG}")
    fi
    # 管理进程复用同一份 OAuth 会话，无桌面钥匙串的 VPS 也只需在启动时授权。
    exec "$(colab_python)" "$DIR/telegram_manager.py" "${manager_args[@]}"
fi

if on_gpu_vm; then
    if [[ "$BACKGROUND_EXECUTION" == 1 ]]; then
        err "$(localize '请在 Mac 或本地电脑上使用 --background-execution。' 'Run --background-execution on your local computer.')"
        exit 2
    fi
    if [[ "$CONNECT" == 1 ]]; then
        err "$(localize '已经在虚拟机内，请在本地电脑上使用 --connect。' 'Already on the VM. Use --connect on your local computer.')"
        exit 2
    fi
    if [[ -n "$SESSION_ARG" ]]; then
        err "$(localize '已在虚拟机内，请去掉 --session' 'Already on the VM. Omit --session')"
        exit 2
    fi
    if [[ "$HERMES" == 1 ]]; then run_hermes; fi
    if [[ -t 0 && "$GPU_SET" == 0 && -z "$MODEL_ARG" && "$INSTALL_ALL" == 0 ]]; then
        setup_menu local
    fi
    args=(--lang "$UI_LANG")
    if [[ -n "$MODEL_ARG" ]]; then args+=(--model "$MODEL_ARG"); fi
    if [[ "$INSTALL_ALL" == 1 ]]; then args+=(--all); fi
    exec bash "$DIR/remote-init.sh" "${args[@]}"
fi

if [[ "$CONNECT" == 1 ]]; then
    prepare_colab
    select_session
    exec "$COLAB_BIN" ssh -s "$SESSION"
fi

if [[ "$HERMES" == 1 && "$GPU_SET" == 0 ]]; then
    prepare_colab
    select_session
    run_hermes
    exit 0
fi

if [[ -t 0 && "$GPU_SET" == 0 && -z "$MODEL_ARG" && "$INSTALL_ALL" == 0 ]]; then
    setup_menu outside
elif [[ ! -t 0 && "$GPU_SET" == 0 && -z "$MODEL_ARG" && "$INSTALL_ALL" == 0 ]]; then
    usage
    exit 0
fi
if [[ "$HERMES" == 0 && -t 0 && "$LANG_SET" == 0 ]]; then
    prepare_colab
    choose_lang
fi
if [[ "$HERMES" == 0 && "$GPU_SET" == 0 && -t 0 && -z "$MODEL_ARG" && "$INSTALL_ALL" == 0 ]]; then
    prepare_colab
    if choose_existing_or_new; then
        CONNECT=1
    fi
fi

show_connect_panel() {
    python3 - "$UI_LANG" "$(gpu_label)" "$SESSION" <<'PY'
import sys
lang, gpu, session = sys.argv[1:4]
if lang == "en":
    rows = [
        ("title", f"  Connecting    {gpu}    session {session}"),
        ("rule", ""),
        ("head", "  Chat"),
        ("text", "  After installing the model or agent, run"),
        ("cmd", "  chat"),
        ("cmd", "  hermes --cli   (Hermes Agent)"),
        ("text", "  Type exit to leave the VM."),
        ("gap", ""),
        ("head", "  Edit code on this Mac"),
        ("text", "  Type exit first, then run this on the Mac:"),
        ("cmd", "  cd your-project && colab-code"),
    ]
else:
    rows = [
        ("title", f"  正在连接    {gpu}    会话 {session}"),
        ("rule", ""),
        ("head", "  聊天"),
        ("text", "  装好模型或智能体后可使用以下命令"),
        ("cmd", "  chat"),
        ("cmd", "  hermes --cli   (Hermes Agent)"),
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

# 只申请个人 Colab 会话。不会根据环境变量、旧配置或 gcloud 自动选择项目。
colab_allocate() {
    local py alloc_args cli
    py=$(colab_python)
    if [[ -f "$DIR/alloc.py" ]]; then
        alloc_args=(new --gpu "$GPU" --session "$SESSION" --lang "${UI_LANG:-zh}")
        if [[ "$HIGH_MEM" == 1 ]]; then
            alloc_args+=(--high-mem)
        fi
        exec "$py" "$DIR/alloc.py" "${alloc_args[@]}"
    fi
    cli=(new -s "$SESSION" --gpu "$GPU")
    if [[ "$HIGH_MEM" == 1 ]]; then
        cli+=(--high-mem)
    fi
    exec "$COLAB_BIN" "${cli[@]}"
}

stop_allocation_client() {
    # 只停止本地申请进程。已送达服务端的请求可能成功，绝不能自动释放或重发。
    if kill -TERM "$1" 2>/dev/null; then
        sleep 1
        kill -KILL "$1" 2>/dev/null || true
    fi
    wait "$1" 2>/dev/null || true
}

# 申请一次。成功返回 0。失败返回 1，日志在 ALLOCATE_LOG，退出码在 ALLOCATE_STATUS。
try_allocate_once() {
    local pid start label elapsed
    ALLOCATE_LOG=$(mktemp)
    colab_allocate >"$ALLOCATE_LOG" 2>&1 &
    pid=$!
    trap 'stop_allocation_client "$pid"; rm -f "$ALLOCATE_LOG"; exit 130' INT TERM HUP
    start=$SECONDS
    label=$(localize "向个人 Colab 账号申请 ${GPU_LABEL}" "Requesting ${GPU_LABEL} from personal Colab")
    while kill -0 "$pid" 2>/dev/null; do
        elapsed=$((SECONDS - start))
        if (( elapsed >= ALLOCATE_TIMEOUT || SECONDS >= ALLOCATE_END )); then
            stop_allocation_client "$pid"
            trap - INT TERM HUP
            ALLOCATE_STATUS=124
            return 1
        fi
        if [[ -t 1 ]]; then
            printf '\r  %b→ %s · %ds%b' "$BRIGHT_CYAN" "$label" "$elapsed" "$NC"
        elif (( elapsed % 30 == 0 )); then
            info "$label · ${elapsed}s"
        fi
        sleep 1
    done
    trap - INT TERM HUP
    if [[ -t 1 ]]; then printf '\n'; fi
    if wait "$pid"; then
        ALLOCATE_STATUS=0
        grep -E 'READY|ready|Creating session' "$ALLOCATE_LOG" || true
        return 0
    else
        ALLOCATE_STATUS=$?
        return 1
    fi
}

session_is_up() {
    local i requested_gpu="$GPU" requested_high="$HIGH_MEM"
    if ! load_session_lines; then
        err "$(localize '无法核对现有会话，已暂停申请。请检查 colab sessions' \
                        'Could not verify running sessions. Check colab sessions before retrying')"
        exit 1
    fi
    for i in "${!SESS_NAMES[@]}"; do
        [[ "${SESS_NAMES[$i]}" == "$SESSION" ]] || continue
        # 两种 A100 共用 a100。首次复用、重试和新开机都要核对 Google 返回的规格。
        use_session "$i" || exit 1
        if [[ "$GPU" != "$requested_gpu" || ( ( "$GPU" == A100 || "$GPU" == T4 ) && "$HIGH_MEM" != "$requested_high" ) ]]; then
            err "$(localize "会话 ${SESSION} 为 $(gpu_label)，与请求的 ${GPU_LABEL} 不符。" \
                            "Session ${SESSION} is $(gpu_label), requested ${GPU_LABEL}.")"
            err "$(localize "原会话仍在消耗 Colab 额度。用 --session ${SESSION} 连接原机器。换规格前请先备份并手动停止旧会话。" \
                            "The VM is still using Colab units. Use --session ${SESSION} to connect, or back it up and stop it before changing shape.")"
            exit 1
        fi
        return 0
    done
    for i in "${!SESS_NAMES[@]}"; do
        if [[ "${SESS_LINES[$i]}" == '[?]'* && "${SESS_HW[$i]}" == "$requested_gpu" ]]; then
            err "$(localize "有多台 ${requested_gpu}，请运行 colab-setup 选择已有机器。已取消新建。" \
                            "Multiple ${requested_gpu} VMs found. Choose one in colab-setup. No new VM requested.")"
            exit 1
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
    [[ "$ALLOCATE_STATUS" == 3 ]] || grep -Eiq 'HTTP 50[234]|capacity|temporarily unavailable|timed out|NO_RUNTIMES' "$log"
}

allocation_blocked() {
    local log="$1"
    grep -Eiq 'TOO_MANY_ACTIVE_RUNTIMES|^\[colab\] Too many active sessions' "$log"
}

# 旧机器占着名额时，关掉后再申请。关掉了返回 0。
offer_stop_then_retry() {
    local choice id
    load_session_lines || return 1
    echo
    if [[ "$UI_LANG" == "en" ]]; then
        warn "Google reported an active session limit while requesting ${GPU_LABEL}."
    else
        warn "申请 ${GPU_LABEL} 时，Google 提示运行中的会话数量已达上限。"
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
        echo "  1) Stop ALL listed VMs and erase their disks, then request ${GPU_LABEL} again"
        echo "  0) Quit"
        choice=$(ask "Choose" "0")
    else
        echo "  1) 停止以上全部机器并清空磁盘，然后重新申请 ${GPU_LABEL}"
        echo "  0) 退出"
        choice=$(ask "选择" "0")
    fi
    [[ "$choice" == 1 ]] || return 1
    for id in "${SESS_IDS[@]}"; do
        "$COLAB_BIN" stop -s "$id" || true
    done
    return 0
}

wait_before_retry() {
    local left="$1" label
    if [[ "$UI_LANG" == "en" ]]; then
        label="Next try for ${GPU_LABEL} in"
    else
        label="循环开机，下次申请 ${GPU_LABEL} 还要"
    fi
    while (( left > 0 && SECONDS < ALLOCATE_END )); do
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

# 只有用户主动选择换卡时才改变 GPU 或内存规格。
choose_allocate_retry() {
    local choice log="$1" remaining
    while true; do
        echo
        if [[ "$UI_LANG" == "en" ]]; then
            warn "Could not allocate ${GPU_LABEL} this time."
            if grep -q 'Terms of Service' "$log"; then
                warn "If this account is new, open https://colab.research.google.com/ and accept the Terms of Service, then continue."
            fi
            echo "  1) Start again now"
            echo "  2) Retry every ${ALLOCATE_RETRY_SECONDS}s (3 attempts total, 5 min limit, Ctrl+C to stop)"
            echo "  3) Choose a different GPU or RAM configuration"
            echo "  0) Quit"
        else
            warn "本次未能分配 ${GPU_LABEL}。"
            if grep -q 'Terms of Service' "$log"; then
                warn "如果是第一次用这个账号，先用浏览器打开 https://colab.research.google.com/ 同意服务条款，然后再继续。"
            fi
            echo "  1) 继续开机（马上再试一次）"
            echo "  2) 自动重试（每 ${ALLOCATE_RETRY_SECONDS} 秒，含首次最多 3 次，限 5 分钟，Ctrl+C 停止）"
            echo "  3) 重新选择 GPU 或内存规格"
            echo "  0) 退出"
        fi
        remaining=$((ALLOCATE_END - SECONDS))
        if (( remaining <= 0 )) || ! read -r -t "$remaining" -p "$(localize '选择' 'Choose') [0] > " choice; then
            ALLOCATE_CHOICE=quit
            return 0
        fi
        choice=${choice:-0}
        case "$choice" in
            1|y|Y|yes|YES) ALLOCATE_CHOICE=once; return 0 ;;
            2|l|L|loop) ALLOCATE_CHOICE=loop; return 0 ;;
            3) ALLOCATE_CHOICE=choose; return 0 ;;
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

# 含人工重试和换卡在内，整个流程共用尝试次数和截止时间。
allocate_new_session() {
    local attempt=1 loop=0 retryable status
    local ALLOCATE_RETRY_SECONDS=30 ALLOCATE_END=$((SECONDS + 300))
    local ALLOCATE_TIMEOUT="${COLAB_SETUP_ALLOCATE_TIMEOUT:-90}"
    if [[ ! "$ALLOCATE_TIMEOUT" =~ ^[1-9][0-9]?$ ]] || (( ALLOCATE_TIMEOUT > 90 )); then
        err "$(localize 'COLAB_SETUP_ALLOCATE_TIMEOUT 只能设置为 1 到 90 秒。' 'COLAB_SETUP_ALLOCATE_TIMEOUT must be 1 to 90 seconds.')"
        exit 2
    fi
    while true; do
        if (( attempt > 1 )) && session_is_up; then
            if [[ "$UI_LANG" == "en" ]]; then
                ok "Session ${SESSION} is already running"
            else
                ok "会话 ${SESSION} 已经开好了"
            fi
            return 0
        fi
        if (( SECONDS >= ALLOCATE_END )); then
            err "$(localize '已到 5 分钟申请上限，停止重试。' '5-minute allocation limit reached. No more retries.')"
            exit 124
        fi
        if (( attempt > 1 )); then
            if [[ "$UI_LANG" == "en" ]]; then
                info "Attempt ${attempt}/3 · ${GPU_LABEL}"
            else
                info "第 ${attempt}/3 次申请 ${GPU_LABEL}"
            fi
        fi
        if try_allocate_once; then
            rm -f "$ALLOCATE_LOG"
            if ! session_is_up; then
                err "$(localize "Google 已返回成功，但暂时无法核对 ${GPU_LABEL} 会话。请先用 colab sessions 检查。" \
                                "Google reported success, but the ${GPU_LABEL} session is unconfirmed. Check colab sessions.")"
                exit 1
            fi
            return 0
        fi
        if [[ "$ALLOCATE_STATUS" == 124 ]]; then
            rm -f "$ALLOCATE_LOG"
            err "$(localize '申请超时，已停止重试。请先查看运行中的会话，Google 可能已收到申请。' 'Allocation timed out. No retry. Check sessions first as Google may have received the request.')"
            exit 124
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
        if (( attempt >= 3 || SECONDS >= ALLOCATE_END )); then
            cat "$ALLOCATE_LOG" >&2
            rm -f "$ALLOCATE_LOG"
            err "$(localize '已到申请上限（最多 3 次或 5 分钟），停止重试。' 'Allocation limit reached (3 attempts or 5 minutes). No more retries.')"
            exit "$status"
        fi
        if allocation_blocked "$ALLOCATE_LOG"; then
            cat "$ALLOCATE_LOG" >&2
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
                warn "Still cannot get ${GPU_LABEL} on the command-line interface."
            else
                warn "命令行接口还是申请不到 ${GPU_LABEL}。"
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
            choose)
                choose_gpu
                SESSION=$(session_name_for "$GPU")
                GPU_LABEL=$(gpu_label)
                loop=0
                ;;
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
GPU_LABEL=$(gpu_label)
if [[ "$UI_LANG" == "en" ]]; then
    info "GPU ${GPU_LABEL}, session ${SESSION}"
    if [[ -n "$MODEL_ARG" ]]; then
        info "Models: ${MODEL_ARG}"
    elif interactive_model_setup; then
        info "Choose your Hermes model on the GPU before downloading."
    elif [[ "$HERMES" == 1 ]]; then
        info "Hermes will select a compatible model on the GPU."
    elif [[ "$INSTALL_ALL" == 1 ]]; then
        info "Models: every model that fits the GPU that actually starts"
    else
        info "After it starts, choose a model. Enter uses the default for the actual GPU."
    fi
else
    info "显卡 ${GPU_LABEL}，会话 ${SESSION}"
    if [[ -n "$MODEL_ARG" ]]; then
        info "模型: ${MODEL_ARG}"
    elif interactive_model_setup; then
        info "连接后会显示 Hermes 模型菜单，选定后才会下载。"
    elif [[ "$HERMES" == 1 ]]; then
        info "Hermes 将按实际显卡选择兼容模型。"
    elif [[ "$INSTALL_ALL" == 1 ]]; then
        info "模型: 实际开出来的这张卡放得下的全部"
    else
        info "开机后选择模型。直接回车就是这张实际显卡的默认模型。"
    fi
fi

prepare_colab

if session_is_up; then
    ok "$(localize "复用已有会话 ${SESSION}" "Reusing session ${SESSION}")"
else
    info "$(localize "新建个人 Colab 会话 ${GPU_LABEL}，使用账号的 Colab 额度" "Creating a ${GPU_LABEL} session using your personal Colab allowance")"
    allocate_new_session
fi

echo
if [[ "$UI_LANG" == "en" ]]; then
    echo -e "${BOLD}${BRIGHT_GREEN}============================================${NC}"
    echo -e "${BOLD}${BRIGHT_GREEN}  ★  OPENED    ${GPU_LABEL}  session ${SESSION}${NC}"
    echo -e "${BOLD}${BRIGHT_GREEN}============================================${NC}"
else
    echo -e "${BOLD}${BRIGHT_GREEN}============================================${NC}"
    echo -e "${BOLD}${BRIGHT_GREEN}  ★  开通成功    ${GPU_LABEL}  会话 ${SESSION}${NC}"
    echo -e "${BOLD}${BRIGHT_GREEN}============================================${NC}"
fi
echo

if [[ "$HERMES" == 1 ]]; then
    run_hermes
    exit 0
fi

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
