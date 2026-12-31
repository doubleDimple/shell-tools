# google-colab

在本机一键开一台 Google Colab GPU，装好环境和选中的开源模型，并用它修改本机项目。

Colab 机器大约 24 小时会被回收，磁盘一起清空。机器还在就运行 `init.sh`，机器没了就重新运行 `setup.sh`。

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

然后先选显卡。默认 T4。每一项标着每小时扣掉的计算单元，选 `0` 退出。Ultra 5x 大约 1000 个单元，T4 按 1.32 单元/小时大约能开满一个月。

机器开出来之后，再按这台机器的实际显卡列模型。第一项是这张卡的默认模型，直接回车就装它。可以多选、选全部，或者自己填任意 Ollama 标签。

不交互：

```bash
bash google-colab/setup.sh --gpu T4 --model qwen3:14b
bash google-colab/setup.sh --gpu T4 --model qwen3:14b,qwen2.5-coder:14b
bash google-colab/setup.sh --gpu T4 --all
bash google-colab/setup.sh --gpu A100 --high-mem --model llama3.1:70b
```

Qwen3 会再生成一个关掉推理的编程模型，避免思考文字混进代码。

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
bash google-colab/init.sh --session l4 --model qwen3:14b
```

没有开着的机器时，它会提示先开机。有多台时，优先用其中那台 GPU。

## 改本地项目

Colab 同时只允许一条 SSH。先退出已经打开的 `colab ssh`，再到项目目录：

```bash
cd 你的项目
colab-code
```

进去后用 `/add 文件` 加入要改的文件。脚本不会自动 git commit。上下文在 T4 上是 8192，一次只加正在改的文件。

只把端口转到本机，给别的编辑器用：

```bash
colab-code --tunnel
```

接口是 `http://127.0.0.1:11434/v1`。

## 登录机器

```bash
colab ssh -s t4
bash <(curl -fsSL https://raw.githubusercontent.com/doubleDimple/shell-tools/master/google-colab/remote-init.sh)
chat
speedtest
```

会话名就是显卡小写：`t4`、`l4`、`a100`、`g4`、`h100`。

## 限制

机器没有公网入口。Docker 装得上包，但容器里没有 systemd，也没有改 iptables 的权限，守护进程起不来。不要把这台机器公布到公网。
