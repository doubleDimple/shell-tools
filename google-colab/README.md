# google-colab

在本机开一台 Google Colab GPU，装上 Ollama 和选中的开源模型。登录后自己聊天，或者用这台机器改本机项目里的代码。

机器没有公网地址。大约 24 小时会被回收，磁盘一起清空。同一个 `setup.sh` 会自己判断是在 GPU 上还是在外面的电脑上，再用面板选择装模型、装 Hermes，或装简单聊天机器人。空闲也按小时扣计算单元，不用就 `colab stop`。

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

| 显卡 | 显存 | 单元/小时 | 1000 单元大约 | 默认模型 |
| --- | --- | --- | --- | --- |
| T4 | 16GB | 1.32 | 31 天 | `qwen3:14b`，中文和代码 |
| L4 | 24GB | 2.73 | 15 天 | `gemma4:26b`。中文和代码改 `qwen3:14b` |
| A100 | 40GB | 9.59 | 4 天 | `qwen3:32b`，大约 20GB |
| A100 高内存 | 80GB | 13.10 | 3 天 | 仍推荐 `qwen3:32b`。70B 放得下，写中文代码还是 32B |
| G4 | 96GB | 12.35 | 3 天 | `llama3.1:70b`。中文和代码可改 `qwen3:32b` |
| H100 | 80GB | 约 18 | 2 天 | `llama3.1:70b`。中文和代码可改 `qwen3:32b` |

40GB 及以上的上下文是 16384，更小的卡是 8192。`colab-code` 一次只加入正在改的文件。

Qwen3 会再生成一个关掉推理的编程模型，避免思考文字混进代码。

### A100

标准版是 40GB，会话名 `a100`，大约 9.59 单元/小时。默认模型是 `qwen3:32b`。`llama3.1:70b` 要 80GB 高内存：

```bash
bash google-colab/setup.sh --gpu A100 --high-mem --model llama3.1:70b
```

命令行申请 L4、A100、G4、H100 可能申请不到。网页用的是另一条排队接口，这个脚本登不进去。申请失败时可以马上再试，或每 30 秒循环再试。这个账号第一次用 Colab 时，先用浏览器打开 <https://colab.research.google.com/> 同意服务条款。

## 一个入口

在外面的电脑上，或已经登录到 GPU 里，都运行这一个脚本：

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/doubleDimple/shell-tools/master/google-colab/setup.sh)
```

仓库里也可以：

```bash
bash google-colab/setup.sh
```

脚本先看自己跑在哪。在 Colab GPU 上（Linux，有 `/content`，并且有显卡或 Colab 的标记）直接给出这台机器的面板。在 Mac 或其他电脑上，给出外部面板。带 `--gpu`、`--model` 或 `--all` 时跳过面板，按参数安装。

在 GPU 上可以选：

1. 安装模型
2. 安装 Hermes 智能体（Telegram，能执行命令）
3. 安装简单聊天机器人（Telegram 或企业微信）
4. 进入 `chat`

在外部电脑上可以选：

1. 开机并安装模型
2. 给已经开着的机器安装模型
3. 给已经开着的机器安装 Hermes
4. 给已经开着的机器安装简单聊天机器人
5. 改本机项目代码
6. 查看余额和正在运行的机器
7. 终止一台机器

外面的电脑上，没有 `colab` 命令会自动安装到 `~/.local/bin/colab`。已经安装了就检查是否登录；没登录就走 Colab 自己的授权：终端里给出链接，用浏览器登录后把授权码粘贴回来。

每次还会先选语言：`1` 中文，`2` English。`--lang zh` 或 `--lang en` 可以跳过。

选「开机并安装模型」时，已经有机器会先问连接、终止，还是新开。一台机器直接回车就是连接。`k` 终止一台，`a` 全部终止，终止前会再确认一次，因为磁盘会清空。

新开时先选显卡。每一项标着每小时扣掉的计算单元。选 A100 时还会问要不要 80GB 高内存。机器开出来之后，再按实际显卡列模型。第一项是默认模型，直接回车就装它。

不交互：

```bash
bash google-colab/setup.sh --gpu T4 --model qwen3:14b
bash google-colab/setup.sh --gpu T4 --model qwen3:14b,qwen2.5-coder:14b
bash google-colab/setup.sh --gpu T4 --all
bash google-colab/setup.sh --gpu A100 --model qwen3:32b
bash google-colab/setup.sh --gpu A100 --high-mem --model llama3.1:70b
```

人已经在 GPU 的终端里、只想装模型时，面板的第一项会跑 `remote-init.sh`。也可以单独运行它。不要写成 `curl | bash`，那样终端被脚本占用，就选不了模型。

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/doubleDimple/shell-tools/master/google-colab/remote-init.sh)
```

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

## 手机上的 Hermes 智能体

在面板里选 Hermes。Telegram 上装的是 Nous Research 的 Hermes Agent，也就是爱马仕那种智能体：能在虚拟机上执行命令、读写文件、记住这次会话里做过的事。模型用这台机器上的 Ollama。只填 `TG_BOT_TOKEN`，不用填用户 ID。面板问 token 时输入不显示。机器上已经有 `/root/colab-bot.env` 就直接安装。

先装好模型。也可以自己写好配置后，在虚拟机里运行：

```bash
colab ssh -s a100
bash <(curl -fsSL https://raw.githubusercontent.com/doubleDimple/shell-tools/master/google-colab/hermes.sh) --daemon
```

Hermes 要求上下文至少 64000。脚本会用这个长度重启 Ollama。A100 40GB 跑 `qwen3:32b` 可能不够，放不下就改 `OLLAMA_MODEL=qwen3:14b`。谁知道这个机器人用户名，谁都能让它在虚拟机上执行命令。不要和简单聊天机器人同时占用同一个 token。机器回收后 Hermes 和记忆一起清掉，要重新运行。

简单聊天机器人只把消息转给模型。企业微信走这条：工作台 → 智能机器人 → API 模式 → 使用长连接，把 BotID 和 Secret 写进同一个配置文件。允许名单留空时只回 userid，不调用模型。个人微信没有这种官方接口。

配置示例在 `bot.env.example`。填好的 `/root/colab-bot.env` 不要提交。机器人开着，计算单元也继续扣。

## 常用命令

会话名就是显卡小写：`t4`、`l4`、`a100`、`g4`、`h100`。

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
