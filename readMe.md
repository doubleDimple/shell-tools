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

## google-colab · Colab GPU、开源模型和 Hermes Agent

**用手机管理 Colab**　按 [VPS 安装与 Telegram 管理机器人绑定步骤](./google-colab/README.md#在-vps-上安装和运行-colab-setup) 配置后，私聊机器人发送 `/menu` 即可选 GPU 开机、查看运行中实例、安装模型、查余额和关机。管理机器人常驻 VPS，关闭 Mac 后仍可使用。

用 `google-colab/setup.sh` 开机、管理会话和安装 Ollama 模型。运行 `chat` 对话，用 `colab-code` 编辑本机项目，或在 GPU 上启动 Hermes Agent，让它操作文件、运行命令、使用技能。终端使用无需 Telegram 凭据。要在私聊或群里使用 Hermes，另行配置[聊天机器人和管理员权限](./google-colab/README.md#telegram-管理员和普通用户)。

请勿把 Colab 虚拟机上的聊天页面公开到互联网。GPU 空闲时仍会扣计算单元，Colab 可能提前回收机器并清空虚拟机磁盘，请及时备份。

在仓库根目录运行以下命令。已配置 `colab-setup` 的 Mac 可以在任意目录用它代替 `bash google-colab/setup.sh`。

| 用途 | 命令 |
| --- | --- |
| 打开控制台 | `bash google-colab/setup.sh` |
| 在已开的 GPU 上启动 Hermes | `bash google-colab/setup.sh --hermes` |
| 开机或复用 A100，启动 Hermes | `bash google-colab/setup.sh --gpu A100 --hermes` |
| 开机或复用 H100，恢复记忆并自动备份 | `bash google-colab/setup.sh --gpu H100 --drive` |
| 只连接已有的 a100 并启用备份 | `bash google-colab/setup.sh --session a100 --drive` |
| 在已有 a100 上设置 Telegram 权限并启动 | `bash google-colab/setup.sh --session a100 --telegram-setup` |

`--drive` 会启用 Hermes。首次挂载 Google Drive 时按提示授权，挂载后虚拟机里的程序可访问网盘文件。控制台和管理机器人使用个人 Colab 账号的计算单元，无需填写 Google Cloud 项目 ID。退出 SSH 后 GPU 仍可能消耗额度，实际消耗以 `colab usage` 为准。

查看 [Mac 快捷命令、各型号开机与换机、GPU 内直接运行](./google-colab/README.md#快速上手) 和 [Google Drive 备份与恢复](./google-colab/README.md#用-google-drive-备份和恢复-hermes)。
