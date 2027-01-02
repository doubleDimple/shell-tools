# Google Colab · Ollama 和 Hermes Agent

在外部电脑或 Colab VM 内运行 `setup.sh`，选择开机、管理会话、安装模型、进入智能体，或用 Colab 的模型编辑本机项目。GPU 空闲时也会扣计算单元，用完记得运行 `colab stop -s 会话名`。

## 快速上手

**使用个人 Colab 额度**　`colab-setup` 和 Telegram 管理机器人通过官方 [Colab CLI 的会话接口](https://github.com/googlecolab/google-colab-cli/blob/main/docs/01_session_management.md) 申请 GPU，无需填写 Google Cloud 项目 ID、绑卡或开通 Cloud 结算。使用 [Google AI Ultra](https://support.google.com/googleone/answer/16286513?hl=zh-Hans) 时请登录享有权益的同一个 Google 账号。A100 等 GPU 会消耗账号内的 Colab 计算单元（CCU）。[免费层与订阅权益的限制](https://research.google.com/colaboratory/faq.html?hl=en)不同，GPU 供应随时变化。

先用控制台 **6 算力用量**、Telegram **算力余额** 或 `colab usage` 核对余额、每小时消耗和运行中的机器数。Colab 返回账号总余额，无法指定只扣其中某一笔赠送额度。脚本不自动购买计算单元，也不会在申请失败时改开 Compute Engine 或 Colab Enterprise。

**用手机管理 Colab**　按 [VPS 安装和 Telegram 绑定步骤](#在-vps-上安装和运行-colab-setup) 操作。关闭 Mac 后，仍可从手机选 GPU 开机，在运行中的实例上安装模型、查余额或关机。

**查命令**可以直接运行 `colab-setup --help` 或 `colab-setup -h`。速查表按 GPU 型号列出开机配置 Telegram、修改已有机器的权限、复用已保存权限的完整命令，也包含开启群问答、备份和关机步骤。查看帮助无需登录，不会申请机器。

**在 Mac 上**，已[配置快捷命令](#在-mac-上配置快捷命令)的用户可在任意目录运行 `colab-setup` 打开控制台。尚未配置时，在仓库根目录把下文的 `colab-setup` 换成 `bash google-colab/setup.sh` 即可。首次登录或挂载网盘时按提示完成 Google 授权。

例如，申请或复用 A100，启动 Hermes 并自动备份。

```bash
colab-setup --gpu A100 --drive
```

### 在 VPS 上安装和运行 colab-setup

**管理机器人常驻 VPS**，只接受你本人在 Telegram 私聊中的操作。即使 Colab 回收了 GPU，你也能用手机查看余额、重新选卡开机。**聊天机器人和模型运行在 Colab GPU 上**，需要聊天时再单独配置。两个机器人各用一枚令牌。

#### 第 1 步　在 VPS 下载并安装

在普通 SSH 终端执行。安装器自动创建 `colab-setup` 软链接。更新时也用这条命令。

```bash
curl -fsSL https://raw.githubusercontent.com/doubleDimple/shell-tools/master/google-colab/install.sh | bash
```

- Linux 的 root 用户会安装到 `/usr/local/share/colab-setup`，命令在 `/usr/local/bin/colab-setup`。普通用户的命令在 `~/.local/bin/colab-setup`。如果安装器提示 `export PATH=...`，在当前终端执行它给出的那一行。
- 首次使用的 Ubuntu / Debian 如果缺少依赖，运行 `sudo apt-get update && sudo apt-get install -y ca-certificates curl tar python3 python3-venv openssh-client` 再安装。已用 root 登录时省略两处 `sudo`。
- 安装不会登录 Google 或申请 GPU。后续绑定、启动和查看状态请使用同一个 VPS 用户。

#### 第 2 步　打开控制台

```bash
colab-setup
```

以后只需记住这一条命令。输入编号或按 ↑ ↓ 选择，回车确认，按 `q` 返回。普通终端使用数字菜单。打开面板时只查看本机的管理机器人状态，无需登录 Google，也不会开 GPU。

| 编号 | 菜单 | 能做什么 |
|---|---|---|
| 1 | 管理机器人 | 绑定、后台启动、查看状态和日志、重启或停止 VPS 上的管理机器人 |
| 2 | 聊天机器人 | 配置 Telegram 权限、沿用已有权限或换模型，选择运行方式和 Drive 备份 |
| 3 | 会话管理 | 选择 GPU 开机、连接已有机器或关机 |
| 4 | Hermes | 选择智能体和模型 |
| 5 | Google Drive | 启用自动备份、立即备份或恢复缺少的文件 |
| 6 | 算力用量 | 查看会话、余额和用量 |
| 7 / 8 | 普通模型 / colab-code | 给已有机器安装模型，或编辑当前项目 |
| 9 | 退出 | 关闭控制台，已在后台运行的管理机器人继续工作 |

需要直接执行命令时，运行 `colab-setup --help` 查看速查表。

#### 第 3 步　创建专用的 Telegram 管理机器人

1. 在 Telegram 私聊 [@BotFather](https://t.me/BotFather)，发送 `/newbot`，按提示设置名称和用户名，保存新机器人的 Token。与 Hermes 共用令牌会导致两个进程争抢消息。
2. 准备自己的 Telegram 个人数字 ID（正数）。不要填写群 ID 或用户名。
3. 确认你在 [Colab 网页](https://colab.research.google.com/) 使用的账号有相应的 GPU 权益。首次使用请先在网页同意服务条款。

#### 第 4 步　在 VPS 绑定并启动管理机器人

1. 在控制台选 **1 管理机器人 → 1 绑定并后台启动**，选择手机菜单语言（中文、English 或中文 + English）。首次启动会安装官方 Colab CLI。
2. 依次输入管理机器人 Token（输入时隐藏）和个人数字 ID。若仍提示填写项目 ID，请退出旧面板，重新执行第 1 步并运行 `colab-setup`。
3. 终端出现 Google 登录网址时，复制这次生成的完整链接，在手机或电脑的**浏览器**里打开，用有 Colab 权益的账号同意授权。
4. 复制授权完成后网页显示的**一次性授权码**，只粘贴到 VPS 的授权码输入框，按回车。输入时不会显示字符。不要把授权码发到聊天里。
5. 看到「管理机器人已转入后台」后，按回车返回菜单。按 `q` 逐级退出，即可断开 SSH、关闭 Mac。绑定本身不会开 GPU。

如果误把登录网址粘回终端，新版会提示重新输入。遇到 `InvalidGrantError` 或授权码已失效，按提示回车获取新链接，重新在浏览器授权即可。旧版已退回命令行时，先按第 1 步更新，再从控制台重新启动绑定。

**反复要求 Google 授权时，先看终端提示。**

- **Colab 登录**　[官方 CLI 默认使用系统钥匙串](https://github.com/googlecolab/google-colab-cli/blob/main/docs/01_session_management.md)。Linux VPS 没有可用钥匙串时，`colab-setup` 会为当前系统用户加密保存登录凭据。升级后可能需要再授权一次。之后在同一台 VPS 用同一用户启动管理机器人或使用控制台，可复用登录，过期的访问令牌由 CLI 尝试刷新。若 Google 撤销授权、刷新令牌失效或更换了系统用户，仍需重新登录。
- **Google Drive 挂载**　脚本会先检查当前会话是否已挂载。新虚拟机首次访问 Drive 时，[Google 可能要求单独授权](https://research.google.com/colaboratory/faq.html?hl=en)。不使用 Drive 时在聊天机器人菜单选「跳过 Google Drive」。

VPS 的加密缓存仅用于 `colab-setup` 及其子进程，不改系统钥匙串配置。在另一个终端单独运行 `colab` 仍可能要求登录。可以通过控制台的「6 算力用量」或 Telegram 的「算力余额」查看状态。

缓存文件 `~/.config/google-colab/auth/colab.enc` 与本地密钥 `~/.local/share/google-colab-auth/key` 的权限为 `600`，各自所在目录为 `700`。两者均留在 VPS。能读取两者的人也能使用你的登录凭据，请保护该系统账号，不要复制到 Drive 或发送给别人。退出登录时先停止管理机器人，再执行 `colab-setup --logout` 清除 CLI 的本地登录和连接令牌。此操作不会关机，也不会撤销 Google 账号的应用授权。

也可以用快捷命令直接绑定。加 `--telegram-lang both` 可启用双语管理菜单。

```bash
colab-setup --manager-setup --background
```

#### 第 5 步　在手机上使用管理菜单

私聊刚创建的管理机器人，发送 `/start` 或 `/menu`。第一次建议先点 **算力余额**，无需开机就能检查连接。

**已有 GPU**　点 **运行中实例 → 选一台 → 安装模型 → 选模型 → 确认安装**。也可以从主菜单点 **安装模型**，直接选一台正在运行的 GPU。

**还没开机**　点 **选 GPU 开机 → 选显卡 → 确认开机**。开机成功后，点 **为这台实例安装模型**，例如「为 a100 安装模型」，手动选模型并确认。只查看菜单不会下载模型。

| 私聊菜单 | 操作 |
| --- | --- |
| 选 GPU 开机 | 选 T4、L4、A100、G4 或 H100，核对个人 Colab 余额，再点「确认开机」。T4 和 A100 可选 High-RAM。失败时会区分 `outcome=5` 风控、快速 503（机房 IP/IPv6 受限）、权限/地区限制与容量超时 |
| 运行中实例 | 查看实测显存（已用/总计）、可用磁盘、开机时长、本地模型、Hermes 与 Drive 状态；支持网页已开 `?` 实例**一键登记会话名**、删除模型、查看脱敏日志、重启内核或关机 |
| Hermes 管理 | 在 TG 内直接设置独立聊天机器人 Token、问答用户、开放群和 Profile；一键在所选 GPU 上安装/验证 Hermes Agent（64K 上下文 + 工具调用测试），或直接在 Colab 内核后台启动/切换/停止聊天机器人网关 |
| 安装模型 | 按显存列出适配模型，也支持私聊输入**自定义本地 Ollama 模型标签**安装，或删除已有模型释放磁盘 |
| Google Drive | 支持在 TG 私聊内完成 **Google Drive 网页授权与挂载**（发授权链接 + 点击确认继续挂载），以及一键备份或恢复 Hermes 记忆与技能 |
| 网络与设置 | 一键运行 **VPS 开卡连通性诊断**、开启/关闭 **强制 IPv4**（解决海外双栈 VPS 因 IPv6 段导致无法开卡）、设置/清除 **出站代理**、切换菜单语言 |
| 安装状态 | 后台安装模型、部署 Hermes 或挂载网盘期间查看进度；任务期间仍可操作菜单，完成后自动私聊通知 |
| 算力余额 | 查询账号剩余计算单元、每小时用量和当前机器数（也可直接发 `/usage`、`/sessions`、`/lang`） |
| 选择关机 | 支持单台关机、**先备份 Hermes 到 Drive 再安全关机**（备份失败自动中止关机）以及多台实例一键全部关机 |

开机、安装和关机都需在 90 秒内确认一次。只用最新一条菜单，过期后发送 `/menu`。管理机器人不会执行聊天中的命令，也不会自动重开已被回收的机器。

一次安装一个模型，实例端限时 20 分钟。管理机器人会核对目标实例，下载后检查本地模型。若连接中断、超时或管理机器人重启，先到 **运行中实例 → 选一台** 查看已安装列表。运行会消耗 Colab 计算单元。模型保存在实例的临时磁盘，关机或回收后需重新下载。

#### 第 6 步　查看状态、停止或重启

运行 `colab-setup`，选 **1 管理机器人**。已绑定时可沿用配置后台启动。运行中可查看日志、重启或停止，重启和停止都要再次确认。**停止管理进程不会关闭 GPU**，需要释放算力时先备份，再用手机菜单关机。

也可以按需执行以下命令。

```bash
# 查看管理进程是否在运行
colab-setup --manager-status

# 停止管理进程，保留绑定和 GPU
colab-setup --manager-stop

# 沿用保存的配置在后台启动
colab-setup --manager --background

# 查看最近的后台日志
tail -n 50 ~/.config/google-colab/manager.log
```

- **更新**　用原来的 VPS 用户重新执行第 1 步，再运行 `colab-setup`，选择「1 管理机器人 → 重启管理机器人」。如果已停止，选「沿用配置后台启动」。在 Telegram 重新发送 `/menu` 获取新按钮。若旧版仍在前台且无法通过菜单停止，可在原终端按 `Ctrl+C` 停止，再从面板启动。
- **从旧版迁移**　新版控制台与管理机器人忽略旧的 `cloud-project` 文件、`COLAB_CLOUD_PROJECT` 和 gcloud 默认项目，无需删除原配置。底层工具 `alloc.py` 保留手动指定 `--project` 的旧版 Colab 公开接口，控制台和机器人都不会传此参数，也不会自动启用 Cloud API。
- **改绑定**　先停止管理进程，再选「修改绑定并后台启动」。令牌和管理员 ID 保存在 `~/.config/google-colab/manager.json`（权限 `600`），不会同步到 Colab 或 Drive。
- **VPS 重启后**　选「沿用配置后台启动」，使用同一 VPS 用户的 Colab 登录。更新旧版后，若此前没能保存登录，首次重启还需完成一次授权。

#### 在 VPS 上配置 Hermes 聊天机器人（可选）

**手机安装模型会保留当前 Hermes 配置。** 需要启用 AI 聊天时，在 VPS 上运行 `colab-setup`，选 **2 聊天机器人 → 首次绑定或修改权限**，选择运行方式和 Drive 备份，再按提示选择同一台实例、模型并配置另一枚聊天机器人 Token。已有配置时可选「沿用已有权限启动」或「切换模型」，这两项只使用已有机器。

下面以已开机的 `a100` 为例。有 Colab 后台执行权益时，也可用以下命令让 Colab 内核运行聊天网关。

```bash
colab-setup --session a100 --telegram-setup --drive --background-execution --telegram-lang both
```

按提示另行授权 Drive，等脚本确认 Telegram 已连接、断开后内核仍在执行，再关闭 SSH。要让 VPS 客户端保持连接，可把 `--background-execution` 换成 `--foreground` 并保留该终端。详见[聊天网关的几种运行方式](#关掉-mac-后继续用-telegram)。

`--background` 只管理 VPS 上的菜单进程。Colab 仍可能提前回收 GPU，管理机器人不会自动续开机器。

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

用 `colab sessions` 查看会话名。`--session` 和 `--gpu` 二选一。喜欢菜单操作时，运行 `colab-setup`，选择「会话管理」。有机器在运行时按 `n` 新开，再选 GPU。要同时启动智能体并备份，选择「Google Drive → 启动 Hermes」。

**从 A100 换到 H100** 时，如果使用命名智能体，备份和启动时都加上相同的 `--profile` 参数，例如 `--profile coder`。

1. 退出 Hermes 和 SSH，在 Mac 上运行 `colab-setup --session a100 --drive-backup` 保存最新状态。若自动备份已完成，可跳过手动备份。
2. 确认网盘有最新 ZIP，另存需要保留的项目文件。决定释放旧机器后再运行 `colab stop -s a100`，**这会清空旧机器的本地磁盘**。
3. 运行 `colab-setup --gpu H100 --drive`，使用同一 Google 账号授权并恢复智能体。

**A100 标准版与高内存版共用会话名 `a100`**。`--gpu A100` 请求标准版，加 `--high-mem` 请求高内存版。已有会话规格不符时，脚本会保留原机器并退出。继续用原机器可直接运行 `colab-setup --session a100 --drive`。要换规格，按上面的步骤备份并停止旧会话，再用目标规格开机。

[Colab CLI 的 `--high-mem`](https://github.com/googlecolab/google-colab-cli/blob/main/docs/01_session_management.md#3-machine-shape-shape) 指系统 RAM，不能保证分配到 80 GB 显存。可以在 GPU 终端运行 `nvidia-smi --query-gpu=name,memory.total --format=csv` 核对。申请失败时参见 [A100 开机排查](#a100-开机排查)。

### 登录 GPU 后直接运行

在 Mac 上连接已有会话。需要 Drive 时先挂载，已挂载时可跳过第一行。**挂载后，虚拟机中的程序和 Hermes 工具都可以访问网盘文件。**

```bash
REQUEST_TIMEOUT=60 colab drivemount -s a100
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

**已有多台 GPU**，用 `--session` 指定会话。**需要开机**，用 `--gpu` 创建或复用同名同规格会话。GPU 运行期间会消耗个人 Colab 计算单元。开机时可用的型号见 [Colab CLI 的说明](https://github.com/googlecolab/google-colab-cli/blob/main/docs/01_session_management.md)。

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

新机器选择 Hermes 时只安装智能体所需的组件。想加装 `chat`、`colab-code` 和测速工具，可以回到控制台选择「普通模型」。

安装后可在 GPU 上重新进入。用 `hermes profile list` 查看已有智能体，`hermes -p coder --cli` 打开名叫 `coder` 的智能体。使用默认智能体时执行以下命令。如果命令暂时不在 PATH 中，可用 `~/.local/bin/hermes`。

```bash
cd /content
hermes -p default --cli
```

试着让它做一个可以核对结果的任务。

> 查看当前 GPU 型号、显存占用和 /content 的剩余磁盘空间，整理成 Markdown 表格保存到 /content/gpu-report.md，再读回文件确认内容。

Hermes 默认可使用终端、文件和技能等[工具集](https://hermesagent.com/docs/reference/toolsets-reference)。命令在 Colab 虚拟机上执行，默认工作目录为 `/content`。保留 Hermes 自带的操作确认。首次安装跳过浏览器和桌面控制组件，部分联网工具另需凭据。

### 模型怎么选

在终端安装 Hermes 或运行 `--telegram-setup` 时，脚本会在下载前列出当前模型、已安装的兼容模型、按显存筛选的下载选项和「输入其他 Ollama 标签」。用方向键选择，回车确认。按 `q` 取消，不会提交网关任务。指定 `--model TAG` 可以跳过菜单。

**已经有机器人，想换模型**，在 Mac 上用原会话名，以下命令选一条。使用命名智能体时加上原来的 `--profile NAME`。

```bash
# 在原来的 a100 上手动选择，复用原来的 Telegram 权限和 Drive 备份
colab-setup --session a100 --telegram --choose-model --drive --background-execution

# 直接指定 Ollama 标签
colab-setup --session a100 --telegram --model gemma4:26b --drive --background-execution
```

内核中运行着同一机器人的后台任务时，这两条命令会先核对进程与权限，验证所选模型后再短暂重启网关。若有任务正在执行或内核属于其他程序，脚本会退出。换模型期间 Ollama 可能卸载旧模型，建议等机器人空闲时再操作。原先启用了 Drive 备份就保留 `--drive`。

- 日常用 `--telegram` 重启时，优先复用该智能体已保存的模型。`--choose-model` 只选择模型，不需要重填 Telegram 凭据。非交互安装和 `--no-launch` 仍可自动选择，手动选模型需要交互终端。
- 交互选择的模型若未通过工具调用或上下文检查，会返回菜单供你重选。通过 `--model` 指定的模型不兼容时直接报错。
- [Hermes 官方 Ollama 指南](https://hermesagent.com/docs/guides/local-ollama-setup) 要求至少 64,000 个上下文 token。部分 [Qwen3 标签](https://ollama.com/library/qwen3/tags) 只有 40K。聊天、写代码仍可继续使用原模型。
- 自动选择时，如果没有兼容的本地模型，脚本按 `nvidia-smi` 读取的总显存推荐并下载 [Qwen3.5](https://ollama.com/library/qwen3.5/tags)。A100 40GB、80GB 和 H100 默认用 `qwen3.5:35b`，较小的 GPU 用 `qwen3.5:9b`。当前空闲显存不足时，可以指定 `--model qwen3.5:9b`。
- 脚本为所选模型创建 `colab-hermes-…-64k` 别名，共用权重。原来的 `chat`、`colab-code` 和 Ollama 全局上下文不变。切换模型时 Ollama 可能卸载上一个模型。安装期间会请求一次无副作用的测试工具，检查返回结构和 `/api/ps` 的实际上下文，不执行模型返回的命令。
- 通过[官方安装脚本](https://hermesagent.com/docs/getting-started/installation)安装 Hermes。已有安装直接复用。首次修改所选智能体的 `config.yaml` 时备份为同目录下的 `config.yaml.pre-colab`。原有自定义终端后端保留。默认只在虚拟机上保存数据。换机时要保留记忆，请启用 `--drive`。

`ollama pull` 显示 `success` 表示模型已下载。创建别名、加载模型和验证工具调用时，脚本每 5 秒显示一次等待时间。若请求超时，在 GPU 终端用 `ollama ps` 和 `tail -n 40 /var/log/ollama.log` 查看状态。同一台机器上重试会复用已下载的权重。

### 用 Google Drive 备份和恢复 Hermes

从电脑终端选择「Hermes + Google Drive」，或在原命令后加 `--drive`。脚本会复用已挂载的网盘。需要挂载时，会调用 [Colab CLI 的 drivemount](https://github.com/googlecolab/google-colab-cli#readme)，按提示在浏览器里授权。**挂载后，虚拟机里的程序和 Hermes 工具都能访问网盘文件。** 只在自己信任的会话上使用。新机器可能需要[重新授权](https://research.google.com/colaboratory/faq.html)。

看到 Google 授权页后，请在 2 分钟内完成授权并回到原终端按回车。超过这个时间，终端可能仍在等回车，远端的挂载请求却已过期。已经授权时仍请按回车，让脚本确认挂载结果。

`colab-setup` 默认给内核连接留出 60 秒。遇到 `Connection was lost.` 或 CLI 已确认授权但挂载未完成时，脚本会复查网盘，仍未挂载就在原会话重试一次。取消或拒绝授权时不会自动重试。只有检测到 `MyDrive` 或 `My Drive` 才会继续交互安装。配置 Telegram 时还要输入凭据、选择模型，等终端确认网关已连接才可使用机器人。

**开机成功后挂载中断**时，先用 `colab sessions` 检查会话。已有机器仍可能消耗算力。要在原来的 `a100` 上继续首次配置 Telegram 并开启后台执行，可用以下命令。网络较慢时可以把连接等待时间调到 90 秒。

```bash
REQUEST_TIMEOUT=90 colab-setup --session a100 --telegram-setup --drive --background-execution
```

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

**已经在 GPU 的 SSH 里**，可以在电脑的另一个终端运行 `REQUEST_TIMEOUT=60 colab drivemount -s a100`。使用 Colab 网页时，也可在同一台机器的笔记本单元运行下面两行。回到 GPU 终端后执行 `bash setup.sh --hermes --drive` 或使用下文的远程入口加 `--drive`，去掉 `--session`。非交互启动和 GPU 端启动都要求事先挂载。

```python
from google.colab import drive
drive.mount("/content/drive")
```

每个智能体独立保存在 **我的云端硬盘 → Colab-Hermes → 智能体名**，默认名为 `default`。正常启动时，先从最新备份补齐缺少的文件，已有同名文件优先。配置好本机模型后保存一次。CLI 运行期间每 60 秒检查一次变化，正常退出时再检查一次。内容没变化就跳过上传。每个智能体保留最近 5 个版本。

- 保存 [长期记忆和人设](https://hermesagent.com/docs/user-guide/which-file-does-what)（`memories/MEMORY.md`、`memories/USER.md`、`SOUL.md`）、[本地技能](https://hermesagent.com/docs/user-guide/features/skills)及其辅助文件，以及记忆、显示、上下文压缩、终端超时等常用偏好。
- 跳过 `.env`、`auth.json`、常见密钥文件、符号链接、聊天数据库、日志、定时任务、模型权重和 `/content` 下的项目。模型按新机器重新配置。Telegram 等凭据需要重新提供。
- 备份是普通 ZIP，记忆或技能正文里手写的秘密也会被保存。不要分享备份目录，恢复前请确保来源可信。单份最多 4096 个文件、压缩前 64 MiB。
- `--telegram --drive` 在网关运行时定时备份。普通后台模式的备份错误记在 `~/.hermes/logs/colab-drive.log`。`--background-execution` 的错误记在 `~/.hermes/logs/colab-kernel.log`，`--foreground` 的错误显示在终端。这两种内核执行模式在网关正常退出时都会再保存一次。`--no-launch --drive` 只恢复和保存一次。直接运行 `hermes --cli` 不会启动定时备份。
- 同一智能体建议一次只在一台机器上使用。突然回收可能丢掉尚未同步的最新改动。主动关机前退出 Hermes，确认网盘里有最新 ZIP。若最新 ZIP 校验失败，先将它移到其他目录，再运行 `--drive-restore` 从上一份备份补齐缺失文件。

### Telegram 管理员和普通用户

一个机器人对应一个智能体。**只有脚本里配置的唯一管理员**可以用 Hermes 工具。管理员可以私聊，也可以在已开启的群里 @ 机器人或直接回复它执行任务。两种方式都保留 Hermes 的操作确认。普通问答直接调用这台 GPU 的 Ollama，不传工具、聊天历史、记忆、文件或被引用消息。

| 谁在什么地方发消息 | 处理方式 |
| --- | --- |
| 管理员私聊 | 使用 Hermes，可以操作终端和文件、管理群开关和提醒 |
| 管理员在已开放群内发 `@DemoBot 任务`、`/task@DemoBot 任务` 或点「回复」机器人 | 进入该群或话题的 Hermes 会话，可执行命令。结果和操作确认会出现在群内，只有本人能点击确认 |
| 私聊问答名单内的普通用户 | 仅文字问答，每次独立，不能调用工具或批准操作 |
| 已开放群的其他真人成员 | @ 或回复机器人仅文字问答。即便对方也是 Telegram 群管理员，仍然没有工具权限 |
| 已开放群的任何真人成员，包括管理员 | 用 `/ask@机器人用户名 问题` 仅文字问答 |
| 未开放群 | 不在群里回答。指定管理员加机器人进群、查群 ID 或向机器人提问时，机器人私聊管理员提供开关 |
| 未授权私聊、普通群聊、匿名发言或其他机器人 | 忽略 |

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
3. **问答群 ID** 可以先留空，在 Telegram 里逐个开启。也可以直接填类似 `-1001234567890` 的负数。多个群用英文逗号分隔。重新运行配置时，回车保留原值，输入 `-` 清空一整项可选名单。命令行更改在新网关启动成功后生效。

#### 在 Telegram 开启群问答和管理员任务

假设机器人的用户名为 `DemoBot`，请换成自己机器人的实际用户名。**拉进群后，管理员还要确认一次**。开启后群里所有真人成员都能提问，会消耗 GPU 时间。

1. 用配置中的管理员账号私聊机器人，发送 `/start`。网关显示已连接后，用该账号把机器人加入群。
2. **已经在群里**或没收到私聊提示时，用管理员的个人身份在群里单独发一条 `/id@DemoBot`。匿名管理员或以频道身份发言无法验证身份。
3. 在机器人私聊里核对群名和群 ID，点击「开启本群问答」。同一台机器上立即生效并保存。再次发送 `/id@DemoBot` 可以关闭。该群只认最近一次发出的按钮，重启后要重新获取按钮。
4. 在群里发 `/ask@DemoBot` 测试收发。机器人应立即回复使用提示，不调用模型。再发 `/ask@DemoBot 你好` 测试独立文字问答。
5. 在已开放群里发 `/whoami@DemoBot` 或 `@DemoBot 我是谁` 查看自己的机器人权限。脚本按发送者的 Telegram 数字 ID 直接回答，不依赖模型记忆，不展示数字 ID。每个群的对话历史相互独立，同一个管理员账号在各群的机器人权限相同。
6. 用管理员账号在群里发 `@DemoBot 请执行 pwd，返回实际输出`，或者发 `/task@DemoBot 请执行 nvidia-smi，只返回显卡型号`。还可以发 `/status@DemoBot` 等 Hermes 指令。如果普通 @ 没有送达，请使用 `/task@DemoBot`。

**管理员连续追问**。在已开放群里 @ 机器人、用 `/task@DemoBot` 或点「回复」机器人后，3 分钟内你在同一群、同一话题发的普通文字也会交给 Hermes，可以调用工具。例如先发 `@DemoBot 你好`，再发 `你的 CPU 和 GPU 是什么`。普通追问不会延长时间，其他人插话、改为回复别人、使用 `/ask@DemoBot`、关闭群问答或重启网关会结束连续追问。超时后可以再次 @ 或回复机器人。Telegram 需要能将普通群消息送达机器人，启用隐私模式时建议直接回复它。

**群内任务的输出和确认信息对群成员可见。** 涉及网盘、密钥和其他隐私时请私聊。脚本按消息发送人的 Telegram 数字 ID 核验管理员。群任务只接收管理员新发的文字，引用、转发、代发和编辑消息不能把他人的内容带入任务。需要直接上传附件时请私聊。关闭该群会同时停止接收新的群任务和普通问答。

建议保持 [Telegram 隐私模式](https://core.telegram.org/bots/features#privacy-mode) 开启。普通 @ 可能不会送达，请优先使用带用户名的命令或回复机器人。无需授予群管理员权限，机器人需要有权在目标群和话题里发文字。若 Telegram 拒绝管理员的群内测试回复，机器人会尝试私聊提示。

#### 关掉 Mac 后继续用 Telegram

在 Mac 上用 `--background-execution` 把 Telegram 网关交给 Colab 内核运行。适合有后台执行权益的账号，例如 [Google AI Ultra](https://developers.googleblog.com/colab-is-now-part-of-your-google-ai-plan/) 或 [Colab Pro+](https://research.google.com/colaboratory/faq.html)。只选下面一条命令，首次设置时按提示授权 Drive、填写机器人令牌和权限。换机后需要重新配置 Telegram。

```bash
# 新开或复用 A100，配置机器人并备份智能体
colab-setup --gpu A100 --telegram-setup --drive --background-execution

# 已有 a100 会话，首次配置或修改权限
colab-setup --session a100 --telegram-setup --drive --background-execution

# 同一台机器已配过机器人，复用保存的设置
colab-setup --session a100 --telegram --drive --background-execution
```

**等看到「断开本地连接后内核仍在执行」且命令返回，再关 Mac。** 机器人会占用一个内核，其他提交到该内核的任务可能排队。GPU 持续消耗计算单元，Colab 仍可能提前回收机器。脚本不会自动申请替代机器。

- 脚本先通过 SSH 配置模型、权限和备份，再用 Colab CLI 的 Python 客户端提交网关任务。机器人凭据留在虚拟机。网关核对进程、Telegram 连接和权限插件后返回就绪信号。脚本断开客户端，再查询同一个内核是否仍在执行。这项检查只反映启动当时的状态。
- 如果提示内核忙碌，脚本会退出。只换模型时可用[上面的换模型命令](#模型怎么选)。重新设置机器人前先等当前任务完成，在 Mac 运行 `colab-setup --connect --session a100`，进入 SSH 后执行 `hermes -p default gateway stop`，再用 `exit` 回到 Mac，按上面的已有会话命令启动。停止网关不会释放 GPU。
- 遇到超时或断网，先用 `colab sessions` 查看机器，私聊机器人发送 `/uptime`，再决定是否重试。`colab status` 的 [IDLE/BUSY 来自本地 CLI 记录](https://github.com/googlecolab/google-colab-cli/blob/main/docs/01_session_management.md)，断开后可能显示 IDLE。通过 SSH 可以查看 `~/.hermes/logs/colab-kernel.log` 和 `~/.hermes/logs/colab-gateway.log`。
- 如果希望保留本地终端，使用 `--foreground`。两个选项都省略时，网关在虚拟机中独立运行，例如 `colab-setup --session a100 --telegram --drive`。这种方式会让内核空闲，SSH 断开后[机器可能很快被回收](https://github.com/googlecolab/google-colab-cli/issues/160)。

#### Telegram 系统消息语言

管理员可在机器人私聊里切换语言，立即生效，无需重启。语言设置适用于这个机器人的全部群和私聊，涵盖身份核验、权限按钮、开关确认、空闲提醒、运行时长和脚本错误提示。普通用户和群内指令不能修改这项设置。

| 私聊指令 | 效果 |
| --- | --- |
| `/lang` | 查看当前设置和可用指令 |
| `/lang zh` | 中文，默认值 |
| `/lang en` | English |
| `/lang both` | 每条系统消息同时显示中文和英文 |

首次启用默认中文。`--lang en` 或 `--lang zh` 同步设置终端和机器人语言。`--telegram-lang zh|en|both` 单独设置机器人语言，优先于 `--lang`。例如在 Mac 上用以下命令开机，终端保持中文，机器人中英同显。

```bash
colab-setup --gpu A100 --telegram-setup --drive --background-execution --telegram-lang both
```

省略两个语言参数时，同一台机器、同一个机器人和管理员在重启网关或切换模型后会保留原设置。换机需要重新设置。语言设置不改变权限、提醒间隔和已开放的群。

模型对话默认按提问的语言回答。`/lang both` 只对脚本的固定回复生效，模型生成的内容、Hermes 自带指令和第三方报错保留原有输出。

#### 管理员私聊提醒

**每小时提醒默认开启。** 绑定后，虚拟机从开机起每满一小时，机器人私聊管理员一次，显示北京时间的开机时间、已运行时长、按 Pro+ 24 小时估算的剩余时间和参考结束时间。例如 06:43 开机，07:15 才绑定，第一次提醒在 07:43。聊天、切换前后台或重启网关不会重置开机时间，也不会补发错过的提醒。

[Google 说明](https://research.google.com/colaboratory/faq.html)中，Pro+ 在计算单元充足时可连续执行代码最长 24 小时。提醒采用这个时长作参考，实际回收可能更早，脚本不会定时关机。虚拟机被回收、网关停止或机器人无法私聊你时不会收到提醒。

**空闲提醒默认每 10 分钟一次**，与每小时提醒分别控制。首次绑定或更新此前没有保存间隔的机器人时自动开启。管理员先在手机上私聊机器人发送 `/start`，允许机器人私信自己。无需在 Mac 或 GPU 上另装定时任务。

| 私聊指令 | 效果 |
| --- | --- |
| `/uptime` | 立即查看已运行时长、估算剩余时间和每小时提醒状态 |
| `/uptime off` 或 `/uptime on` | 关闭或重新开启每小时提醒 |
| `/idle 10` | 连续 10 分钟没有有效聊天，静默私聊管理员一次。持续空闲时每隔 10 分钟再发一次，可指定 1 到 1440 分钟 |
| `/idle` | 查看是否开启和当前间隔 |
| `/idle off` | 关闭空闲提醒，同一台机器上用同一管理员重启网关后仍保持关闭。每小时提醒不受影响 |

管理员私聊和按钮操作、获准的私聊问答、已开放群里发给机器人的问题会重置空闲计时。普通群聊、陌生私聊和其他机器人不影响计时。两类提醒只发给管理员，不调用模型。设置保存在这台虚拟机上，同一管理员重启网关后继续生效。换管理员或换机后恢复默认设置。

**提醒只能证明发送时网关仍在运行。** 它不能保证 Colab 延长会话，也不能在机器被回收后发出掉线通知。关 Mac 后 GPU 仍可能消耗计算单元，请用 `colab sessions` 核对状态，确认备份完成后再用 `colab stop -s a100` 释放机器。

#### Colab 空闲回收与前台运行

[Colab CLI 的会话说明](https://github.com/googlecolab/google-colab-cli/blob/main/docs/01_session_management.md) 提到，后端依据内核执行和交互判断活跃情况。Telegram 收发消息、长轮询和 Ollama 模型常驻显存都不能保证机器持续在线。[Google 对 Pro+ 后台执行的说明](https://developers.google.com/workspace/admin/reseller/v1/how-tos/products#google_colab) 针对正在执行的笔记本，独立的 SSH 后台进程没有同样的保障。

在 **Mac** 上用 `--foreground` 让 Colab 内核执行网关任务。以下命令按需选一条。先用 `colab sessions` 核对会话名。已有机器用 `--session`，确实需要新开时才换成 `--gpu A100` 等规格。

```bash
# 首次配置并前台运行
colab-setup --session a100 --telegram-setup --foreground

# 同一台机器复用已保存的配置，同时备份智能体
colab-setup --session a100 --telegram --foreground --drive
```

- 脚本在 SSH 中准备环境和读取凭据，再用 `colab exec` 启动网关并等待它退出。运行时会占用该内核，其他提交到同一内核的任务可能排队。请保留终端。直接在 SSH 里运行 `bash setup.sh --telegram --foreground` 只会占用这个 SSH 终端。
- `--timeout 0` 只取消本地 CLI 等待输出的超时。不会模拟点击、定时调用模型或自动申请新机器。**GPU 仍会消耗 Colab 额度，Colab 也可能回收机器**。网关正常退出、额度耗尽和虚拟机被回收是不同情况。
- 关闭本机终端后，网关可能仍在运行。另开终端运行 `colab ssh -s a100`，再用 `hermes -p default gateway stop` 停止网关，恢复内核使用。关闭网关后，运行中的 GPU 仍会消耗计算单元。确认需要保留的文件已备份后，在 Mac 用 `colab stop -s a100` 释放机器。
- 需要全天在线时，建议把机器人和模型放在自己常开的机器上。[Colab Enterprise](https://docs.cloud.google.com/colab/docs/idle-shutdown) 也可以在新建运行时模板时关闭空闲关机。它使用独立的运行时配置和计费方式，当前脚本面向普通 Colab。

**手动使用网页笔记本时**，先在 Mac 用 `colab-setup --session a100 --telegram-setup --drive` 完成配置，在 GPU 的 SSH 中执行 `hermes -p default gateway stop` 停下原网关，退出 SSH。再在 Mac 运行 `colab url -s a100`，打开返回的链接，确认连接到同一台机器。只在自己的私有笔记本里运行这个单元，等网关连接后再关闭浏览器。未挂载网盘时去掉 `--drive`。已使用 `--background-execution` 时无需此步骤。

```python
!bash ~/.config/google-colab/agent/hermes.sh --telegram --foreground --drive
```

此时笔记本在执行实际的网关任务。按 [Colab 官方说明](https://research.google.com/colaboratory/faq.html)，Pro+ 在计算单元充足时支持最长 24 小时连续执行。Telegram 提醒不增加这个时长。

#### 重启、迁移和排查

```bash
# Mac 上复用已保存的权限并启动
colab-setup --session a100 --telegram

# GPU 上查看当前网关和默认智能体的配对
hermes -p default gateway status
hermes -p default pairing list
tail -n 40 ~/.hermes/logs/colab-gateway.log

# 只停止网关，运行中的 GPU 仍消耗 Colab 额度
hermes -p default gateway stop
```

- 首次启动也可预填 GPU 上权限为 `600` 的 `/root/colab-bot.env`，格式见 [bot.env.example](bot.env.example)。旧版 `TG_ALLOWED_IDS` 只有一个 ID 时可以沿用为管理员。多人名单必须明确指定一人，其他人按需重新加入问答名单。
- 角色按机器人保存在 GPU 的 `~/.hermes/colab-telegram/<机器人数字ID>.json`，私聊按钮和 `--telegram-setup` 都更新这份配置。token 在所选智能体的 `.env` 中。脚本不会把这两个文件同步到 Google Drive 或下载到 Mac。更换机器后要重新配置。
- 脚本为 Hermes 安装 [Telegram 消息处理插件](https://hermesagent.com/docs/developer-guide/plugins)。若发现额外配对或全局授权，会要求先检查。确认后可用 `hermes -p default pairing revoke telegram 用户数字ID` 撤销旧配对。使用命名智能体时替换 `default`。不要把问答用户或群加入 [Hermes 原生授权名单](https://hermesagent.com/docs/user-guide/messaging/telegram)，那会给他们智能体访问权限。

#### 使用普通聊天脚本 bot.sh

`bot.sh` 和 `bot.py` 直接调用 Ollama，没有 Hermes 工具或私聊开关。**不要让两个入口同时使用同一 token**。普通聊天不使用 Hermes 的 `TG_ADMIN_ID`、`TG_USER_IDS` 或 `TG_GROUP_IDS`。在 `/root/colab-bot.env` 中用 `TG_LANG=zh`、`TG_LANG=en` 或 `TG_LANG=both` 设置普通聊天版 Telegram 的固定回复语言，重启该脚本后生效。

1. 在 GPU 的 `/root/colab-bot.env` 填好 `TG_BOT_TOKEN`、`OLLAMA_MODEL`，把自己的数字 ID 填入 `TG_ALLOWED_IDS`，运行 `bash bot.sh`。
2. 先私聊机器人发 `/start`。名单内用户可在群里发 `/id@DemoBot`，机器人会私聊发回群 ID。
3. 在同一配置文件填 `TG_CHAT_GROUP_IDS=-1001234567890`，换成实际群 ID，多个用英文逗号分隔。重启该脚本后在群里发 `/ask@DemoBot 你好` 测试。群问答不读取或保存私聊上下文。

`TG_CHAT_GROUP_IDS` 留空不开群问答。`TG_ALLOWED_IDS` 同时限制私聊和已开放群内的提问者。**留空会允许任何人私聊及已开放群的所有真人成员提问**。在自己的常开主机上，也可以从项目目录运行 `python3 bot.py`，提前把这些配置设置为环境变量，确保本机 Ollama 已加载或下载所选模型。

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

## 显卡、计算单元消耗和适合的模型

表中列出每小时消耗的 Colab 计算单元，实测于 2026 年 12 月（H100 为 2026 年 7 月的估算值）。实际消耗以 `colab usage` 显示的 Usage rate 为准。按 1,000 个计算单元估算的总时长可以分多次使用，单次运行仍受 Colab 限制。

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

**所有 GPU 的申请都有限时。** Telegram 和非交互命令每次只申请一次。终端首次申请失败后，直接回车或输入 `0` 退出。输入 `1` 立即再试一次，`2` 每隔 30 秒自动重试，`3` 重新选卡。每轮含首次最多申请 3 次，5 分钟后不再提交，换卡不重置次数。按 Ctrl+C 可以提前停止。

单次申请最多等 90 秒。若请求超时，终端返回 `124` 并停止重试，Telegram 会提示核对会话。请求可能已经送达 Google，先查「运行中」或「6 算力用量」，确认没有新机器再尝试。终端可用 `COLAB_SETUP_ALLOCATE_TIMEOUT=60 colab-setup` 缩短单次等待时间（1 至 90 秒）。

如果 CLI 返回 HTTP 503，先查「运行中」或 `colab sessions`，避免重复申请。没有目标 GPU 时，可在 [Colab 网页](https://colab.research.google.com/) 用同一账号选择 A100 并连接，再回到 VPS 运行 `colab-setup`，选「会话管理」或「聊天机器人」连接[网页已开的机器](#在网页开好机器后从-mac-连接)。这个过程无需更改 Cloud 结算设置。

如果标准版能开、高内存版报错，先用 `colab sessions` 查看当前会话。两种规格分别显示为 `Shape: Standard` 和 `Shape: High-RAM`。没有同名会话时，可在 Mac 上申请高内存版并启动 Hermes。

```bash
colab-setup --gpu A100 --high-mem --drive
```

- **`NO_RUNTIMES`** 表示 Google 在这次申请中没有分配到机器。即使账号[具备申请资格](https://developers.google.com/colab/api/reference/rest/v1beta/runtimespecs/list)，依然可能没有余量。脚本不会自行换卡。非交互调用收到 `NO_RUNTIMES` 时返回退出码 3。
- **VPS 上连 T4 也无法创建（Mac 或网页却能开）**：通常是 VPS 默认优先走了 **IPv6**（部分机房 IPv6 段在 Google GeoIP 中归属异常），或 VPS 所在地区（如香港）/ 数据中心 ASN 被 Colab `/tun/m/assign` 接口限制（常表现为 1～3 秒内快速返回 HTTP 503 或 `outcome=5`）。可在 Telegram 管理菜单点 **⚙️ 网络与设置**，先运行 **VPS 开卡连通性诊断**，开启 **强制 IPv4** 或配置支持地区的出站代理（也可通过环境变量 `COLAB_PROXY` / `COLAB_FORCE_IPV4=1` 指定）；若遇到 `outcome=5` 请暂停重试，也可直接在手机浏览器打开 Colab 网页连接显卡后，回到 Telegram **运行中实例** 一键登记接管。
- **规格不符** 时先核对正在消耗额度的机器。脚本不会在不匹配的机器上自动安装模型或挂载 Drive。直接用 `--session a100` 可连接已有会话。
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

脚本会根据运行位置打开相应菜单。带 `--gpu`、`--model` 或 `--all` 时跳过主菜单，按参数安装。

- **Mac 或 VPS**　打开[控制台](#在-vps-上安装和运行-colab-setup)，选 1 管理机器人，选 2 配置聊天机器人，选 3 管理 GPU，选 4 启用 Hermes。
- **Colab 虚拟机内**　直接打开本机配置菜单，选 1 启用 Hermes，选 2 设置 Telegram 权限并启动。

界面支持数字或方向键选择，回车确认，`q` 取消。外部电脑首次执行需要访问 Colab 的操作时，脚本会检查 CLI 和登录状态。按需安装 `colab` 到 `~/.local/bin/colab`，在浏览器里打开终端显示的登录网址，再将网页给出的授权码粘贴回终端。

配置界面默认是中文。`--lang en` 改成英文。

选「会话管理」时，已经有机器会先问连接、终止，还是新开。一台机器直接回车就是连接。多台时输入编号连接，直接回车退出。`k` 终止一台，`a` 全部终止，终止前会再确认一次，因为磁盘会清空。

新开时先选显卡。每一项标着预计每小时消耗的计算单元。A100 标准版和高内存版分开列出。机器开出来之后，再按实际显卡列模型。第一项是默认模型，直接回车就装它。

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
bash test_install.sh
bash test_setup.sh
python3 -m unittest -v test_alloc test_hermes test_drive test_telegram test_kernel_gateway test_telegram_manager test_manager_background test_vm_models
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

`chat` 和 `speedtest` 要先登录机器。`colab stop` 成功释放机器后，它就不再消耗计算单元。

## 限制

- [Google Colab 官方说明](https://research.google.com/colaboratory/faq.html) 中，普通笔记本通常最多运行 12 小时，Pro+ 在计算单元充足时可连续执行代码最长 24 小时。资源、用量和空闲状态都会影响实际时长。虚拟机回收后需要重新安装环境和模型，重要文件请另存。
- 机器开着就扣单元，空着也扣。A100 40GB 按 9.59 单元/小时，1000 单元大约 4 天。
- 显卡不保证分到。余额够也可能暂时申请不到大卡。
- Ollama 只监听 `127.0.0.1:11434`。同时只能有一条 `colab ssh`，`colab-code` 占用这条连接时，交互式 SSH 会返回 HTTP 429。
- 容器里没有 systemd，也没有改 iptables 的权限。Docker 的包可以装上，守护进程起不来。
