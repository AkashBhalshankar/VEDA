"""A small encrypted vault for passwords and secrets (unlocked with a passphrase you type; never spoken).

File format: JSON with a random salt and one Fernet token. The key comes from the passphrase with scrypt. Nothing
is stored in clear text, and the passphrase itself is never stored anywhere.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import tempfile
from datetime import datetime
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

SCRYPT = {"n": 2**15, "r": 8, "p": 1}
MIN_PASSPHRASE = 8


class VaultError(Exception):
    """Base class for vault problems."""


class WrongPassphrase(VaultError):
    pass


class VaultMissing(VaultError):
    pass


def _key(passphrase: str, salt: bytes, params: dict) -> bytes:
    raw = hashlib.scrypt(passphrase.encode("utf-8"), salt=salt, dklen=32, maxmem=128 * 1024 * 1024, **params)
    return base64.urlsafe_b64encode(raw)


class Vault:
    def __init__(self, path: str | Path, params: dict | None = None):
        self.path = Path(path)
        self.params = params or SCRYPT
        self._items: dict[str, dict] | None = None
        self._salt = b""
        self._fernet: Fernet | None = None

    # ---- lifecycle --------------------------------------------------------------------------

    def exists(self) -> bool:
        return self.path.is_file()

    def create(self, passphrase: str) -> None:
        if self.exists():
            raise VaultError("a vault already exists here")
        if len(passphrase) < MIN_PASSPHRASE:
            raise VaultError(f"use a passphrase of at least {MIN_PASSPHRASE} characters")
        self._salt = secrets.token_bytes(16)
        self._fernet = Fernet(_key(passphrase, self._salt, self.params))
        self._items = {}
        self._save()

    def unlock(self, passphrase: str) -> None:
        if not self.exists():
            raise VaultMissing("no vault yet")
        try:
            doc = json.loads(self.path.read_text(encoding="utf-8"))
            salt = base64.b64decode(doc["salt"])
            params = doc.get("scrypt", self.params)
            fernet = Fernet(_key(passphrase, salt, params))
            self._items = json.loads(fernet.decrypt(doc["data"].encode("ascii")))
        except InvalidToken as exc:
            raise WrongPassphrase("wrong passphrase (or the vault file was changed)") from exc
        except (KeyError, ValueError, TypeError) as exc:
            raise VaultError("the vault file is damaged") from exc
        self._salt, self._fernet, self.params = salt, fernet, params

    def _need(self) -> dict[str, dict]:
        if self._items is None or self._fernet is None:
            raise VaultError("the vault is locked")
        return self._items

    def _save(self) -> None:
        items = self._need()
        token = self._fernet.encrypt(json.dumps(items).encode("utf-8")).decode("ascii")  # type: ignore[union-attr]
        doc = {"v": 1, "scrypt": self.params, "salt": base64.b64encode(self._salt).decode("ascii"), "data": token}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".vault-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(doc, f)
            os.replace(tmp, self.path)  # a crash mid-save never leaves a half-written vault
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    # ---- items ------------------------------------------------------------------------------

    def names(self) -> list[str]:
        return sorted(self._need(), key=str.lower)

    def set(self, name: str, secret: str, username: str = "", note: str = "") -> bool:
        """Add or replace an entry. Returns True if it was new."""
        items = self._need()
        name = name.strip()
        if not name or not secret:
            raise VaultError("an entry needs a name and a secret")
        existing = next((k for k in items if k.lower() == name.lower()), None)
        key = existing or name
        items[key] = {"username": username, "secret": secret, "note": note,
                      "updated": datetime.now().strftime("%Y-%m-%d %H:%M")}
        self._save()
        return existing is None

    def get(self, name: str) -> dict:
        items = self._need()
        key = next((k for k in items if k.lower() == name.strip().lower()), None)
        if key is None:
            raise KeyError(name)
        return {"name": key, **items[key]}

    def delete(self, name: str) -> bool:
        items = self._need()
        key = next((k for k in items if k.lower() == name.strip().lower()), None)
        if key is None:
            return False
        del items[key]
        self._save()
        return True

    def change_passphrase(self, new: str) -> None:
        self._need()
        if len(new) < MIN_PASSPHRASE:
            raise VaultError(f"use a passphrase of at least {MIN_PASSPHRASE} characters")
        self._salt = secrets.token_bytes(16)
        self._fernet = Fernet(_key(new, self._salt, self.params))
        self._save()
