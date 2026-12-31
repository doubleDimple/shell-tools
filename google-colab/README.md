# google-colab

在本机开一台 Google Colab GPU，装上 Ollama 和选中的开源模型。登录后自己聊天，或者用这台机器改本机项目里的代码。

机器没有公网地址。大约 24 小时会被回收，磁盘一起清空。机器还在就运行 `init.sh`，机器没了就重新运行 `setup.sh`。空闲也按小时扣计算单元，不用就 `colab stop`。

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

## 一键安装

在本机仓库里：

```bash
bash google-colab/setup.sh
```

或者：

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/doubleDimple/shell-tools/master/google-colab/setup.sh)
```

脚本会先检查本机有没有 `colab`。没有就自动安装到 `~/.local/bin/colab`。已经安装了就检查是否登录；没登录就走 Colab 自己的授权：终端里给出链接，用浏览器登录后把授权码粘贴回来。

每次运行都会先选语言：`1` 中文，`2` English。也可以用 `--lang zh` 或 `--lang en` 跳过这一步。

已经有机器时，先问连接、终止，还是新开。一台机器直接回车就是连接。`k` 终止一台，`a` 全部终止，终止前会再确认一次，因为磁盘会清空。`0` 退出。

新开时先选显卡。每一项标着每小时扣掉的计算单元。选 A100 时还会问要不要 80GB 高内存。选 `0` 退出。

机器开出来之后，再按这台机器的实际显卡列模型。第一项是这张卡的默认模型，直接回车就装它。可以多选、选全部，或者自己填任意 Ollama 标签。

不交互：

```bash
bash google-colab/setup.sh --gpu T4 --model qwen3:14b
bash google-colab/setup.sh --gpu T4 --model qwen3:14b,qwen2.5-coder:14b
bash google-colab/setup.sh --gpu T4 --all
bash google-colab/setup.sh --gpu A100 --model qwen3:32b
bash google-colab/setup.sh --gpu A100 --high-mem --model llama3.1:70b
```

## 已经登录到机器里

在虚拟机的终端里从 GitHub 下载并执行。脚本会读取这台机器的实际显卡，再列出放得下的模型，直接回车安装默认的那个。

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/doubleDimple/shell-tools/master/google-colab/remote-init.sh)
```

不要写成 `curl | bash`，那样终端被脚本占用，就选不了模型。

## 在 Mac 上给已经开着的机器安装

还没登录、想在 Mac 上操作时：

```bash
bash google-colab/init.sh
bash google-colab/init.sh --session a100 --model qwen3:32b
```

没有开着的机器时，它会提示先开机。有多台时，优先用其中那台 GPU。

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

## 手机上自己聊

机器人调用虚拟机上的 Ollama。Telegram 用长轮询，填上机器人 token 就能私聊。微信用企业微信智能机器人的出站长连接，不需要公网地址。个人微信没有这种官方接口，脚本不登录个人微信。

Telegram 的 `TG_ALLOWED_IDS` 留空时，谁私聊都会得到回复。写上 ID 后才只回复这些人。企业微信的白名单留空时，只告诉对方 userid，不调用模型。群消息直接忽略。发送「新对话」清空上下文。

先在虚拟机上装好模型，再登录：

```bash
colab ssh -s a100
bash <(curl -fsSL https://raw.githubusercontent.com/doubleDimple/shell-tools/master/google-colab/bot.sh)
```

第一次运行会写 `/root/colab-bot.env`。填好后再运行。加 `--daemon` 会放到后台，然后可以退出 SSH。

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/doubleDimple/shell-tools/master/google-colab/bot.sh) --daemon
```

Telegram：在 BotFather 创建机器人，把 token 写到 `TG_BOT_TOKEN`。不用填用户 ID。

企业微信：工作台 → 智能机器人 → API 模式 → 使用长连接。把 BotID 和 Secret 写到 `WECOM_BOT_ID`、`WECOM_BOT_SECRET`，把自己的 userid 写到 `WECOM_ALLOWED_IDS`。Secret 只显示一次。

配置示例在 `bot.env.example`。填好的 `/root/colab-bot.env` 不要提交。机器大约 24 小时会被清掉，token 和机器人会一起没，要重新写配置再启动。机器人开着，计算单元也继续扣。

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
