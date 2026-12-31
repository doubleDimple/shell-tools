"""Hermes 单个智能体的 Google Drive 快照。运行目录和 SQLite 始终留在本机。"""

import hashlib
import io
import os
import re
import stat
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path

PROFILE = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
SNAPSHOT = re.compile(r"hermes-\d{8}T\d{12}Z-([0-9a-f]{64})\.zip")
KEEP = 5
MAX_BYTES = 64 * 1024 * 1024
MAX_FILES = 4096
IDENTITY = ("SOUL.md", "memories/MEMORY.md", "memories/USER.md", "config.yaml")
# 在备份和恢复两个方向都只允许明确列出的偏好。模型、凭据、授权和命令由本机决定。
PREFERENCES = {
    "memory": "enabled memory_enabled user_profile_enabled memory_char_limit user_char_limit nudge_interval write_approval",
    "display": "compact cleanup_progress bell_on_complete skin streaming show_reasoning busy_input_mode",
    "agent": "max_turns reasoning_effort",
    "compression": "enabled threshold target_ratio protect_last_n",
    "skills": "creation_nudge_interval",
    "terminal": "timeout",
}
PRIVATE = re.compile(
    r"(^|[._-])(auth|credentials?|secrets?|tokens?|passwords?|api[_-]?key|private[_-]?key|"
    r"env|cookies?|id_rsa|id_ed25519|keyring|apikeys?)([._-]|$)",
    re.IGNORECASE,
)
SKIP_SUFFIXES = {
    ".key",
    ".pem",
    ".p12",
    ".pfx",
    ".crt",
    ".der",
    ".gpg",
    ".db",
    ".sqlite",
    ".sqlite3",
    ".pyc",
    ".log",
    ".zip",
    ".bak",
    ".tmp",
}


def drive_root(mount):
    # Colab 两种目录名称都支持。绝不能在未挂载的 /content 下创建假网盘。
    if mount.is_mount():
        for name in ("MyDrive", "My Drive"):
            root = mount / name
            if root.is_dir() and root.resolve().is_relative_to(mount.resolve()):
                folder = root / "Colab-Hermes"
                if folder.is_symlink():
                    raise ValueError(f"Google Drive · symlink: {folder}")
                return folder
    raise ValueError(
        "未挂载 Google Drive / Drive not mounted. "
        "在电脑终端运行 colab drivemount -s 会话名，或在同一台机器的 Colab 笔记本单元运行\n"
        "from google.colab import drive\ndrive.mount('/content/drive')"
    )


def snapshots(folder):
    if folder.is_symlink():
        raise ValueError(f"Google Drive · symlink: {folder}")
    if not folder.exists():
        return []
    return sorted(
        path
        for path in folder.iterdir()
        if SNAPSHOT.fullmatch(path.name) and not path.is_symlink() and path.is_file()
    )


def profiles(mount):
    root = drive_root(mount)
    if not root.exists():
        return []
    return sorted(
        p.name
        for p in root.iterdir()
        if PROFILE.fullmatch(p.name) and p.is_dir() and not p.is_symlink() and snapshots(p)
    )


def eligible(name):
    if name in IDENTITY:
        return True
    parts = name.split("/")
    return (
        len(parts) >= 3
        and parts[0] == "skills"
        and "\\" not in name
        and all(
            part
            and not part.startswith(".")
            and part not in ("__pycache__", "node_modules", "venv")
            and not PRIVATE.search(part)
            for part in parts
        )
        and Path(name).suffix.lower() not in SKIP_SUFFIXES
    )


def preferences(raw, yaml):
    try:
        data = yaml.safe_load(raw)
        if data is None:
            data = {}
        if not isinstance(data, dict):
            raise yaml.YAMLError("Hermes · invalid config.yaml")
    except yaml.YAMLError as exc:
        raise ValueError("Hermes · 无法备份或恢复配置 / Invalid config.yaml") from exc
    result = {}
    for section, keys in PREFERENCES.items():
        source = data.get(section)
        if isinstance(source, dict):
            values = {k: source[k] for k in keys.split() if isinstance(source.get(k), (str, int, float))}
            if values:
                result[section] = values
    return yaml.safe_dump(result, allow_unicode=True).encode()


def _raise(error):
    raise error


def local_files(home):
    for name in IDENTITY:
        path = home / name
        if not path.parent.is_symlink() and not path.is_symlink() and path.is_file():
            yield path
    skills = home / "skills"
    if not skills.is_dir() or skills.is_symlink():
        return
    for base, dirs, files in os.walk(skills, onerror=_raise):
        dirs[:] = sorted(
            d
            for d in dirs
            if not (Path(base) / d).is_symlink()
            and eligible((Path(base) / d / "SKILL.md").relative_to(home).as_posix())
        )
        for name in sorted(files):
            path = Path(base) / name
            if eligible(path.relative_to(home).as_posix()) and not path.is_symlink() and path.is_file():
                yield path


def pack(home, yaml):
    # 固定 ZIP 时间戳。只有文件内容或执行权限改变才会写入 Drive。
    buffer = io.BytesIO()
    total = 0
    with zipfile.ZipFile(buffer, "w") as archive:
        for path in local_files(home):
            metadata = path.stat()
            total += metadata.st_size
            if total > MAX_BYTES or len(archive.filelist) >= MAX_FILES:
                raise ValueError("Hermes · 备份过大 / Backup exceeds 64 MiB or 4096 files")
            name = path.relative_to(home).as_posix()
            data = path.read_bytes()
            if name == "config.yaml":
                data = preferences(data, yaml)
            entry = zipfile.ZipInfo(name)
            entry.external_attr = (0o700 if metadata.st_mode & 0o111 else 0o600) << 16
            archive.writestr(entry, data, compress_type=zipfile.ZIP_DEFLATED)
        if not archive.filelist:
            raise ValueError("Hermes · 没有可备份的文件 / Nothing to back up")
    return buffer.getvalue()


def read_snapshot(path, yaml):
    match = SNAPSHOT.fullmatch(path.name)
    if not match or path.stat().st_size > MAX_BYTES + 2**20:
        raise ValueError("Hermes · invalid snapshot")
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != match[1]:
        raise ValueError(f"备份校验失败 / Corrupt snapshot: {path.name}")
    files = {}
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        entries = archive.infolist()
        if not entries or len(entries) > MAX_FILES or sum(e.file_size for e in entries) > MAX_BYTES:
            raise ValueError("Hermes · invalid snapshot size")
        for entry in entries:
            name = entry.filename
            mode = entry.external_attr >> 16
            if (
                not eligible(name)
                or name in files
                or stat.S_IFMT(mode) not in (0, stat.S_IFREG)
                or entry.flag_bits & 1
                or entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
            ):
                raise ValueError("备份含有不允许的文件 / Unexpected file in snapshot")
            data = archive.read(entry)
            if name == "config.yaml":
                data = preferences(data, yaml)
            files[name] = (data, 0o700 if mode & 0o111 else 0o600)
    return files


class DriveBackup:
    def __init__(self, mount, profile, home, yaml):
        if not PROFILE.fullmatch(profile) or home.is_symlink() or home.parent.is_symlink():
            raise ValueError("Hermes · invalid profile directory")
        self.mount, self.home, self.yaml = mount, home, yaml
        self.folder = drive_root(mount) / profile
        self.marker = home / ".colab-drive"
        self.previous = None
        self.checked = False

    def history(self):
        if drive_root(self.mount) != self.folder.parent:
            raise ValueError("Google Drive · mount changed")
        return snapshots(self.folder)

    def mark(self, path):
        self.previous = path
        self.checked = True
        with tempfile.NamedTemporaryFile(dir=self.home, delete=False) as tmp:
            tmp.write(path.name.encode())
        os.replace(tmp.name, self.marker)

    def restore(self, explicit=False):
        history = self.history()
        self.checked = True
        if not history:
            if explicit:
                raise ValueError("没有可恢复的备份 / No backup on Google Drive")
            return 0
        latest = history[-1]
        files = read_snapshot(latest, self.yaml)
        self.previous = latest
        # 本机已用过该版本，避免把用户主动删除的文件再恢复回来。
        if (
            not explicit
            and self.marker.is_file()
            and not self.marker.is_symlink()
            and self.marker.read_text() == latest.name
        ):
            return 0
        # 先验证所有目标，再写入。不要通过已存在的符号链接写到智能体目录以外。
        for name in files:
            target = self.home / name
            if target.resolve() != self.home.resolve() / name or target.is_symlink():
                raise ValueError(f"Hermes · symlink: {target}")
        restored = 0
        for name, (data, mode) in files.items():
            target = self.home / name
            if target.exists():
                continue
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            # 仅在本地文件系统上操作。写入中断不会留下只写了一半的记忆。
            with tempfile.NamedTemporaryFile(dir=target.parent) as stream:
                os.fchmod(stream.fileno(), mode)
                stream.write(data)
                stream.flush()
                try:
                    os.link(stream.name, target)
                except FileExistsError:
                    continue
            restored += 1
        self.mark(latest)
        return restored

    def save(self):
        raw = pack(self.home, self.yaml)
        digest = hashlib.sha256(raw).hexdigest()
        history = self.history()
        if history and history[-1].name.endswith(f"-{digest}.zip"):
            if self.previous != history[-1]:
                read_snapshot(history[-1], self.yaml)
                self.mark(history[-1])
            return history[-1]
        latest = history[-1] if history else None
        if self.checked and self.previous != latest:
            raise ValueError("网盘备份已变化，请先检查其他会话 / Drive changed in another session")
        self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        target = self.folder / f"hermes-{stamp}-{digest}.zip"
        with tempfile.NamedTemporaryFile(dir=self.folder, suffix=".part", delete=False) as tmp:
            pending = Path(tmp.name)
            try:
                tmp.write(raw)
                tmp.close()
                if hashlib.sha256(pending.read_bytes()).hexdigest() != digest:
                    raise OSError("Google Drive · 写入校验失败 / Failed to verify write")
                pending.replace(target)
            finally:
                pending.unlink(missing_ok=True)
        self.mark(target)
        for old in history[: 1 - KEEP]:
            old.unlink(missing_ok=True)
        return target
