"""Fixed Ollama operations for one Colab GPU. Also imported by the VPS to build its menus."""

from collections import deque
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request

# Measured MiB thresholds, matching the 16/24/40/80 GB tiers in the terminal.
MODELS = {
    "qwen3.5:35b": 35000,
    "qwen3:32b": 35000,
    "gemma4:26b": 22000,
    "mistral-small3.2:24b": 22000,
    "devstral:24b": 22000,
    "llama3.1:70b": 70000,
    "qwen3.5:9b": 14000,
    "qwen3:14b": 14000,
    "qwen2.5-coder:14b": 14000,
    "llama3.1:8b": 14000,
    "gemma4:12b": 14000,
    "deepseek-r1:8b": 14000,
}
INSTALL_SECONDS = 1200
LOCK_FILE = "/tmp/colab-model-install.lock"


def choices(memory):
    return [tag for tag, minimum in MODELS.items() if memory >= minimum]


def model_name(value):
    return (isinstance(value, str) and ".." not in value
            and bool(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.:/-]{0,79}", value))
            and not value.startswith("colab-hermes-") and not value.endswith(("-cloud", ":cloud")))


PROFILE_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
ALLOWED_BUNDLE_FILES = frozenset({
    "hermes.sh",
    "hermes_colab.py",
    "hermes_drive.py",
    "telegram_roles.py",
    "menu.py",
    "remote-init.sh",
})
ALLOWED_HERMES_FLAGS = frozenset({
    "--lang",
    "--model",
    "--profile",
    "--drive",
    "--drive-backup",
    "--drive-restore",
    "--telegram",
    "--foreground",
    "--no-launch",
    "--gateway-stage",
    "--telegram-lang",
})


def redact_text(text):
    if not isinstance(text, str):
        return ""
    cleaned = "".join(ch for ch in text if ch in ("\n", "\t") or ch.isprintable())
    cleaned = re.sub(r"(?<![0-9])(?:bot)?[1-9][0-9]{0,15}:[A-Za-z0-9_-]{10,}", "[REDACTED_BOT_TOKEN]", cleaned)
    cleaned = re.sub(
        r"(?i)(colab-runtime-proxy-token|x-goog-colab-token|authorization|bearer|token|secret|password)"
        r"([=:\s]+['\"]?)[^\s&'\",]+",
        r"\1\2[REDACTED]",
        cleaned,
    )
    return cleaned


def _hermes_root():
    root = Path(os.environ.get("HERMES_HOME") or Path.home() / ".hermes").expanduser()
    return root.parent.parent if root.parent.name == "profiles" else root


def _read_env_key(path, target_key):
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            key, sep, val = line.strip().removeprefix("export ").partition("=")
            if sep and key.strip() == target_key:
                return val.strip().strip("\"'")
    except OSError:
        pass
    return ""


def extra_vm_info():
    """Collect non-sensitive GPU, Drive, Hermes and gateway metadata."""
    extra = {
        "gpu_name": "",
        "memory_used": None,
        "disk_total": shutil.disk_usage("/").total // (1024**3),
        "uptime": None,
        "drive_mounted": False,
        "drive_profiles": [],
        "drive_snapshots": 0,
        "hermes_installed": False,
        "hermes_model": "",
        "hermes_profile": "default",
        "hermes_profiles": ["default"],
        "gateway_running": False,
        "gateway_pid": 0,
        "gateway_telegram": "",
    }
    try:
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=name,memory.used", "--format=csv,noheader,nounits"],
            timeout=5, text=True, stderr=subprocess.DEVNULL,
        )
        first = out.splitlines()[0].strip() if out.strip() else ""
        if "," in first:
            gname, used = first.rsplit(",", 1)
            extra["gpu_name"] = gname.strip()[:60]
            extra["memory_used"] = int(used.strip())
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        pass

    try:
        extra["uptime"] = int(time.clock_gettime(time.CLOCK_BOOTTIME))
    except (AttributeError, OSError):
        pass

    drive_mount = Path("/content/drive")
    try:
        if drive_mount.is_mount():
            for dname in ("MyDrive", "My Drive"):
                droot = drive_mount / dname
                if droot.is_dir():
                    extra["drive_mounted"] = True
                    ch = droot / "Colab-Hermes"
                    if ch.is_dir() and not ch.is_symlink():
                        profs = []
                        for p in sorted(ch.iterdir()):
                            if PROFILE_RE.fullmatch(p.name) and p.is_dir() and not p.is_symlink():
                                zips = [z for z in p.iterdir() if z.name.startswith("hermes-") and z.name.endswith(".zip")]
                                if zips:
                                    profs.append(p.name)
                        extra["drive_profiles"] = profs
                    break
    except OSError:
        pass

    root = _hermes_root()
    extra["hermes_installed"] = bool(shutil.which("hermes")) or (Path.home() / ".local/bin/hermes").is_file()
    try:
        active = (root / "active_profile").read_text(encoding="utf-8").strip() if (root / "active_profile").is_file() else ""
        profile = active if PROFILE_RE.fullmatch(active) else "default"
        extra["hermes_profile"] = profile
        profiles = ["default"]
        pdir = root / "profiles"
        if pdir.is_dir() and not pdir.is_symlink():
            for folder in sorted(pdir.iterdir()):
                if (folder.name != "default" and PROFILE_RE.fullmatch(folder.name)
                        and folder.is_dir() and not folder.is_symlink()):
                    profiles.append(folder.name)
        extra["hermes_profiles"] = profiles
        home = root if profile == "default" else (root / "profiles" / profile)
        base_model = _read_env_key(home / ".env", "COLAB_BASE_MODEL") or _read_env_key(root / ".env", "COLAB_BASE_MODEL")
        if model_name(base_model):
            extra["hermes_model"] = base_model
        if extra["drive_mounted"]:
            for dname in ("MyDrive", "My Drive"):
                pfolder = drive_mount / dname / "Colab-Hermes" / profile
                if pfolder.is_dir():
                    extra["drive_snapshots"] = sum(
                        1 for z in pfolder.iterdir() if z.name.startswith("hermes-") and z.name.endswith(".zip")
                    )
                    break
        state_file = root / "gateway_state.json"
        if state_file.is_file():
            gstate = json.loads(state_file.read_text(encoding="utf-8") or "{}")
            pid = gstate.get("pid")
            if isinstance(pid, int) and pid > 1 and Path(f"/proc/{pid}").exists() and gstate.get("gateway_state") == "running":
                extra["gateway_running"] = True
                extra["gateway_pid"] = pid
                platforms = gstate.get("platforms") or {}
                tg_entry = platforms.get("telegram") or platforms.get(f"{profile}:telegram") or {}
                if isinstance(tg_entry, dict):
                    extra["gateway_telegram"] = str(tg_entry.get("state") or "")[:24]
    except (OSError, ValueError):
        pass
    return extra


def ollama(path, data=None, timeout=8):
    req = urllib.request.Request(
        "http://127.0.0.1:11434/api/" + path,
        data=json.dumps(data).encode() if data is not None else None,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=timeout) as response:
        result = json.load(response)
    if not isinstance(result, dict) or result.get("error"):
        raise ValueError("Unexpected Ollama response")
    return result


def installed():
    try:
        entries = ollama("tags")["models"]
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, ConnectionRefusedError):
            return None
        raise
    return [entry["name"] for entry in entries if model_name(entry.get("name")) and not entry.get("remote_model")]


def memory_mib():
    output = subprocess.check_output(
        ["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
        timeout=10, text=True, stderr=subprocess.DEVNULL,
    )
    return int(output.splitlines()[0].strip())


def _ollama_delete(tag, timeout=20):
    req = urllib.request.Request(
        "http://127.0.0.1:11434/api/delete",
        data=json.dumps({"model": tag}).encode(),
        headers={"Content-Type": "application/json"},
        method="DELETE",
    )
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=timeout):
        return True


def _validate_hermes_args(args):
    if not isinstance(args, list) or not args or len(args) > 24:
        raise ValueError("Invalid Hermes arguments")
    i = 0
    while i < len(args):
        flag = args[i]
        if not isinstance(flag, str) or flag not in ALLOWED_HERMES_FLAGS:
            raise ValueError("Unsupported Hermes flag")
        if flag in ("--lang", "--model", "--profile", "--gateway-stage", "--telegram-lang"):
            if i + 1 >= len(args) or not isinstance(args[i + 1], str):
                raise ValueError("Missing flag value")
            val = args[i + 1]
            if flag == "--lang" and val not in ("zh", "en"):
                raise ValueError("Invalid lang")
            if flag == "--telegram-lang" and val not in ("zh", "en", "both"):
                raise ValueError("Invalid telegram-lang")
            if flag == "--gateway-stage" and val not in ("prepare", "run", "background"):
                raise ValueError("Invalid gateway-stage")
            if flag == "--profile" and not PROFILE_RE.fullmatch(val):
                raise ValueError("Invalid profile")
            if flag == "--model" and not model_name(val):
                raise ValueError("Invalid model")
            i += 2
        else:
            i += 1
    return args


def _stop_running_gateway():
    root = _hermes_root()
    pids = []
    for candidate in (root / "colab-gateway.pid", Path("/var/run/hermes-gateway.pid")):
        try:
            raw = candidate.read_text(encoding="utf-8").strip()
            if raw.isdigit() and int(raw) > 1:
                pids.append(int(raw))
        except OSError:
            pass
    try:
        gstate = json.loads((root / "gateway_state.json").read_text(encoding="utf-8") or "{}")
        if isinstance(gstate.get("pid"), int) and gstate["pid"] > 1:
            pids.append(gstate["pid"])
    except (OSError, ValueError):
        pass
    alive = [pid for pid in dict.fromkeys(pids) if Path(f"/proc/{pid}").exists()]
    if not alive:
        hermes_bin = shutil.which("hermes") or str(Path.home() / ".local/bin/hermes")
        if Path(hermes_bin).is_file():
            subprocess.run([hermes_bin, "-p", "default", "gateway", "stop"],
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=20, check=False)
        return "not_running"
    for pid in alive:
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
    for _ in range(30):
        if not any(Path(f"/proc/{pid}").exists() for pid in alive):
            return "stopped"
        time.sleep(1)
    return "stopping"


def run(tag, installer):
    if tag and tag not in MODELS:
        return {"status": "invalid"}
    memory = memory_mib()
    if not tag:
        tags = installed()
        info = {"status": "info", "memory": memory, "disk": shutil.disk_usage("/").free // (1024**3),
                "models": tags or [], "ollama": tags is not None}
        info.update(extra_vm_info())
        return info
    if tag not in choices(memory):
        return {"status": "memory"}
    # Serialise installs on the VM too, across reconnects or a management bot restart.
    fd = os.open(LOCK_FILE, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return {"status": "busy"}
        tags = installed()
        if tags is None:
            subprocess.run(["bash", "-s", "--", "--ollama-only", "--lang", "en"],
                           input=installer, text=True, check=True, timeout=420, start_new_session=True,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            tags = installed()
            if tags is None:
                return {"status": "service"}
        present = tag in tags
        if not present:
            reply = ollama("pull", {"model": tag, "stream": False}, timeout=INSTALL_SECONDS)
            if reply.get("status") != "success" or tag not in (installed() or []):
                return {"status": "failed"}
        meta = ollama("show", {"model": tag})
        if meta.get("remote_model") or meta.get("remote_host"):
            return {"status": "failed"}
        return {"status": "present" if present else "installed"}


def run_action(action, payload):
    if not isinstance(payload, dict):
        return {"status": "invalid"}
    if action == "gateway_stop":
        return {"status": _stop_running_gateway()}
    if action == "logs":
        root = _hermes_root()
        source = payload.get("source", "gateway")
        targets = {
            "gateway": [root / "logs/colab-gateway.log", root / "logs/colab-kernel.log"],
            "drive": [root / "logs/colab-drive.log"],
            "ollama": [Path("/var/log/ollama.log")],
        }.get(source)
        if not targets:
            return {"status": "invalid"}
        chunks = []
        for path in targets:
            if path.is_file() and not path.is_symlink():
                with path.open(encoding="utf-8", errors="replace") as fh:
                    lines = [redact_text(line.rstrip("\r\n")) for line in deque(fh, 25)]
                if any(lines):
                    chunks.append(f"=== {path.name} ===\n" + "\n".join(lines))
        text = "\n\n".join(chunks)[-3000:] if chunks else ""
        return {"status": "logs", "lines": text}
    if action == "install_custom":
        raw_tag = payload.get("tag", "")
        if not model_name(raw_tag):
            return {"status": "invalid"}
        tag = raw_tag if ":" in raw_tag.rsplit("/", 1)[-1] else raw_tag + ":latest"
        if not model_name(tag):
            return {"status": "invalid"}
        installer = payload.get("installer", "")
        fd = os.open(LOCK_FILE, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return {"status": "busy"}
            tags = installed()
            if tags is None:
                subprocess.run(["bash", "-s", "--", "--ollama-only", "--lang", "en"],
                               input=installer, text=True, check=True, timeout=420, start_new_session=True,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                tags = installed()
                if tags is None:
                    return {"status": "service"}
            present = tag in tags
            if not present:
                reply = ollama("pull", {"model": tag, "stream": False}, timeout=INSTALL_SECONDS)
                if reply.get("status") != "success" or tag not in (installed() or []):
                    return {"status": "failed"}
            meta = ollama("show", {"model": tag})
            if meta.get("remote_model") or meta.get("remote_host"):
                return {"status": "failed"}
            return {"status": "present" if present else "installed", "tag": tag}
    if action == "delete_model":
        tag = payload.get("tag", "")
        if not model_name(tag):
            return {"status": "invalid"}
        fd = os.open(LOCK_FILE, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return {"status": "busy"}
            tags = installed()
            if tags is None or tag not in tags:
                return {"status": "missing"}
            _ollama_delete(tag)
            safe_alias = f"colab-hermes-{tag.rsplit('/', 1)[-1].replace(':', '-')}-64k:"
            try:
                for entry in ollama("tags").get("models") or []:
                    ename = entry.get("name") or ""
                    if ename.startswith(safe_alias):
                        _ollama_delete(ename)
            except Exception:  # noqa: BLE001
                pass
            return {"status": "deleted", "disk": shutil.disk_usage("/").free // (1024**3)}
    if action == "hermes_run":
        bundle = payload.get("bundle")
        args = _validate_hermes_args(payload.get("args"))
        extra_env = payload.get("env") or {}
        if not isinstance(bundle, dict) or set(bundle) != ALLOWED_BUNDLE_FILES:
            return {"status": "invalid"}
        if not isinstance(extra_env, dict):
            return {"status": "invalid"}
        if payload.get("stop_gateway_first"):
            _stop_running_gateway()
        fd = os.open(LOCK_FILE, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return {"status": "busy"}
            agent_dir = Path.home() / ".config/google-colab/agent"
            agent_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
            for fname, content in bundle.items():
                if not isinstance(content, str):
                    return {"status": "invalid"}
                dest = agent_dir / fname
                if dest.is_symlink():
                    return {"status": "failed", "detail": "symlink in agent dir"}
                dest.write_text(content, encoding="utf-8")
                dest.chmod(0o700 if fname.endswith(".sh") else 0o600)
            child_env = dict(os.environ)
            child_env["PATH"] = f"{Path.home() / '.local/bin'}:{child_env.get('PATH', '/usr/local/bin:/usr/bin:/bin')}"
            for k in ("TG_BOT_TOKEN", "TG_ADMIN_ID", "TG_USER_IDS", "TG_GROUP_IDS"):
                if k in extra_env and isinstance(extra_env[k], str):
                    child_env[k] = extra_env[k]
            proc = subprocess.run(
                ["bash", str(agent_dir / "hermes.sh"), *args],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=INSTALL_SECONDS,
                env=child_env,
                check=False,
            )
            combined = redact_text((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
            tail = "\n".join(combined.splitlines()[-6:])[:600] if combined else ""
            if proc.returncode != 0:
                return {"status": "failed", "detail": tail}
            return {"status": "ok", "detail": tail}
    return {"status": "invalid"}


def main():
    if len(sys.argv) == 4 and sys.argv[1] == "--action":
        action, expires = sys.argv[2], sys.argv[3]
        try:
            result = {"status": "expired"} if time.time() > float(expires) else run_action(action, json.loads(sys.stdin.read() or "{}"))
        except (TimeoutError, subprocess.TimeoutExpired):
            result = {"status": "timeout"}
        except (OSError, ValueError, LookupError, subprocess.SubprocessError):
            result = {"status": "failed"}
        print(json.dumps(result))
        return
    tag, expires = sys.argv[1:]
    try:
        # A queued kernel cell must never start a stale installation.
        result = {"status": "expired"} if time.time() > float(expires) else run(tag, sys.stdin.read())
    except (TimeoutError, subprocess.TimeoutExpired):
        result = {"status": "timeout"}
    except (OSError, ValueError, LookupError, subprocess.SubprocessError):
        result = {"status": "failed"}
    print(json.dumps(result))


if __name__ == "__main__":
    main()
