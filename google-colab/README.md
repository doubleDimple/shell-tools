# Google Colab · Ollama 和 Hermes Agent

在外部电脑或 Colab VM 内运行 `setup.sh`，选择开机、管理会话、安装模型、进入智能体，或用 Colab 的模型编辑本机项目。GPU 空闲时也会扣计算单元，用完记得运行 `colab stop -s 会话名`。

## 快速上手

**在 Mac 上**，已[配置快捷命令](#在-mac-上配置快捷命令)的用户可在任意目录运行 `colab-setup` 打开控制台。尚未配置时，在仓库根目录把下文的 `colab-setup` 换成 `bash google-colab/setup.sh` 即可。首次登录或挂载网盘时按提示完成 Google 授权。

例如，申请或复用 A100，启动 Hermes 并自动备份。

```bash
colab-setup --gpu A100 --drive
```

### 在网页开好机器后从 Mac 连接

在 Colab 网页上等到笔记本连接成功，再在 Mac 上运行以下命令。它只登录已有机器，不会申请新机器、安装模型或挂载网盘。

```bash
colab-setup --connect
```

只有一台机器时直接进入 SSH。多台时按提示选择。也可以运行 `colab-setup`，选择「会话管理」，输入机器编号。网页保持连接即可，无需重启运行时。

`colab sessions` 中的 `[?]` 表示这台机器还没有本地会话名。选中后，脚本使用当前登录账号返回的连接信息，在 [Colab CLI 的本机会话文件](https://github.com/googlecolab/google-colab-cli/blob/main/docs/01_session_management.md) 中登记机器。例如一台 L4 通常会显示为 `[l4]`。遇到重名时，新名称会带有机器地址的末尾字符。会话文件包含连接凭据，请勿分享或提交到仓库。

**以 L4 为例**，下面的命令按需选择一条。要从 SSH 回到 Mac，先输入 `exit`。也可以直接选择 Hermes 或 Telegram，脚本会在首次连接时登记机器。

```bash
colab-setup --connect --session l4      # 只登录这台机器
colab-setup --session l4 --hermes       # 安装或启动 Hermes
colab-setup --session l4 --telegram-setup  # 设置机器人权限并启动
```

如果列表里没有网页上的机器，请先用 `colab whoami` 确认 Mac 和网页使用同一账号，再运行 `colab sessions`。如果登记失败，脚本会保留原机器。此功能已在 Google Colab CLI 0.8.1 上验证，依赖该版本的本地会话存储接口。

### 选择和切换 GPU

`--drive` 会启动 Hermes。首次使用会创建备份，以后从同一 Google Drive 中恢复所选智能体缺少的文件。只用 Hermes 时，把表中的 `--drive` 换成 `--hermes`，例如 `colab-setup --gpu H100 --hermes`。

| GPU | 开机或复用同名同规格会话 | 只连接已有会话 |
| --- | --- | --- |
| T4 | `colab-setup --gpu T4 --drive` | `colab-setup --session t4 --drive` |
| L4 | `colab-setup --gpu L4 --drive` | `colab-setup --session l4 --drive` |
| A100 标准版 | `colab-setup --gpu A100 --drive` | `colab-setup --session a100 --drive` |
| A100 高内存 | `colab-setup --gpu A100 --high-mem --drive` | `colab-setup --session a100 --drive` |
| G4 | `colab-setup --gpu G4 --drive` | `colab-setup --session g4 --drive` |
| H100 | `colab-setup --gpu H100 --drive` | `colab-setup --session h100 --drive` |

用 `colab sessions` 查看会话名。`--session` 和 `--gpu` 二选一。喜欢菜单操作时，运行 `colab-setup`，选择「会话管理」。有机器在运行时按 `n` 新开，再选 GPU。要同时启动智能体并备份，选择「Hermes + Google Drive」。

**从 A100 换到 H100** 时，如果使用命名智能体，备份和启动时都加上相同的 `--profile` 参数，例如 `--profile coder`。

1. 退出 Hermes 和 SSH，在 Mac 上运行 `colab-setup --session a100 --drive-backup` 保存最新状态。若自动备份已完成，可跳过手动备份。
2. 确认网盘有最新 ZIP，另存需要保留的项目文件。决定释放旧机器后再运行 `colab stop -s a100`，**这会清空旧机器的本地磁盘**。
3. 运行 `colab-setup --gpu H100 --drive`，使用同一 Google 账号授权并恢复智能体。

**A100 标准版与高内存版共用会话名 `a100`**。`--gpu A100` 请求标准版，加 `--high-mem` 请求高内存版。已有会话规格不符时，脚本会保留原机器并退出。继续用原机器可直接运行 `colab-setup --session a100 --drive`。要换规格，按上面的步骤备份并停止旧会话，再用目标规格开机。

[Colab CLI 的 `--high-mem`](https://github.com/googlecolab/google-colab-cli/blob/main/docs/01_session_management.md#3-machine-shape-shape) 指系统 RAM，不能保证分配到 80 GB 显存。可以在 GPU 终端运行 `nvidia-smi --query-gpu=name,memory.total --format=csv` 核对。申请失败时参见 [A100 开机排查](#a100-开机排查)。

### 登录 GPU 后直接运行

在 Mac 上连接已有会话。需要 Drive 时先挂载，已挂载时可跳过第一行。**挂载后，虚拟机中的程序和 Hermes 工具都可以访问网盘文件。**

```bash
colab drivemount -s a100
colab ssh -s a100
```

在 GPU 终端运行以下命令，脚本会自动识别当前机器。这里无需 `--gpu` 或 `--session`。没有挂载网盘时，把 `--drive` 换成 `--hermes`。

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/doubleDimple/shell-tools/master/google-colab/setup.sh) --drive
```

### 在 Mac 上配置快捷命令

`colab-setup` 是本机的启动脚本，`colab` 是官方 CLI。已配置过的电脑只需运行 `colab-setup --help` 检查。新电脑可在仓库根目录执行以下命令，创建目录软链接和启动脚本。若目标路径已存在，请先检查它的指向。

```bash
mkdir -p "$HOME/.local/bin"
if [ -f "$PWD/google-colab/setup.sh" ] && [ ! -e "$HOME/google-colab" ] && [ ! -L "$HOME/google-colab" ]; then
    ln -s "$PWD/google-colab" "$HOME/google-colab"
fi
if [ "$HOME/google-colab/setup.sh" -ef "$PWD/google-colab/setup.sh" ] &&
    [ ! -e "$HOME/.local/bin/colab-setup" ] && [ ! -L "$HOME/.local/bin/colab-setup" ]; then
    cat > "$HOME/.local/bin/colab-setup" <<'EOF'
#!/usr/bin/env bash
exec bash "$HOME/google-colab/setup.sh" "$@"
EOF
    chmod +x "$HOME/.local/bin/colab-setup"
fi
export PATH="$HOME/.local/bin:$PATH"
colab-setup --help
```

如果新开终端后找不到命令，把上面的 `export PATH` 那一行加到 `~/.zshrc`。也可以直接运行 `bash ~/google-colab/setup.sh`。仓库更新后快捷命令会使用最新的本地脚本。

## 一键运行 Hermes Agent（爱马仕）

**已经有一台 GPU**，从仓库根目录运行以下命令。它只连接运行中的会话，安装并验证后直接进入 Hermes 终端。无需云模型 API key 或 Telegram token。

```bash
bash google-colab/setup.sh --hermes
```

**已有多台 GPU**，用 `--session` 指定会话。**需要开机**，用 `--gpu` 创建或复用同名同规格会话。机器开着会持续计费。开机时可用的型号见 [Colab CLI 的说明](https://github.com/googlecolab/google-colab-cli/blob/main/docs/01_session_management.md)。

```bash
# 在已有 a100 上运行指定模型。未安装时会下载。
bash google-colab/setup.sh --hermes --session a100 --model qwen3.5:35b

# 从开机到进入智能体
bash google-colab/setup.sh --gpu A100 --hermes
bash google-colab/setup.sh --gpu H100 --hermes

# 复用已经创建的 Hermes 智能体，保留它的技能和记忆
bash google-colab/setup.sh --hermes --session a100 --profile coder

# 只做安装与测试，适合非交互脚本
bash google-colab/setup.sh --hermes --no-launch
```

**已经在 GPU 的 SSH 窗口里**，在有脚本的目录中运行 `bash setup.sh --hermes` 或 `bash hermes.sh`。从外部电脑启动遇到 HTTP 429，说明已有 SSH 占用连接。可以在已有窗口执行脚本打印的解包命令，或退出旧连接后重试。脚本不会强行断开旧连接。

新机器选择 Hermes 时只安装智能体所需的组件。想加装 `chat`、`colab-code` 和测速工具，可以回到控制台选择「给运行中的机器安装模型」。

安装后可在 GPU 上重新进入。用 `hermes profile list` 查看已有智能体，`hermes -p coder --cli` 打开名叫 `coder` 的智能体。使用默认智能体时执行以下命令。如果命令暂时不在 PATH 中，可用 `~/.local/bin/hermes`。

```bash
cd /content
hermes -p default --cli
```

试着让它做一个可以核对结果的任务。

> 查看当前 GPU 型号、显存占用和 /content 的剩余磁盘空间，整理成 Markdown 表格保存到 /content/gpu-report.md，再读回文件确认内容。

Hermes 默认可使用终端、文件和技能等[工具集](https://hermesagent.com/docs/reference/toolsets-reference)。命令在 Colab 虚拟机上执行，默认工作目录为 `/content`。保留 Hermes 自带的操作确认。首次安装跳过浏览器和桌面控制组件，部分联网工具另需凭据。

### 模型怎么选

- 优先复用已安装、支持工具调用且上下文足够的原始模型。交互菜单可选模型和已有智能体。命令行用 `--model` 明确指定一个标签。指定的模型不兼容时会报错，不会悄悄换模型。
- [Hermes 官方 Ollama 指南](https://hermesagent.com/docs/guides/local-ollama-setup) 要求至少 64,000 个上下文 token。部分 [Qwen3 标签](https://ollama.com/library/qwen3/tags) 只有 40K。聊天、写代码仍可继续使用原模型。
- 自动选择时，如果没有兼容的本地模型，脚本按 `nvidia-smi` 读取的总显存推荐并下载 [Qwen3.5](https://ollama.com/library/qwen3.5/tags)。A100 40GB、80GB 和 H100 默认用 `qwen3.5:35b`，较小的 GPU 用 `qwen3.5:9b`。当前空闲显存不足时，可以指定 `--model qwen3.5:9b`。
- 脚本为所选模型创建 `colab-hermes-…-64k` 别名，共用权重。原来的 `chat`、`colab-code` 和 Ollama 全局上下文不变。切换模型时 Ollama 可能卸载上一个模型。安装期间会请求一次无副作用的测试工具，检查返回结构和 `/api/ps` 的实际上下文，不执行模型返回的命令。
- 通过[官方安装脚本](https://hermesagent.com/docs/getting-started/installation)安装 Hermes。已有安装直接复用。首次修改所选智能体的 `config.yaml` 时备份为同目录下的 `config.yaml.pre-colab`。原有自定义终端后端保留。默认只在虚拟机上保存数据。换机时要保留记忆，请启用 `--drive`。

`ollama pull` 显示 `success` 表示模型已下载。创建别名、加载模型和验证工具调用时，脚本每 5 秒显示一次等待时间。若请求超时，在 GPU 终端用 `ollama ps` 和 `tail -n 40 /var/log/ollama.log` 查看状态。同一台机器上重试会复用已下载的权重。

### 用 Google Drive 备份和恢复 Hermes

从电脑终端选择「Hermes + Google Drive」，或在原命令后加 `--drive`。脚本会复用已挂载的网盘。需要挂载时，会调用 [Colab CLI 的 drivemount](https://github.com/googlecolab/google-colab-cli#readme)，按提示在浏览器里授权。**挂载后，虚拟机里的程序和 Hermes 工具都能访问网盘文件。** 只在自己信任的会话上使用。新机器可能需要[重新授权](https://research.google.com/colaboratory/faq.html)。

Mac 上的 Colab CLI 默认通过[系统钥匙串](https://github.com/googlecolab/google-colab-cli/blob/main/src/colab_cli/auth.py)管理登录令牌。启动脚本会检查登录状态，上传给 GPU 的脚本包和 Hermes 的 Drive 备份均不包含本机的 Colab 登录凭据。共享代码仓库不会共享你的授权。

```bash
# 已有 a100，立即保存一次。无需加载模型，也不会关机
bash google-colab/setup.sh --session a100 --drive-backup

# 在已有机器上启动并持续备份
bash google-colab/setup.sh --session a100 --hermes --drive

# 下次开机或复用同规格的 a100 会话，恢复默认智能体并启动
bash google-colab/setup.sh --gpu A100 --hermes --drive

# 恢复同名智能体，包括只在网盘有备份的智能体
bash google-colab/setup.sh --gpu H100 --drive --profile coder

# 仅恢复缺少的文件，不启动 Hermes
bash google-colab/setup.sh --session a100 --drive-restore --profile coder
```

**已经在 GPU 的 SSH 里**，可以在电脑的另一个终端运行 `colab drivemount -s a100`。使用 Colab 网页时，也可在同一台机器的笔记本单元运行下面两行。回到 GPU 终端后执行 `bash setup.sh --hermes --drive` 或使用下文的远程入口加 `--drive`，去掉 `--session`。非交互启动和 GPU 端启动都要求事先挂载。

```python
from google.colab import drive
drive.mount("/content/drive")
```

每个智能体独立保存在 **我的云端硬盘 → Colab-Hermes → 智能体名**，默认名为 `default`。正常启动时，先从最新备份补齐缺少的文件，已有同名文件优先。配置好本机模型后保存一次。CLI 运行期间每 60 秒检查一次变化，正常退出时再检查一次。内容没变化就跳过上传。每个智能体保留最近 5 个版本。

- 保存 [长期记忆和人设](https://hermesagent.com/docs/user-guide/which-file-does-what)（`memories/MEMORY.md`、`memories/USER.md`、`SOUL.md`）、[本地技能](https://hermesagent.com/docs/user-guide/features/skills)及其辅助文件，以及记忆、显示、上下文压缩、终端超时等常用偏好。
- 跳过 `.env`、`auth.json`、常见密钥文件、符号链接、聊天数据库、日志、定时任务、模型权重和 `/content` 下的项目。模型按新机器重新配置。Telegram 等凭据需要重新提供。
- 备份是普通 ZIP，记忆或技能正文里手写的秘密也会被保存。不要分享备份目录，恢复前请确保来源可信。单份最多 4096 个文件、压缩前 64 MiB。
- `--telegram --drive` 在网关运行时定时备份，错误日志在 `~/.hermes/logs/colab-drive.log`。`--no-launch --drive` 只恢复和保存一次。直接运行 `hermes --cli` 不会启动定时备份。
- 同一智能体建议一次只在一台机器上使用。突然回收可能丢掉尚未同步的最新改动。主动关机前退出 Hermes，确认网盘里有最新 ZIP。若最新 ZIP 校验失败，先将它移到其他目录，再运行 `--drive-restore` 从上一份备份补齐缺失文件。

### Telegram 管理员和普通用户

一个机器人对应一个智能体。只有**唯一管理员本人的 Telegram 私聊**进入 Hermes，保留 Hermes 的工具权限和操作确认。普通问答直接调用这台 GPU 的 Ollama，不传工具、聊天历史、记忆、文件或被引用消息，不把回答交给 Hermes 执行。

| 谁在什么地方发消息 | 处理方式 |
| --- | --- |
| 管理员私聊 | 使用 Hermes，可以操作终端和文件，确认按钮也只在这里生效 |
| 私聊问答名单内的普通用户 | 仅文字问答，每次独立，不能调用工具或批准操作 |
| 已开放群的真人成员，包括管理员 | 明确 `@机器人用户名 问题` 或 `/ask@机器人用户名 问题` 时才做文字问答，结果发在群里 |
| 未授权私聊、未开放群、普通群消息、匿名发言或其他机器人 | 忽略。管理员在群里查询群 ID 是唯一例外 |

#### 在 Mac 或 GPU 上配置

在 **Mac 任意目录**运行，以下示例使用已有的 `a100` 会话。也可用 `--gpu A100` 开机，或只运行 `colab-setup` 选择「Telegram · 设置管理员、问答用户和群」。

```bash
colab-setup --session a100 --telegram-setup
```

**已经登录 GPU** 时，在仓库的 `google-colab` 目录运行 `bash setup.sh --telegram-setup`。没有仓库时可以直接运行以下命令。

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/doubleDimple/shell-tools/master/google-colab/setup.sh) --telegram-setup
```

两个入口都在 GPU 端读取和保存设置。使用命名智能体时加上 `--profile coder`，需要自动备份时同时加上 `--drive`。首次使用时按提示输入 [BotFather](https://t.me/BotFather) 提供的 token，输入时隐藏内容。不要把 token 写入命令行、仓库或聊天记录。

1. **管理员个人 ID** 只填自己的 Telegram 数字用户 ID，例如 `123456789`。这个人可以操作 GPU，也可能访问已经挂载的网盘。不要填用户名、群 ID 或机器人 ID。
2. **私聊问答用户** 可以留空。允许朋友私聊问答时填 `234567890,345678901`。他们无需加入此名单也能在已开放群中提问。
3. **问答群 ID** 默认留空。管理员先私聊机器人发送 `/start`，再把机器人加入群，在群里发送 `/id@机器人用户名`。机器人会私聊管理员返回群 ID。重新运行 `--telegram-setup`，填入类似 `-1001234567890` 的负数。多个群用英文逗号分隔。
4. **更新和撤销** 时回车保留原值，输入 `-` 清空一整项可选名单。若要移除其中一人，输入剩余用户的完整名单。只有网关重启并确认权限插件加载成功后，才算应用完成。

建议保持 [Telegram 隐私模式](https://core.telegram.org/bots/features#privacy-mode) 开启，无需给机器人群管理员权限。如果普通 @ 没有送达，使用 `/ask@机器人用户名 北京的冬天有什么特点`。普通用户可以询问编程知识，模型也能返回代码文本，但不会在 GPU 上运行。群问答仍消耗 GPU 资源，请只开放信任的群。

#### 重启、迁移和排查

```bash
# Mac 上复用已保存的权限并启动
colab-setup --session a100 --telegram

# GPU 上查看当前网关和默认智能体的配对
hermes gateway status
hermes -p default pairing list
tail -n 40 ~/.hermes/logs/colab-gateway.log

# 只停止网关，GPU 仍按时计费
hermes gateway stop
```

- 首次启动也可预填 GPU 上权限为 `600` 的 `/root/colab-bot.env`，格式见 [bot.env.example](bot.env.example)。旧版 `TG_ALLOWED_IDS` 只有一个 ID 时可以沿用为管理员。多人名单必须明确指定一人，其他人按需重新加入问答名单。
- 角色按机器人保存在 GPU 的 `~/.hermes/colab-telegram/<机器人数字ID>.json`，后续以保存的权限为准，用 `--telegram-setup` 修改。token 在所选智能体的 `.env` 中。脚本不会把这两个文件同步到 Google Drive 或下载到 Mac。更换机器后要重新配置。
- 脚本为 Hermes 安装 [Telegram 消息处理插件](https://hermesagent.com/docs/developer-guide/plugins)。若发现额外配对或全局授权，会要求先检查。确认后可用 `hermes -p default pairing revoke telegram 用户数字ID` 撤销旧配对。使用命名智能体时替换 `default`。不要把问答用户或群加入 [Hermes 原生授权名单](https://hermesagent.com/docs/user-guide/messaging/telegram)，那会给他们智能体访问权限。
- 旧版 `bot.sh` 与 Hermes 的分级权限相互独立。不要让两者使用同一 token。企业微信普通聊天仍使用 `bot.sh`。

## 这台机器能做什么

- 自己聊天。`colab ssh` 登录后运行 `chat`。
- 改自己电脑上的代码。先退出 SSH，再在项目目录运行 `colab-code`。模型留在 Colab 上，本机只把 `127.0.0.1:11434` 转过来。
- 按显存跑更大的开源模型。T4 适合 14B，A100 40GB 适合 Qwen3 32B。

付费并且计算单元还有余额时，Colab 允许自己 SSH、自己使用界面。连接走 Colab 的登录通道，或者 SSH 转到你自己的电脑。

## 不要拿它对外提供服务

- 聊天页面留在自己这边。不要用 Tailscale Funnel、ngrok、Cloudflare Tunnel 把它公开到互联网。
- 不要把这台机器交给别人用，也不要把它当成别人可以调用的 API。
- 不要把它当成出口代理。
- Tailscale 只适合加进你自己的私网，给自己的设备用。这套脚本不安装 Tailscale，也不开放公网端口。

Colab 条款禁止文件托管、媒体分发，以及和交互式计算无关的 Web 服务，也禁止把 Colab 提供给第三方。付费账号同样要遵守。

## 显卡、单价和适合的模型

菜单里的单价是 2026-12 的测量值，H100 大约是 2026-07 的数。Google 会改价，以 `colab usage` 显示的 Usage rate 为准。下表按 1000 个计算单元估算，也就是 Ultra 5x 一个月的额度，并且假设机器一直开着。

| 显卡 | 参考显存 | 单元/小时 | 1000 单元大约 | 普通聊天默认模型 |
| --- | --- | --- | --- | --- |
| T4 | 16GB | 1.32 | 31 天 | `qwen3:14b`，中文和代码 |
| L4 | 24GB | 2.73 | 15 天 | `gemma4:26b`。中文和代码改 `qwen3:14b` |
| A100 标准版 | 以实测为准 | 9.59 | 4 天 | `qwen3:32b`，大约 20GB |
| A100 高内存 | 以实测为准 | 13.10 | 3 天 | `qwen3:32b`，实测 80GB 时可选 `llama3.1:70b` |
| G4 | 96GB | 12.35 | 3 天 | `llama3.1:70b`。中文和代码可改 `qwen3:32b` |
| H100 | 80GB | 约 18 | 2 天 | `llama3.1:70b`。中文和代码可改 `qwen3:32b` |

普通模型安装在 40GB 及以上使用 16384 上下文，更小的卡使用 8192。`colab-code` 一次只加入正在改的文件。

Qwen3 会再生成一个关掉推理的编程模型，避免思考文字混进代码。

### A100 开机排查

如果标准版能开、高内存版报错，先用 `colab sessions` 查看当前会话。两种规格分别显示为 `Shape: Standard` 和 `Shape: High-RAM`。没有同名会话时，可在 Mac 上申请高内存版并启动 Hermes。

```bash
colab-setup --gpu A100 --high-mem --drive
```

- **`NO_RUNTIMES`** 表示 Google 在这次申请中没有分配到机器。即使账号[具备申请资格](https://developers.google.com/colab/api/reference/rest/v1beta/runtimespecs/list)，依然可能超时。在交互终端输入 `1` 立即重试同一规格，`2` 每 30 秒重试，`3` 重新选择 GPU 或内存规格，`0` 退出。脚本不会自行换卡。循环中可按 Ctrl+C 停止。非交互调用收到 `NO_RUNTIMES` 时返回退出码 3。
- **规格不符** 时先核对正在计费的机器。脚本不会在不匹配的机器上自动安装模型或挂载 Drive。直接用 `--session a100` 可连接已有会话。
- **`TOO_MANY_ACTIVE_RUNTIMES`** 表示运行中的会话数量达到上限。直接回车会退出。选择停止列表中所有机器会清空它们的本地磁盘，请先确认已备份。

开机后，Hermes 和普通模型菜单都通过 `nvidia-smi` 读取显存。普通模型菜单无法读取时会提示，并默认按 40 GB 筛选 A100 的模型。首次使用 Colab 的账号需要在[网页](https://colab.research.google.com/)同意服务条款。

## 一个入口

在外面的电脑上，或已经登录到 GPU 里，都运行这一个脚本：

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/doubleDimple/shell-tools/master/google-colab/setup.sh)
```

仓库里也可以：

```bash
bash google-colab/setup.sh
```

脚本先看自己跑在哪。在 Colab GPU 上（Linux，有 `/content`，并且有显卡或 Colab 的标记）直接打开配置界面。在 Mac 或其他电脑上，也是同一个界面，配置写到正在运行的 GPU 上。带 `--gpu`、`--model` 或 `--all` 时跳过界面，按参数安装。

界面用方向键或 j/k 移动，回车确认，`q` 取消。第一项启用 Hermes，第二项设置 Telegram 权限并启动。没有运行中的机器时先选择 GPU。只需聊天和编程时，选「会话管理」开机，或给已有机器安装模型。

外面的电脑上，没有 `colab` 命令会自动安装到 `~/.local/bin/colab`。已经安装了就检查是否登录；没登录就走 Colab 自己的授权：终端里给出链接，用浏览器登录后把授权码粘贴回来。

配置界面默认是中文。`--lang en` 改成英文。

选「会话管理」时，已经有机器会先问连接、终止，还是新开。一台机器直接回车就是连接。多台时输入编号连接，直接回车退出。`k` 终止一台，`a` 全部终止，终止前会再确认一次，因为磁盘会清空。

新开时先选显卡。每一项标着每小时扣掉的计算单元。A100 标准版和高内存版分开列出。机器开出来之后，再按实际显卡列模型。第一项是默认模型，直接回车就装它。

不交互：

```bash
bash google-colab/setup.sh --gpu T4 --model qwen3:14b
bash google-colab/setup.sh --gpu T4 --model qwen3:14b,qwen2.5-coder:14b
bash google-colab/setup.sh --gpu T4 --all
bash google-colab/setup.sh --gpu A100 --model qwen3:32b
bash google-colab/setup.sh --gpu A100 --high-mem --model qwen3:32b
```

只想装模型、人已经在 GPU 的终端里时，可以单独运行 `remote-init.sh`。不要写成 `curl | bash`，那样终端被脚本占用，就选不了模型。

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/doubleDimple/shell-tools/master/google-colab/remote-init.sh)
```

### 用自己的 Cloudflare 域名缩短命令

假设域名已接入 Cloudflare，且 `go.example.com` 尚未使用。把下面的 `example.com` 换成自己的域名。

1. 在 DNS 里添加一条 [A 记录](https://developers.cloudflare.com/fundamentals/manage-domains/redirect-domain/)，名称填 `go`，地址填 `192.0.2.1`，开启代理（橙云）。这是专用于跳转的占位地址。
2. 在 **Rules → Overview → Create rule → Redirect Rule** 中选择[自定义筛选表达式](https://developers.cloudflare.com/rules/url-forwarding/single-redirects/create-dashboard/)，填写 `(http.host eq "go.example.com" and http.request.uri.path eq "/")`。
3. 选择静态跳转（Static），状态码选 `302`，关闭保留查询字符串，目标设为下面的地址并部署。

```text
https://raw.githubusercontent.com/doubleDimple/shell-tools/master/google-colab/setup.sh
```

```bash
# 先确认最终地址是上面的 GitHub 文件，状态码为 200
curl -fsSL -o /dev/null -w '%{http_code} %{url_effective}\n' https://go.example.com

# 打开控制台，或直接启动 Hermes
bash <(curl -fsSL https://go.example.com)
bash <(curl -fsSL https://go.example.com) --hermes
```

短域名只跳转安装入口。脚本及配套文件仍从 GitHub 的 `master` 分支下载，不需要在 Colab 上开放端口。

## 改本地项目

Colab 同时只允许一条 SSH。先退出已经打开的 `colab ssh`，再到项目目录：

```bash
cd 你的项目
colab-code
```

1. 在 Mac 上进入项目目录，不要在虚拟机里 `cd`。
2. 运行 `colab-code`。只改一个文件就写 `colab-code src/main.py`。
3. 用中文或英文说明要改什么。它会直接改这个目录里的文件。
4. 输入 `/undo` 撤销上一次修改，输入 `/exit` 退出。脚本不会自动 git commit。
5. 进去后用 `/add 文件` 加入要改的文件。上下文有限，一次只加正在改的文件。

只把端口转到本机，给别的编辑器用：

```bash
colab-code --tunnel
```

接口是 `http://127.0.0.1:11434/v1`。这个窗口不要关。模型名是安装时生成的编程模型，例如 `qwen3-32b-code`。

## 离线检查

在项目的 `google-colab` 目录运行。Python 测试需要 Python 3.10+ 和 PyYAML。完整的 Telegram 消息分发测试还需要 `python-telegram-bot==22.8`，缺少时会跳过这些用例。测试只用临时目录和模拟接口。

```bash
bash test_setup.sh
python3 -m unittest -v test_alloc test_hermes test_drive test_telegram
```

## 常用命令

脚本默认用显卡型号的小写形式命名会话，如 `t4`、`l4`、`a100`、`g4`、`h100`。具体名称以 `colab sessions` 为准。看到 `[?]` 时，可先运行 `colab-setup --connect`。

```bash
colab ssh -s a100
chat
speedtest
colab sessions
colab usage
colab stop -s a100
```

`chat` 和 `speedtest` 要先登录机器。`colab stop` 会停止这台机器的扣费。

## 限制

- 单次会话大约 24 小时。到点机器回收，系统和模型都要重装。权重和结果要另存，不要只放在机器磁盘上。
- 机器开着就扣单元，空着也扣。A100 40GB 按 9.59 单元/小时，1000 单元大约 4 天。
- 显卡不保证分到。余额够也可能暂时申请不到大卡。
- Ollama 只监听 `127.0.0.1:11434`。同时只能有一条 `colab ssh`，`colab-code` 占用这条连接时，交互式 SSH 会返回 HTTP 429。
- 容器里没有 systemd，也没有改 iptables 的权限。Docker 的包可以装上，守护进程起不来。
