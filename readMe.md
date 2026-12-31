# 🐧 Linux 初始化脚本
> 一键式 Linux 系统初始化和配置脚本

## 📦 init.sh - 系统初始化脚本
### 使用方法
**第一步：下载脚本**
```bash
wget -O init.sh https://raw.githubusercontent.com/doubleDimple/shell-tools/master/init.sh && chmod +x init.sh
```
**第二步：运行脚本**
```bash
./init.sh
```

## 🚨 Debian 10 应急安装
> 适用于新系统无法安装任何命令的情况
```bash
bash << 'EOF'
export DEBIAN_FRONTEND=noninteractive
export NEEDRESTART_MODE=a
export NEEDRESTART_SUSPEND=1
apt install -y cloud-guest-utils || true
resize2fs /dev/sda2 || true
apt upgrade -y && apt full-upgrade -y && apt --purge autoremove -y && \
echo 'deb http://deb.debian.org/debian bullseye main contrib non-free
deb http://security.debian.org/debian-security bullseye-security main contrib non-free
deb http://deb.debian.org/debian bullseye-updates main contrib non-free' > /etc/apt/sources.list && \
apt update && apt upgrade --without-new-pkgs -y && apt full-upgrade -y && apt update && \
apt install -y lsb-release sudo wget curl && \
wget -O upgrade_and_init.sh https://raw.githubusercontent.com/doubleDimple/shell-tools/master/upgrade_and_init.sh && \
chmod +x upgrade_and_init.sh && \
./upgrade_and_init.sh
EOF

```

## ⚡ setUp-eth.sh
**下载脚本**
```bash
wget -O setUp-eth.sh https://raw.githubusercontent.com/doubleDimple/shell-tools/master/setUp-eth.sh && chmod +x setUp-eth.sh
```
**运行脚本**
```bash
./setUp-eth.sh
```

## 🚀 smart-exec.sh - 加速下载脚本
> 智能加速脚本，优化下载速度和执行效率

**下载脚本**
```bash
wget -O smart-exec.sh https://raw.githubusercontent.com/doubleDimple/shell-tools/master/smart/smart-exec.sh && chmod +x smart-exec.sh
```

**运行脚本**
```bash
./smart-exec.sh
```

## traffic-monitor · 流量监控

服务器网卡日/月流量监控，阈值告警，Telegram 内联菜单配置；支持 **Master SSH 纳管多机**（`master enroll root@IP`）。

一键安装：

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/doubleDimple/shell-tools/master/traffic-monitor/install.sh)
```

目录：[`traffic-monitor/`](./traffic-monitor/)

## 🔑 ssh-setup · 一键 SSH 免密配置

生成/复用 ed25519 密钥，拷贝公钥到目标机，写入 `~/.ssh/config` 别名；支持跳板机（ProxyJump）。

一键运行：

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/doubleDimple/shell-tools/master/ssh-setup/ssh-setup.sh)
```

目录：[`ssh-setup/`](./ssh-setup/)

## google-colab · 一键开 Colab GPU 并改本地项目

选择显卡和开源模型，在 Colab 上装好 Ollama。同一个 `google-colab/setup.sh` 会判断当前是在 GPU 上还是在外面的电脑上，然后打开配置界面：方向键选择这台 GPU 上的模型，安装 Hermes。智能体跑在这台 GPU 上，用这里安装的模型。没有 `colab` 命令会自动安装，没登录会走 Colab 自己的授权。登录后运行 `chat` 自己对话；退出 SSH 后，在本机项目目录运行 `colab-code` 改代码。Telegram 只填机器人 token。企业微信走 `bot.sh`。个人微信不接入。

这台机器只给自己用。它没有公网地址，不要把聊天页面公开到互联网，也不要交给别人调用。会话大约 24 小时回收，磁盘清空，空闲也按小时扣计算单元。

显卡和默认模型：T4 16GB 用 `qwen3:14b`（约 1.32 单元/小时，1000 单元大约能开一个月）。A100 标准版 40GB 用 `qwen3:32b`（约 9.59 单元/小时，1000 单元大约 4 天）。70B 要 A100 高内存 80GB。单价以 `colab usage` 为准。

```bash
bash google-colab/setup.sh
```

目录：[`google-colab/`](./google-colab/)
