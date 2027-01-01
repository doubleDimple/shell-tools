"""Private keyring for the Colab CLI on a headless Linux host."""

import os
import stat
import tempfile
from pathlib import Path

from cryptography.fernet import Fernet
from keyring.backend import KeyringBackend
from keyring.errors import PasswordDeleteError


def _private_directory(path):
    path.mkdir(parents=True, mode=0o700, exist_ok=True)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise PermissionError(f"Expected a private directory (700): {path}")


def _read(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise PermissionError(f"Expected a private file (600): {path}")
        return stream.read()


def _write(path, data, *, replace):
    # Publish only a complete file. Two first-time logins must agree on one key.
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
        try:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
            if replace:
                os.replace(tmp, path)
            else:
                try:
                    os.link(tmp, path)
                except FileExistsError:
                    pass
        finally:
            tmp.unlink(missing_ok=True)


class ColabKeyring(KeyringBackend):
    """Only handle google-colab-cli's OAuth entry. Never accept other application secrets."""

    priority = 1

    def __init__(self):
        super().__init__()
        self.token = Path.home() / ".config/google-colab/auth/colab.enc"
        self.key = Path.home() / ".local/share/google-colab-auth/key"

    @staticmethod
    def _check(service, username):
        if (service, username) != ("google-colab-cli", "oauth_token"):
            raise ValueError("Unsupported keyring entry")

    def get_password(self, service, username):
        self._check(service, username)
        if not self.token.exists():
            return None
        _private_directory(self.token.parent)
        _private_directory(self.key.parent)
        return Fernet(_read(self.key)).decrypt(_read(self.token)).decode()

    def set_password(self, service, username, password):
        self._check(service, username)
        _private_directory(self.token.parent)
        _private_directory(self.key.parent)
        if not self.key.exists():
            _write(self.key, Fernet.generate_key(), replace=False)
        encrypted = Fernet(_read(self.key)).encrypt(password.encode())
        _write(self.token, encrypted, replace=True)

    def delete_password(self, service, username):
        self._check(service, username)
        if not self.token.exists():
            raise PasswordDeleteError("Colab credential not found")
        _private_directory(self.token.parent)
        self.token.unlink()
