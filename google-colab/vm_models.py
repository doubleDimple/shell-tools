"""Fixed Ollama operations for one Colab GPU. Also imported by the VPS to build its menus."""

import fcntl
import json
import os
import re
import shutil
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
    return (isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.:/-]{0,79}", value)
            and not value.startswith("colab-hermes-") and not value.endswith(("-cloud", ":cloud")))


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


def run(tag, installer):
    if tag and tag not in MODELS:
        return {"status": "invalid"}
    memory = memory_mib()
    if not tag:
        tags = installed()
        return {"status": "info", "memory": memory, "disk": shutil.disk_usage("/").free // (1024**3),
                "models": tags or [], "ollama": tags is not None}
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


def main():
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
