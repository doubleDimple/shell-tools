# SSH Setup · 一键 SSH 免密配置

> 仓库路径：[`doubleDimple/shell-tools/ssh-setup`](https://github.com/doubleDimple/shell-tools/tree/master/ssh-setup)

在本机交互式完成：

1. 生成（或复用）`ed25519` 密钥  
2. `ssh-copy-id` 把公钥拷到目标机（可选经跳板机）  
3. 往 `~/.ssh/config` 追加 `Host` 别名，之后直接 `ssh 别名`

适合把多台 VPS / 内网机配成好记的别名登录。

---

## 一键下载并运行

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/doubleDimple/shell-tools/master/ssh-setup/ssh-setup.sh)
```

或：

```bash
wget -O ssh-setup.sh https://raw.githubusercontent.com/doubleDimple/shell-tools/master/ssh-setup/ssh-setup.sh
chmod +x ssh-setup.sh
./ssh-setup.sh
```

> 需要本机已安装 `ssh`、`ssh-keygen`、`ssh-copy-id`（macOS / 常见 Linux 一般自带或随 OpenSSH 提供）。

---

## 使用流程

运行后按提示填写：

| 项 | 说明 | 默认 |
|----|------|------|
| 目标别名 | 以后 `ssh` 用的名字，如 `vps2` | （必填） |
| 目标 IP / 域名 | 远端地址 | （必填） |
| 目标用户名 | SSH 用户 | `root` |
| 目标端口 | SSH 端口 | `22` |
| 是否跳板机 | `y` 则继续问跳板信息 | `n` |

**直连示例：**

```text
目标别名: vps2
目标 IP: 1.2.3.4
用户: root
端口: 22
跳板: n
```

完成后：

```bash
ssh vps2
```

**经跳板机示例：**

```text
目标别名: intranet
目标 IP: 10.0.0.8
跳板: y
跳板机别名: jump
跳板机 IP: 203.0.113.10
```

脚本会：

- 先把公钥拷到跳板机（若跳板别名尚未写过）  
- 再经 `ProxyJump` 拷到内网目标  
- 在 `~/.ssh/config` 里写入正确的 `Host jump` + `Host intranet`（`ProxyJump` 挂在目标 Host 下）

```bash
ssh intranet   # 自动经 jump
ssh jump       # 只连跳板
```

---

## 写入的 config 长什么样

直连大致为：

```sshconfig
Host vps2
    HostName 1.2.3.4
    User root
    Port 22
    IdentityFile ~/.ssh/id_ed25519
    IdentitiesOnly yes
    ServerAliveInterval 60
    ServerAliveCountMax 3
```

带跳板时还会多一段 `Host jump`，并在目标 Host 下增加：

```sshconfig
    ProxyJump jump
```

密钥默认路径：`~/.ssh/id_ed25519`（已存在则复用，不会覆盖）。

---

## 注意事项

- **别名已存在会直接退出**，避免重复追加搞乱 `config`；换个别名或先手改 `~/.ssh/config`。  
- 首次拷公钥需要输入**对方机器密码**（或该机已能免密则跳过输入）。  
- 生成密钥时使用**空密码短语**，方便自动化；若你更在意本机失窃风险，可自行 `ssh-keygen` 设密码后再跑本脚本（脚本会复用已有密钥）。  
- 跳板场景要求本机 → 跳板、跳板 → 目标均可连通；目标仅内网可达时，必须选跳板。  
- `IdentitiesOnly yes` 避免本机多把钥匙试到触发远端 `MaxAuthTries`。

测试免密是否成功：

```bash
ssh -o BatchMode=yes -o ConnectTimeout=10 你的别名 true && echo OK
```

---

## 审核改动说明（相对原始草稿）

| 问题 | 处理 |
|------|------|
| 开启跳板时 `ProxyJump` 写在文件末尾，可能挂到跳板 `Host` 而不是目标 | 在写入目标 `Host` 块时一并写上 `ProxyJump` |
| 目标仅能经跳板访问时，直连 `ssh-copy-id` 会失败 | 跳板模式下用 `-o ProxyJump=...` 拷公钥，并先处理跳板机 |
| 重复运行会重复追加同名 `Host` | 别名已存在则报错退出 |
| 无输入校验 | 别名/地址必填；端口校验 1–65535 |
| 变量名 `HOSTNAME` 易与环境变量混淆 | 改为 `TARGET_HOST` 等 |
| 缺依赖时失败不清晰 | 启动时检查 `ssh` / `ssh-keygen` / `ssh-copy-id` |
