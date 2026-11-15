"""API keys live in an OS credential vault, never in SQLite or a local key file."""

import importlib
import re
import sys
from uuid import uuid4

from app.errors import UserError

SERVICE = "career-workbench-agent"
UNAVAILABLE = (
    "无法访问系统安全存储。请解锁 macOS 钥匙串 / Windows 凭据管理器，"
    "Linux 请启用 Secret Service；密钥不会退回数据库明文保存。"
)


def mask_api_key(key):
    return ("sk-••••" + key[-4:] if len(key) >= 8 else "••••") if key else ""


class SystemSecretStore:
    def __init__(self):
        self._native = None

    def _backend(self):
        if self._native is None:
            # Choose only native, protected backends. Do not use keyring's plugin
            # selection, an environment-selected backend, or keyrings.alt files.
            module, name = {
                "darwin": ("macOS", "Keyring"),
                "win32": ("Windows", "WinVaultKeyring"),
            }.get(sys.platform, ("SecretService", "Keyring"))
            try:
                backend = getattr(importlib.import_module("keyring.backends." + module), name)()
                if backend.priority <= 0:
                    raise RuntimeError
                if sys.platform == "darwin":
                    backend.keychain = None  # Use the user's default system keychain.
                self._native = backend
            except Exception:
                raise UserError(UNAVAILABLE, 503) from None
        return self._native

    @staticmethod
    def _account(reference):
        if not re.fullmatch(r"[0-9a-f]{32}", reference):
            raise UserError("密钥引用无效，请在设置中重新填写并保存 API Key。")
        return "llm-api-key:" + reference

    def store(self, key):
        reference = uuid4().hex
        account = self._account(reference)
        backend = self._backend()
        try:
            backend.set_password(SERVICE, account, key)
            if backend.get_password(SERVICE, account) != key:
                raise RuntimeError
        except Exception:
            # Only clean up the newly allocated entry; never overwrite an old key.
            try:
                backend.delete_password(SERVICE, account)
            except Exception:
                pass
            raise UserError(UNAVAILABLE, 503) from None
        return reference

    def read(self, reference):
        account = self._account(reference)
        backend = self._backend()
        try:
            key = backend.get_password(SERVICE, account)
        except Exception:
            raise UserError(UNAVAILABLE, 503) from None
        if not key:
            raise UserError("系统安全存储中未找到该密钥，请在设置中重新填写并保存 API Key。")
        return key

    def discard(self, reference):
        """Best effort orphan cleanup; a protected old entry is safer than data loss."""
        try:
            self._backend().delete_password(SERVICE, self._account(reference))
        except Exception:
            pass
