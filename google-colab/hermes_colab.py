"""在运行 Ollama 的 Colab 上安装、配置和启动 Hermes Agent。"""

import argparse
import getpass
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
from contextlib import contextmanager
from pathlib import Path

import hermes_drive
import telegram_roles
from menu import choose

ROOT = Path(os.environ.get("HERMES_HOME") or Path.home() / ".hermes").expanduser()
if ROOT.parent.name == "profiles":
    ROOT = ROOT.parent.parent
WORKSPACE = Path("/content")
BOT_ENV = Path.home() / "colab-bot.env"
URL = "http://127.0.0.1:11434"
CONTEXT = 64000
INSTALLER = "https://hermes-agent.nousresearch.com/install.sh"
TAG = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.:/-]*")
BACKUP_INTERVAL = 60
LANG = "zh"


class SetupError(Exception):
    pass


def tr(zh, en):
    return en if LANG == "en" else zh


def info(text):
    print(f"  → {text}", flush=True)


@contextmanager
def waiting(label, interval=5):
    """Ollama 的非流式请求没有中间结果。只计时，不重复发送请求。"""
    info(label)
    started = time.monotonic()
    done = threading.Event()

    def report():
        while not done.wait(interval):
            elapsed = int(time.monotonic() - started)
            info(tr(f"{label} · 已等待 {elapsed} 秒", f"{label} · waiting {elapsed}s"))

    worker = threading.Thread(target=report, daemon=True)
    worker.start()
    try:
        yield
    finally:
        done.set()
        worker.join()


def pick(title, detail, names):
    index = choose(title, detail, names, LANG)
    if index < 0:
        # SSH 准备阶段返回 0 会让本机继续提交内核任务。
        raise SystemExit(130)
    return index


def read_text(path):
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return ""


def write_private(path, text):
    """同目录替换，避免中断时只剩半份配置。"""
    if path.is_symlink():
        raise SetupError(tr(f"请先检查符号链接 {path}", f"Check symlink {path} first"))
    if path.exists() and read_text(path) == text:
        path.chmod(0o600)
        return
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, encoding="utf-8", delete=False) as handle:
        handle.write(text)
    try:
        os.replace(handle.name, path)
    finally:
        Path(handle.name).unlink(missing_ok=True)


def env_values(path):
    # 只读取普通 KEY=VALUE。旧版脚本用 source 会执行文件里的命令。
    values = {}
    for line in read_text(path).splitlines():
        key, sep, value = line.strip().removeprefix("export ").partition("=")
        if sep and key and not key.startswith("#"):
            values[key.strip()] = value.strip().strip("\"'")
    return values


def patch_env(path, updates):
    lines = []
    for line in read_text(path).splitlines():
        key = line.strip().removeprefix("export ").partition("=")[0].strip()
        if key not in updates:
            lines.append(line)
    lines.extend(f"{key}={value}" for key, value in updates.items())
    write_private(path, "\n".join(lines) + "\n")


def gpu_info():
    try:
        data = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=10,
        )
        name, mem = data.splitlines()[0].rsplit(",", 1)
        return name.strip(), int(mem)
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return tr("显存未知", "VRAM unknown"), 0


def recommended_model(memory_mib):
    # A100 40/80 GB、H100 和更大的卡。按实际显存分档，兼容新型号。
    return "qwen3.5:35b" if memory_mib >= 35000 else "qwen3.5:9b"


def api(path, body=None, timeout=15):
    request = urllib.request.Request(
        URL + path,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
            request, timeout=timeout
        ) as response:
            data = json.load(response)
    except urllib.error.HTTPError as exc:
        detail = exc.read(400).decode(errors="replace")
        raise SetupError(f"Ollama {path} · HTTP {exc.code} {detail}") from exc
    except (OSError, ValueError) as exc:
        if isinstance(getattr(exc, "reason", exc), TimeoutError):
            hint = tr(
                f"等待超过 {timeout} 秒，请检查 ollama ps 和 /var/log/ollama.log",
                f"Timed out after {timeout}s. Check ollama ps and /var/log/ollama.log",
            )
            raise SetupError(f"Ollama {path} · {hint}") from exc
        raise SetupError(f"Ollama {path} · {exc}") from exc
    if not isinstance(data, dict) or data.get("error"):
        raise SetupError(f"Ollama {path} · {str(data)[:300]}")
    return data


def validate_tag(tag):
    if not TAG.fullmatch(tag) or ".." in tag or tag.lower().endswith((":cloud", "-cloud")):
        raise SetupError(tr("请输入本地 Ollama 模型标签", "Expected a local Ollama model tag"))
    return tag if ":" in tag.rsplit("/", 1)[-1] else tag + ":latest"


def incompatibility(meta):
    if meta.get("remote_model") or meta.get("remote_host"):
        return tr("云端模型", "cloud model")
    if "tools" not in meta.get("capabilities", []):
        return tr("不支持工具调用", "no tool calling")
    details = meta.get("model_info", {})
    arch = details.get("general.architecture")
    limit = details.get(f"{arch}.context_length")
    if not limit:
        limit = next(
            (v for k, v in details.items() if k.endswith(".context_length") and "vision" not in k), None
        )
    if limit and int(limit) < CONTEXT:
        return tr(f"上下文只有 {limit}", f"context only {limit}")
    return ""


def installed_models():
    entries = api("/api/tags").get("models")
    if not isinstance(entries, list):
        raise SetupError(tr("Ollama 模型列表格式错误", "Invalid Ollama model list"))
    return {entry["name"]: entry["digest"] for entry in entries}


def ensure_ollama():
    try:
        return installed_models()
    except SetupError as error:
        # 只在端口未监听时启动。已有服务超时、返回异常或正在加载时不重启。
        if not isinstance(getattr(error.__cause__, "reason", None), ConnectionRefusedError):
            raise
    init = Path(__file__).with_name("remote-init.sh")
    subprocess.run(["bash", str(init), "--ollama-only", "--lang", LANG], check=True)
    return installed_models()


def model_choices(memory_mib):
    # 仅按显存筛选下载候选。已安装的模型单独检查，下载后还要实测工具和上下文。
    choices = [
        ("gemma4:26b", 22000),
        ("mistral-small3.2:24b", 22000),
        ("devstral:24b", 22000),
        ("llama3.1:70b", 70000),
        ("gemma4:12b", 0),
        ("llama3.1:8b", 0),
        ("qwen3.5:9b", 0),
    ]
    return [tag for tag, minimum in choices if memory_mib >= minimum]


def select_model(installed, preferred, recommended, interactive, gpu, memory_mib=0):
    candidates = [
        tag
        for tag in installed
        if not tag.startswith("colab-hermes-") and not tag.split(":")[0].endswith("-code")
    ]
    candidates.sort(
        key=lambda tag: (
            tag not in preferred,
            preferred.index(tag) if tag in preferred else len(preferred),
            tag != recommended,
        )
    )
    usable = []
    for tag in candidates:
        reason = incompatibility(api("/api/show", {"model": tag}))
        if reason:
            info(tr(f"跳过 {tag}（{reason}）", f"Skipping {tag} ({reason})"))
        else:
            usable.append(tag)
            if not interactive:
                return tag
    if not interactive:
        return recommended
    options = []
    for tag in usable:
        label = tr("当前模型", "current") if preferred and tag == preferred[0] else tr("已安装", "installed")
        options.append(f"{tag}   {label}")
    for tag in dict.fromkeys([recommended, *model_choices(memory_mib)]):
        if tag not in installed:
            options.append(tr(f"{tag}   下载", f"{tag}   download"))
            usable.append(tag)
    options.append(tr("输入其他 Ollama 标签", "Other Ollama tag"))
    index = pick(
        tr("选择 Hermes 模型", "Hermes model"),
        tr(
            f"{gpu} · 选择后验证工具调用和 {CONTEXT} 上下文",
            f"{gpu} · tool calling and {CONTEXT} context will be verified",
        ),
        options,
    )
    return usable[index] if index < len(usable) else input("Ollama > ").strip()


def prepare_model(tag, installed, recommended):
    tag = validate_tag(tag)
    if tag not in installed:
        info(tr(f"下载 {tag}，保留已有模型", f"Downloading {tag}, keeping existing models"))
        subprocess.run(["ollama", "pull", tag], check=True)
        info(tr(f"{tag} 下载完成，正在检查模型信息", f"Downloaded {tag}. Checking model metadata"))
        installed = installed_models()
    if tag not in installed:
        raise SetupError(tr(f"Ollama 未找到 {tag}", f"Ollama did not find {tag}"))
    meta = api("/api/show", {"model": tag})
    reason = incompatibility(meta)
    if reason:
        raise SetupError(
            tr(
                f"{tag} 无法用于 Hermes（{reason}）。请试 --model {recommended}",
                f"{tag} cannot run Hermes ({reason}). Try --model {recommended}",
            )
        )
    # FROM 复用已有权重。只给专用别名设置 num_ctx，不重启或全局修改 Ollama。
    digest = installed[tag].removeprefix("sha256:")[:12]
    alias = f"colab-hermes-{tag.rsplit('/', 1)[-1].replace(':', '-')}-64k:{digest}"
    if alias not in installed:
        with waiting(tr(f"创建 {CONTEXT} 上下文的模型别名", f"Creating model alias with {CONTEXT} context")):
            result = api(
                "/api/create",
                {"model": alias, "from": tag, "parameters": {"num_ctx": CONTEXT}, "stream": False},
                timeout=300,
            )
        if result.get("status") != "success":
            raise SetupError(tr("创建模型别名失败", "Could not create the model alias"))
    return alias


def choose_and_verify_model(args, home, legacy, gpu, memory):
    installed = ensure_ollama()
    recommended = recommended_model(memory)
    preferred = [
        env_values(home / ".env").get("COLAB_BASE_MODEL"),
        os.getenv("HERMES_MODEL"),
        legacy.get("HERMES_MODEL"),
        legacy.get("OLLAMA_MODEL"),
        env_values(Path("/tmp/google-colab-result.env")).get("BASE_MODEL"),
    ]
    interactive = args.choose_model or args.choose or (args.telegram_setup and sys.stdin.isatty())
    while True:
        tag = args.model or select_model(installed, preferred, recommended, interactive, gpu, memory)
        try:
            tag = validate_tag(tag)
            info(tr(f"[2/4] 准备并验证 {tag}", f"[2/4] Preparing and testing {tag}"))
            alias = prepare_model(tag, installed, recommended)
            started = time.monotonic()
            with waiting(tr("加载模型并测试工具调用，首次加载可能较慢", "Loading model and testing tool calls")):
                probe_model(alias)
        except (SetupError, subprocess.CalledProcessError) as error:
            if args.model or not interactive:
                raise
            info(tr(f"无法使用这个模型，请重新选择。{error}", f"Please choose another model. {error}"))
            installed = installed_models()
            continue
        elapsed = time.monotonic() - started
        info(
            tr(
                f"工具调用和 {CONTEXT} 上下文验证通过，加载和测试用时 {elapsed:.1f} 秒",
                f"Tool calls and {CONTEXT} context verified. Load and test took {elapsed:.1f}s",
            )
        )
        return tag, alias


def probe_model(alias):
    # 只检查 /v1 返回的结构，不执行模型提交的任何函数或命令。
    result = api(
        "/v1/chat/completions",
        {
            "model": alias,
            "stream": False,
            "temperature": 0,
            "max_tokens": 512,
            "reasoning_effort": "none",
            "messages": [
                {
                    "role": "user",
                    "content": "Call the colab_check tool once with value 7. Do not output text. /no_think",
                }
            ],
            "tools": [
                {
                    "type": "function",
                    "function": {
                        "name": "colab_check",
                        "description": "Test tool calling without side effects.",
                        "parameters": {
                            "type": "object",
                            "properties": {"value": {"type": "integer"}},
                            "required": ["value"],
                        },
                    },
                }
            ],
        },
        timeout=300,
    )
    choices = result.get("choices", [])
    message = choices[0].get("message", {}) if choices else {}
    calls = message.get("tool_calls") or []
    function = calls[0].get("function", {}) if calls else {}
    arguments = function.get("arguments", {})
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except ValueError:
            arguments = {}
    if function.get("name") != "colab_check" or arguments != {"value": 7}:
        raise SetupError(
            tr(
                "模型未正确返回工具调用。请重试或换一个模型。",
                "Invalid tool call. Retry or select another model.",
            )
        )
    running = next((m for m in api("/api/ps")["models"] if m["name"] == alias), {})
    context = running.get("context_length")
    if not context or int(context) < CONTEXT:
        raise SetupError(
            tr(
                f"Ollama 实际上下文为 {context or '未知'}，需要 {CONTEXT}。请检查 ollama ps。",
                f"Ollama context is {context or 'unknown'}, expected {CONTEXT}. Check ollama ps.",
            )
        )
    if running.get("size_vram", 0) < running.get("size", 0):
        info(
            tr(
                "部分权重在 CPU 上。较小的模型可能更快。",
                "Partial CPU offload. A smaller model may be faster.",
            )
        )


def install_hermes():
    if not shutil.which("hermes"):
        with tempfile.TemporaryDirectory() as tmp:
            script = os.path.join(tmp, "install.sh")
            subprocess.run(
                ["curl", "-fsSL", "--retry", "3", "--connect-timeout", "15", "-o", script, INSTALLER],
                check=True,
            )
            subprocess.run(
                ["bash", script, "--non-interactive", "--skip-browser", "--skip-computer-use"],
                check=True,
                stdin=subprocess.DEVNULL,
            )
    if not shutil.which("hermes"):
        raise SetupError(tr("找不到 hermes，请检查 ~/.local/bin", "Missing hermes. Check ~/.local/bin"))
    subprocess.run(["hermes", "--version"], check=True, timeout=60)


def select_profile(requested, interactive, archived=()):
    profiles = {"default": ROOT}
    for name in archived:
        if name != "default" and hermes_drive.PROFILE.fullmatch(name):
            profiles[name] = ROOT / "profiles" / name
    markers = ("config.yaml", ".env", "profile.yaml", "SOUL.md", "auth.json", "state.db")
    for folder in sorted((ROOT / "profiles").glob("*")):
        if (
            folder.name != "default"
            and hermes_drive.PROFILE.fullmatch(folder.name)
            and not folder.is_symlink()
            and any((folder / name).is_file() for name in markers)
        ):
            profiles[folder.name] = folder
    name = requested or read_text(ROOT / "active_profile").strip() or "default"
    if interactive and not requested and len(profiles) > 1:
        names = sorted(profiles, key=lambda item: item != name)
        index = pick(
            tr("选择智能体", "Choose an agent"),
            tr("保留所选智能体的记忆和技能", "Keep its existing memory and skills"),
            names,
        )
        name = names[index]
    if name not in profiles:
        raise SetupError(
            tr("找不到指定的智能体，请运行 hermes profile list", "Unknown agent. Run hermes profile list")
        )
    return name, profiles[name]


def telegram_settings(home, legacy, edit=False, *, prepared=False):
    saved = env_values(home / ".env")
    tty = sys.stdin.isatty()
    if edit and not tty:
        raise SetupError(tr("请在交互终端设置权限", "Use a terminal to edit permissions"))
    token = saved.get("TELEGRAM_BOT_TOKEN", "")
    if not prepared:
        token = os.getenv("TG_BOT_TOKEN") or legacy.get("TG_BOT_TOKEN") or token
    if tty and not token and not prepared:
        token = getpass.getpass("TG_BOT_TOKEN > ").strip()
    if not re.fullmatch(r"[1-9][0-9]{0,15}:[A-Za-z0-9_-]+", token):
        raise SetupError(tr("请在 GPU 上设置有效的 TG_BOT_TOKEN", "Set a valid TG_BOT_TOKEN on the VM"))

    path = telegram_roles.policy_file(ROOT, token)
    profile = "default" if home == ROOT else home.name
    if path.exists():
        current = json.loads(read_text(path))
        if not isinstance(current, dict) or current.get("profile") != profile:
            raise SetupError(tr("此机器人已绑定其他智能体或配置损坏", "Bot already bound or invalid policy"))
        admin, users, groups = (current.get(k, "") for k in ("admin", "users", "groups"))
    elif prepared:
        raise SetupError(
            tr("请先用 --telegram-setup 设置权限", "Configure access with --telegram-setup first")
        )
    else:
        # 旧名单没有角色信息。多个 ID 时必须由操作者指定唯一管理员，不能按顺序提权。
        old = (
            os.getenv("TG_ALLOWED_IDS")
            or legacy.get("TG_ALLOWED_IDS")
            or saved.get("TELEGRAM_ALLOWED_USERS", "")
        )
        admin = os.getenv("TG_ADMIN_ID") or legacy.get("TG_ADMIN_ID") or (old if "," not in old else "")
        users = os.getenv("TG_USER_IDS") or legacy.get("TG_USER_IDS", "")
        groups = os.getenv("TG_GROUP_IDS") or legacy.get("TG_GROUP_IDS", "")
        if not admin and "," in old:
            info(
                tr(
                    "旧名单有多人，请明确指定管理员，其他人需重新加入问答名单。",
                    "Multiple old IDs. Choose one admin and add chat-only users explicitly.",
                )
            )

    if edit or (tty and not admin):
        info(
            tr(
                "管理员私聊或在已开放群 @ 机器人可用 Hermes 工具，群内结果公开。群 ID 可稍后用 /id@机器人用户名 设置。",
                "The admin can use tools in DMs and by @mention in enabled groups. Group results are visible to members. Use /id@botname to add groups later.",
            )
        )
        info(
            tr(
                "回车保留，多个 ID 用英文逗号分隔，输入 - 清空可选项。",
                "Enter keeps a value. Use commas for lists and - to clear optional lists.",
            )
        )

        def prompt(label, value):
            entered = input(f"  {label} [{value or '—'}] > ").strip()
            return "" if entered == "-" else entered or value

        admin = prompt(tr("管理员个人 ID（仅一人）", "Admin user ID (one)"), admin)
        users = prompt(tr("只问答的私聊用户 ID（可空）", "DM chat-only IDs (optional)"), users)
        groups = prompt(
            tr(
                "开放问答和管理员任务的群 ID（负数，可空）",
                "Group IDs for Q&A and admin tasks (negative, optional)",
            ),
            groups,
        )

    try:
        roles = telegram_roles.validate(admin, users, groups)
    except (TypeError, ValueError) as error:
        raise SetupError(
            tr(
                "请填写唯一管理员的数字 ID。普通用户填其他正整数，群 ID 填负整数。",
                "Set one numeric admin ID. Use other positive user IDs and negative group IDs.",
            )
        ) from error

    # 原生授权还会合并全局名单和历史配对。不要让它们在插件未加载时扩大授权。
    for source in (os.environ, saved, env_values(ROOT / ".env")):
        ids = source.get("GATEWAY_ALLOWED_USERS", "").split(",")
        if any(uid.strip() and uid.strip() != roles["admin"] for uid in ids):
            raise SetupError(
                tr(
                    "GATEWAY_ALLOWED_USERS 中有其他用户，请检查后再启动。",
                    "Remove extra GATEWAY_ALLOWED_USERS before starting.",
                )
            )
    for folder in (home / "pairing", home / "platforms" / "pairing"):
        approved = json.loads(read_text(folder / "telegram-approved.json") or "{}")
        if not isinstance(approved, dict) or set(approved) - {roles["admin"]}:
            raise SetupError(
                tr("请先检查并撤销其他 Telegram 配对", "Review and revoke other Telegram pairings")
                + f"  hermes -p {profile} pairing list"
            )
    old_pid = read_text(Path("/var/run/colab-bot.pid")).strip()
    if old_pid.isdigit() and Path(f"/proc/{old_pid}").exists() and legacy.get("TG_BOT_TOKEN") == token:
        raise SetupError(
            tr(
                "请先停止使用同一个 token 的普通聊天机器人。",
                "Stop the chat bot using this Telegram token first.",
            )
        )
    return {"token": token, "profile": profile, **roles}


def telegram_env(settings):
    # 群任务由插件校验发送者和群后单独提交。原生入口不向整群授权，插件未加载也不能放行群消息。
    return {
        "TELEGRAM_BOT_TOKEN": settings["token"],
        "TELEGRAM_ALLOWED_USERS": settings["admin"],
        "TELEGRAM_GROUP_ALLOWED_USERS": "",
        "TELEGRAM_GROUP_ALLOWED_CHATS": "",
        "TELEGRAM_ALLOWED_CHATS": settings["admin"],
        "TELEGRAM_REQUIRE_MENTION": "true",
        "TELEGRAM_GUEST_MODE": "false",
        "TELEGRAM_OBSERVE_UNMENTIONED_GROUP_MESSAGES": "false",
        "TELEGRAM_ALLOW_BOTS": "none",
    }


def enable_roles(home, config):
    if config.get("plugins") is None:
        config["plugins"] = {}
    plugins = config["plugins"]
    name = telegram_roles.NAME
    if (
        not isinstance(plugins, dict)
        or not isinstance(plugins.get("enabled", []), list)
        or not isinstance(plugins.get("disabled", []), list)
        or name in plugins.get("disabled", [])
        or plugins.get("isolation", "in_process") != "in_process"
    ):
        raise SetupError(
            tr("请检查 Hermes 插件设置", "Check Hermes plugin settings") + f"  {home}/config.yaml"
        )
    enabled = plugins.setdefault("enabled", [])
    if name not in enabled:
        enabled.append(name)
    folder = home / "plugins" / name
    if folder.is_symlink() or folder.parent.is_symlink():
        raise SetupError(f"Check symlink {folder}")
    folder.mkdir(parents=True, mode=0o700, exist_ok=True)
    write_private(folder / "__init__.py", Path(telegram_roles.__file__).read_text(encoding="utf-8"))
    write_private(folder / "plugin.yaml", f"name: {name}\nversion: '1.0.0'\nkind: standalone\n")


def save_roles(home, config, settings, alias, yaml):
    # 多智能体网关从 default 启动，同时支持 Hermes 的单独 profile 插件目录。
    enable_roles(home, config)
    if home != ROOT:
        default_path = ROOT / "config.yaml"
        raw, base = read_config(default_path, yaml)
        enable_roles(ROOT, base)
        if raw and not (ROOT / "config.yaml.pre-colab").exists():
            write_private(ROOT / "config.yaml.pre-colab", raw)
        write_private(default_path, yaml.safe_dump(base, allow_unicode=True, sort_keys=False))
    path = telegram_roles.policy_file(ROOT, settings["token"])
    if path.parent.is_symlink():
        raise SetupError(f"Check symlink {path.parent}")
    path.parent.mkdir(exist_ok=True, mode=0o700)
    policy = {key: settings[key] for key in ("admin", "users", "groups", "profile")}
    # 仅沿用同一机器人、智能体和管理员的设置。保留 /idle off 写入的 0。
    previous = json.loads(read_text(path) or "{}")
    if not (
        isinstance(previous, dict)
        and previous.get("admin") == policy["admin"]
        and previous.get("profile") == policy["profile"]
    ):
        previous = {}
    minutes = policy["idle_minutes"] = telegram_roles.idle_minutes(previous)
    if previous.get("hourly") is False:
        policy["hourly"] = False
    # 普通重启和换模型保留管理员在私聊中的选择。旧版配置没有 lang，沿用界面语言。
    language = settings.get("lang", previous.get("lang", LANG))
    policy["lang"] = language if language in telegram_roles.LANGUAGES else LANG
    write_private(path, json.dumps({**policy, "model": alias}) + "\n")
    info(tr(
        f"Telegram 系统消息语言为 {policy['lang']}，管理员可私聊 /lang 切换。",
        f"Telegram system language · {policy['lang']}. As admin, DM /lang to change it.",
    ))
    info(
        tr(
            f"空闲提醒已设置为每 {minutes} 分钟静默私聊管理员，收到有效聊天后重新计时。",
            f"Idle notices are set to DM the admin silently every {minutes} minutes without active chats.",
        )
        if minutes
        else tr("空闲提醒已关闭。", "Idle notices are off.")
    )


def load_yaml():
    try:
        import yaml
    except ImportError:
        # Colab 通常自带 PyYAML。精简镜像中单独安装，不动用户的 Python 环境。
        target = Path.home() / ".cache" / "colab-agent" / "python"
        if not (target / "yaml" / "__init__.py").is_file():
            subprocess.run(
                [sys.executable, "-m", "pip", "install", "-q", "--target", str(target), "PyYAML>=6,<7"],
                check=True,
            )
        sys.path.insert(0, str(target))
        import yaml
    return yaml


def read_config(path, yaml):
    raw = read_text(path)
    try:
        config = yaml.safe_load(raw) if raw.strip() else {}
    except yaml.YAMLError as exc:
        raise SetupError(
            tr(f"无法解析 {path}，已保留原文件", f"Invalid YAML in {path}, file preserved")
        ) from exc
    if config is None:
        config = {}
    if not isinstance(config, dict):
        raise SetupError(tr(f"请检查配置格式 {path}", f"Check the format of {path}"))
    return raw, config


def remove_telegram_grants(parent):
    # 各版本 Hermes 支持顶层 telegram 和 platforms.telegram.extra 两种写法。
    platforms = parent.get("platforms") or {}
    if not isinstance(platforms, dict):
        raise SetupError("Invalid Hermes platforms configuration")
    for section in (parent.get("telegram"), platforms.get("telegram")):
        if not isinstance(section, dict):
            continue
        for block in (section, section.get("extra")):
            if not isinstance(block, dict):
                continue
            for key in (
                "allow_from",
                "group_allow_from",
                "group_allowed_chats",
                "allowed_chats",
                "guest_mode",
                "allow_all_users",
                "allow_bots",
                "observe_unmentioned_group_messages",
            ):
                block.pop(key, None)


def configure(home, alias, telegram, base=None):
    yaml = load_yaml()
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = home / "config.yaml"
    raw, config = read_config(path, yaml)
    for key in ("terminal", "gateway"):
        # 官方模板的 gateway 下只有注释，YAML 解析后是 null。
        if config.get(key) is None:
            config[key] = {}
        elif not isinstance(config[key], dict):
            raise SetupError(tr(f"请检查 {path} 的 {key} 格式", f"Check {key} in {path}"))
    model = config.get("model")
    if not isinstance(model, dict):
        model = config["model"] = {}
    model.update(
        default=alias,
        provider="custom",
        base_url=URL + "/v1",
        api_key="ollama",
        api_mode="chat_completions",
        context_length=CONTEXT,
        ollama_num_ctx=CONTEXT,
    )
    terminal = config["terminal"]
    if terminal.setdefault("backend", "local") == "local":
        terminal["cwd"] = str(WORKSPACE)
    config["gateway"]["allow_all_users"] = False
    if telegram:
        config["gateway"]["unauthorized_dm_behavior"] = "ignore"
        # 旧配置中，群 ID 能直接放行全群。仅接管 Telegram 授权字段，保留其他平台的配置。
        remove_telegram_grants(config)
        remove_telegram_grants(config["gateway"])
        save_roles(home, config, telegram, alias, yaml)
    # 只备份首次接管前的配置，重复安装不覆盖原始副本。
    backup = home / "config.yaml.pre-colab"
    if raw and not backup.exists():
        write_private(backup, raw)
    env = {"TELEGRAM_ALLOW_ALL_USERS": "false", "GATEWAY_ALLOW_ALL_USERS": "false"}
    if base:
        env["COLAB_BASE_MODEL"] = validate_tag(base)
    if telegram:
        env.update(telegram_env(telegram))
    patch_env(home / ".env", env)
    write_private(path, yaml.safe_dump(config, allow_unicode=True, sort_keys=False))


def switch_target(kernel_id, telegram, drive):
    """只允许在已指定的内核上切换本脚本启动的同一个机器人。"""
    def parent(proc):
        return Path("/proc") / (proc / "stat").read_text().rsplit(") ", 1)[1].split()[1]

    def command(proc):
        return (proc / "cmdline").read_bytes().decode().split("\0")

    try:
        state = json.loads(read_text(ROOT / "gateway_state.json") or "{}")
        pid = int(read_text(ROOT / "colab-gateway.pid"))
        ready = telegram_roles.policy_file(ROOT, telegram["token"]).with_suffix(".ready")
        if pid <= 1 or state.get("pid") != pid or read_text(ready).strip() != str(pid):
            raise ValueError
        supervisor = parent(Path("/proc") / str(pid))
        argv = command(supervisor)
        kernel = command(parent(supervisor))
        if (
            not any(arg.endswith("/hermes_colab.py") for arg in argv)
            or argv[argv.index("--gateway-stage") + 1] != "background"
            or not any(Path(arg).name == f"kernel-{kernel_id}.json" for arg in kernel)
            or state.get("gateway_state") != "running"
        ):
            raise ValueError
    except (OSError, ValueError, IndexError, AttributeError) as exc:
        raise SetupError(tr(
            "无法确认忙碌的内核属于这个机器人，已保留原任务。",
            "Cannot identify the running kernel as this bot. The current job was left running.",
        )) from exc
    if "--drive" in argv and not drive:
        raise SetupError(tr("当前网关正在备份，请加 --drive。", "Use --drive to retain the current backup."))
    if state.get("active_agents") != 0:
        raise SetupError(tr("机器人正在执行任务，请完成后再换模型。", "Wait for active bot tasks to finish."))
    return pid, supervisor


def stop_for_model_switch(target, kernel_id, telegram, drive):
    if switch_target(kernel_id, telegram, drive) != target:
        raise SetupError(tr("网关已变化，已取消切换。", "Gateway changed. Switch cancelled."))
    pid, supervisor = target
    info(tr("新模型已验证，正在重启 Telegram 网关。", "Model verified. Restarting the Telegram gateway."))
    os.kill(pid, signal.SIGTERM)
    # 原内核还需要完成最后一次 Drive 备份并释放锁。
    for _ in range(60):
        if not supervisor.exists():
            return
        time.sleep(1)
    raise SetupError(tr("旧网关尚未退出，未重复启动。", "Previous gateway is still stopping. No new job submitted."))


def start_gateway(profile, telegram, *, foreground=False):
    log = ROOT / "logs" / "colab-gateway.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    state_path = ROOT / "gateway_state.json"
    ready = telegram_roles.policy_file(ROOT, telegram["token"]).with_suffix(".ready")
    ready.unlink(missing_ok=True)
    key = "telegram" if profile == "default" else f"{profile}:telegram"
    command = ["hermes", "-p", "default", "gateway", "run"]
    # 仅替换本脚本上次启动的网关。其他网关交给 Hermes 自己判断冲突。
    pid_path = ROOT / "colab-gateway.pid"
    previous = read_text(pid_path).strip() or read_text(Path("/var/run/hermes-gateway.pid")).strip()
    if previous.isdigit() and Path(f"/proc/{previous}").exists():
        state = json.loads(read_text(state_path) or "{}")
        if state.get("pid") == int(previous):
            command.append("--replace")
    with log.open("ab") as handle:
        log.chmod(0o600)
        process = subprocess.Popen(
            command,
            cwd=WORKSPACE,
            stdin=subprocess.DEVNULL,
            stdout=handle,
            stderr=subprocess.STDOUT,
            start_new_session=not foreground,
        )
    try:
        for _ in range(90):
            if process.poll() is not None:
                break
            try:
                state = json.loads(read_text(state_path) or "{}")
            except json.JSONDecodeError:
                state = {}
            if state.get("pid") == process.pid:
                platforms = state.get("platforms", {})
                entry = platforms.get(key) or platforms.get(f"{profile}:telegram", {})
                if state.get("gateway_state") == "running" and entry.get("state") == "connected":
                    if read_text(ready).strip() != str(process.pid):
                        raise SetupError(
                            tr(
                                "Telegram 权限插件没有加载，已停止新网关。请检查 Hermes 版本与日志。",
                                "Telegram access plugin did not load. New gateway stopped. Check Hermes and logs.",
                            )
                            + f"  {log}"
                        )
                    write_private(pid_path, f"{process.pid}\n")
                    info(tr(f"Telegram 已连接，日志 {log}", f"Telegram connected, log {log}"))
                    count = len(telegram["groups"].split(",")) if telegram.get("groups") else 0
                    info(
                        tr(
                            f"已开放 {count} 个群。仅管理员可以私聊或在这些群里 @ 机器人使用工具，群内结果公开。",
                            f"Enabled groups: {count}. Only the admin can use tools via DM or @mention in these groups. Group results are visible to members.",
                        )
                    )
                    info(
                        tr(
                            "管理员先私聊 /start，再在群里发 /id@机器人用户名，私聊确认后用 /ask@机器人用户名 你好 测试。",
                            "DM /start as the admin, send /id@botname in the group, confirm in DM, then try /ask@botname hi.",
                        )
                    )
                    info(
                        tr(
                            "管理员私聊 /uptime 查看开机时长和每小时提醒，/uptime off 关闭提醒。",
                            "DM /uptime for VM uptime and hourly reminders, /uptime off to disable them.",
                        )
                    )
                    return process
                if state.get("gateway_state") == "startup_failed":
                    break
            time.sleep(1)
        raise SetupError(
            tr(
                f"未确认 Telegram 已连接。请检查 token 和日志 {log}",
                f"Telegram connection not confirmed. Check the token and {log}",
            )
        )
    except BaseException:
        if process.poll() is None:
            process.terminate()
        raise


def save_drive(backup):
    previous = backup.previous
    with waiting(tr("检查 Google Drive 备份", "Checking Google Drive backup")):
        path = backup.save()
    if previous == path:
        info(tr("内容无变化，沿用已有备份", "No changes. Reusing the existing backup"))
    else:
        info(tr(f"已保存到 {path.parent}", f"Saved to {path.parent}"))


def periodic_backup(backup):
    try:
        backup.save()
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        # 网盘短暂断开时保留当前终端，下一个周期重试。
        print(tr("自动备份失败", "Auto-save failed"), exc, file=sys.stderr, flush=True)


def run_cli_with_drive(command, backup):
    wait_in_foreground(subprocess.Popen(command, cwd=WORKSPACE), backup)


def wait_in_foreground(child, backup, *, gateway=False):
    while True:
        try:
            status = child.wait(timeout=BACKUP_INTERVAL if backup else None)
            break
        except subprocess.TimeoutExpired:
            periodic_backup(backup)
        except KeyboardInterrupt:
            if not gateway:
                # CLI 和父进程共用前台终端，让 Hermes 自己处理 Ctrl+C。
                continue
            child.terminate()
            try:
                child.wait(timeout=15)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
            status = 130
            break
    if backup:
        save_drive(backup)
    if status:
        raise SystemExit(status if status > 0 else 128 - status)


def watch_gateway(backup, pid):
    # 只在 Linux VM 上执行。SSH 退出后继续跟随这个网关，启动脚本的临时目录会被删除。
    log = ROOT / "logs" / "colab-drive.log"
    info(tr(f"网关自动备份日志 · {log}", f"Gateway backup log · {log}"))
    with open(os.devnull, "rb") as null, log.open("ab") as output:
        log.chmod(0o600)
        if os.fork():
            return
        try:
            os.setsid()
            os.dup2(null.fileno(), 0)
            os.dup2(output.fileno(), 1)
            os.dup2(output.fileno(), 2)
            while Path(f"/proc/{pid}").is_dir():
                time.sleep(BACKUP_INTERVAL)
                periodic_backup(backup)
        finally:
            os._exit(0)


def run_gateway(profile, telegram, backup, foreground, *, background_execution=False):
    # 让每个 profile 只读取自己的凭据，避免把命名智能体的 token 传给默认智能体。
    os.environ.update(TELEGRAM_ALLOW_ALL_USERS="false", GATEWAY_ALLOW_ALL_USERS="false")
    for key in telegram_env(telegram):
        os.environ.pop(key, None)
    for key in (
        "TG_BOT_TOKEN",
        "TG_ADMIN_ID",
        "TG_ALLOWED_IDS",
        "TG_USER_IDS",
        "TG_GROUP_IDS",
        "TG_CHAT_GROUP_IDS",
    ):
        os.environ.pop(key, None)
    gateway = start_gateway(profile, telegram, foreground=foreground)
    if foreground:
        if background_execution:
            # start_gateway 已核对本次启动的 PID、Telegram 连接及权限插件。
            print("COLAB_GATEWAY_READY", flush=True)
        else:
            info(
                tr(
                    "正在前台运行网关。Colab 仍有时长和额度限制。可另开 SSH 运行 hermes -p default gateway stop。",
                    "Gateway running in foreground. Runtime limits still apply. Use hermes -p default gateway stop over SSH.",
                )
            )
        wait_in_foreground(gateway, backup, gateway=True)
    elif backup:
        watch_gateway(backup, gateway.pid)
    if not foreground:
        info(
            tr(
                "网关已在虚拟机后台运行，可以关闭 Mac。管理员可私聊 /idle 查看空闲提醒。Colab 仍可能回收机器。",
                "The gateway runs on the VM independently of your Mac. DM /idle to check idle notices. Colab limits still apply.",
            )
        )


def main():
    global LANG
    parser = argparse.ArgumentParser(prog="bash hermes.sh", description="Colab · Hermes Agent + Ollama")
    parser.add_argument("--lang", choices=["zh", "en"], default="zh")
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--model", help="Ollama 模型标签 / model tag")
    selection.add_argument("--choose-model", action="store_true", help="手动选择模型 / choose a model")
    parser.add_argument("--profile", help="已有的 Hermes 智能体 / existing agent")
    parser.add_argument("--choose", action="store_true", help="交互选择 / use menus")
    drive = parser.add_mutually_exclusive_group()
    drive.add_argument(
        "--drive",
        action="store_const",
        dest="drive",
        const="auto",
        help="恢复并自动备份 / Google Drive auto-save",
    )
    drive.add_argument(
        "--drive-backup", action="store_const", dest="drive", const="backup", help="立即备份 / Back up now"
    )
    drive.add_argument(
        "--drive-restore",
        action="store_const",
        dest="drive",
        const="restore",
        help="恢复缺少的文件 / Restore missing files",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--telegram", "--daemon", action="store_true", help="启动 Telegram / start gateway")
    mode.add_argument("--telegram-setup", action="store_true", help="编辑权限并启动 / edit roles and start")
    mode.add_argument("--no-launch", action="store_true", help="配置后退出 / configure only")
    parser.add_argument(
        "--foreground", action="store_true", help="前台运行 Telegram / run Telegram in foreground"
    )
    parser.add_argument("--gateway-stage", choices=("prepare", "run", "background"), help=argparse.SUPPRESS)
    parser.add_argument("--telegram-lang", choices=telegram_roles.LANGUAGES, help="Telegram 系统消息 / system messages")
    parser.add_argument("--switch-kernel", help=argparse.SUPPRESS)
    args = parser.parse_args()
    args.telegram = args.telegram or args.telegram_setup
    LANG = args.lang
    if args.telegram_lang and not args.telegram:
        parser.error("use --telegram-lang with --telegram or --telegram-setup")
    if args.foreground and not args.telegram:
        parser.error("use --foreground with --telegram or --telegram-setup")
    if args.gateway_stage and not args.foreground:
        parser.error("--gateway-stage requires --foreground")
    if args.switch_kernel and (
        args.gateway_stage != "prepare" or args.telegram_setup or not (args.choose_model or args.model)
    ):
        parser.error("A kernel switch requires a saved Telegram profile and an explicit model selection")
    if not WORKSPACE.is_dir() or sys.platform != "linux":
        raise SetupError(
            tr(
                "请在 Colab 上运行，外部电脑使用 setup.sh --hermes",
                "Run on Colab, or use setup.sh --hermes on your computer",
            )
        )
    if args.model:
        validate_tag(args.model)
    if (args.choose or args.choose_model) and not sys.stdin.isatty():
        parser.error("--choose and --choose-model require a terminal")

    if args.drive in ("backup", "restore") and (args.model or args.choose_model or args.telegram or args.no_launch):
        parser.error("use --drive-backup or --drive-restore with --profile only")

    mount = WORKSPACE / "drive"
    archived = hermes_drive.profiles(mount) if args.drive in ("auto", "restore") else ()
    profile, home = select_profile(args.profile, args.choose, archived)
    backup = None
    if args.drive:
        info(tr(f"Google Drive · 智能体 {profile}", f"Google Drive · profile {profile}"))
        backup = hermes_drive.DriveBackup(mount, profile, home, load_yaml())
    if args.gateway_stage in ("run", "background"):
        # SSH 阶段已恢复和验证模型。内核没有交互终端，只使用该智能体已保存的权限。
        telegram = telegram_settings(home, env_values(BOT_ENV), prepared=True)
        if args.gateway_stage == "background":
            import fcntl

            # 同一台 VM 可能有多个内核。并发提交时只允许一个后台任务接管网关。
            with (ROOT / "colab-kernel.lock").open("a") as lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    raise SetupError(tr("已有内核正在运行网关。", "Another kernel is running the gateway."))
                return run_gateway(profile, telegram, backup, True, background_execution=True)
        return run_gateway(profile, telegram, backup, True)
    if backup:
        if args.drive == "backup":
            save_drive(backup)
            return
        with waiting(tr("检查可恢复的文件", "Checking for files to restore")):
            restored = backup.restore(explicit=args.drive == "restore")
        info(
            tr(
                f"已恢复 {restored} 个文件，保留本机已有文件",
                f"Restored {restored} files. Existing files kept",
            )
        )
        if args.drive == "restore":
            return

    legacy = env_values(BOT_ENV)
    telegram = {}
    if args.telegram:
        telegram = telegram_settings(home, legacy, args.telegram_setup, prepared=bool(args.switch_kernel))
    target = None
    if args.switch_kernel:
        target = switch_target(args.switch_kernel, telegram, args.drive)
        info(tr(
            "切换模型会短暂重启网关。选好前可按 q 退出，保留当前网关。",
            "A switch briefly restarts the gateway. Press q in the menu to keep the current gateway.",
        ))
    name, memory = gpu_info()
    gpu = f"{name} · {memory} MiB" if memory else name
    print(f"\nHermes Agent  /  {profile}  /  {gpu}")
    info(tr("[1/4] 检查 Ollama 和模型", "[1/4] Checking Ollama and models"))
    tag, alias = choose_and_verify_model(args, home, legacy, gpu, memory)
    info(tr("[3/4] 安装或复用 Hermes Agent", "[3/4] Installing or reusing Hermes Agent"))
    install_hermes()
    if target:
        stop_for_model_switch(target, args.switch_kernel, telegram, args.drive)
        # 下载和验证期间管理员可能在 Telegram 中调整了群权限。
        telegram = telegram_settings(home, {}, prepared=True)
    info(tr("[4/4] 配置本机模型和工作目录", "[4/4] Configuring the local model and workspace"))
    if telegram and args.telegram_lang:
        telegram["lang"] = args.telegram_lang
    configure(home, alias, telegram, tag)
    if backup:
        save_drive(backup)
    command = ["hermes", "-p", profile, "--cli"]
    print(f"\n  ✓ {profile}  ·  {tag}  ·  {CONTEXT}  ·  {WORKSPACE}")
    if backup:
        info(
            tr("再次启动并自动备份，请保留参数", "To keep auto-save, launch with")
            + f"   --drive --profile {profile}"
        )
    else:
        info(tr("在 GPU 上再次进入", "Reopen on the GPU") + "   " + " ".join(command))
    if args.telegram:
        if args.gateway_stage != "prepare":
            run_gateway(profile, telegram, backup, args.foreground)
        return
    os.environ.update(TELEGRAM_ALLOW_ALL_USERS="false", GATEWAY_ALLOW_ALL_USERS="false")
    if not args.no_launch and sys.stdin.isatty() and sys.stdout.isatty():
        if backup:
            info(tr("每 60 秒检查变更，正常退出时再备份一次", "Auto-save every 60s and on normal exit"))
            return run_cli_with_drive(command, backup)
        os.chdir(WORKSPACE)
        os.execvp("hermes", command)


if __name__ == "__main__":
    try:
        main()
    except (SetupError, OSError, subprocess.SubprocessError, ValueError, zipfile.BadZipFile) as error:
        sys.exit(f"  ✗ {error}")
    except (KeyboardInterrupt, EOFError):
        sys.exit(130)
