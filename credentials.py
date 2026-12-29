# SPDX-FileCopyrightText: 2026 AUimpostor <auimpostor@outlook.com>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Copyright (C) 2026 AUimpostor <auimpostor@outlook.com>
# Homework Manager is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# Homework Manager is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with Homework Manager. If not, see <https://www.gnu.org/licenses/>.

"""Portable vault for trusted built-ins. Never pass a Vault to component workers."""

import base64
import ctypes
import json
import os
import re
import threading
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.argon2 import Argon2id

from config import _file_lock, _save_json, data_directory, read_json_file, read_shared_bytes

_LOCK = threading.RLock()
_LIMIT = 8 << 20


class VaultError(ValueError):
    pass


def transaction(directory):
    return _file_lock(_LOCK, data_directory(directory) / "credentials.json", "Credentials")


class _Blob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_ulong), ("data", ctypes.c_void_p)]


def _dpapi(raw, protect):
    if os.name != "nt":
        raise VaultError("本机不支持 Windows 凭据保护")
    buffer = ctypes.create_string_buffer(raw)
    source = _Blob(len(raw), ctypes.addressof(buffer))
    result = _Blob()
    api = ctypes.windll.crypt32
    call = api.CryptProtectData if protect else api.CryptUnprotectData
    if not call(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
        raise VaultError("Windows 用户无法解锁凭据")
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(result.data))


def legacy_secret(value):
    try:
        if value.startswith("dpapi:"):
            return _dpapi(_decode(value[6:]), False).decode()
        # Previous non-Windows builds wrote Base64. Reject ambiguous raw input.
        return _decode(value).decode()
    except (ValueError, AttributeError, TypeError):
        raise VaultError("旧配置或备份无法解密，请在原电脑使用原 Windows 用户迁移") from None


def _encode(raw):
    return base64.b64encode(raw).decode("ascii")


def _decode(value, length=None):
    if not isinstance(value, str):
        raise VaultError("凭据库格式错误")
    raw = base64.b64decode(value, validate=True)
    if length is not None and len(raw) != length:
        raise VaultError("凭据库字段长度错误")
    return raw


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def _seal(key, raw, context):
    nonce = os.urandom(12)
    return {"nonce": _encode(nonce),
            "ciphertext_tag": _encode(AESGCM(key).encrypt(nonce, raw, _json(context)))}


def _open(key, box, context):
    return AESGCM(key).decrypt(_decode(box["nonce"], 12),
                               _decode(box["ciphertext_tag"]), _json(context))


def _derive(password, kdf):
    values = [kdf["memory_kib"], kdf["iterations"], kdf["lanes"]]
    if (kdf["name"] != "Argon2id" or any(type(n) is not int for n in values)
            or not 65536 <= values[0] <= 262144 or not 2 <= values[1] <= 6
            or not 1 <= values[2] <= 4):
        raise VaultError("凭据库派生参数超出范围")
    if not isinstance(password, str) or not password or len(password) > 1024:
        raise VaultError("请输入 1 至 1024 个字符的凭据库密码")
    return Argon2id(salt=_decode(kdf["salt"], 16), length=32, memory_cost=values[0],
                    iterations=values[1], lanes=values[2]).derive(password.encode())


class Vault:
    def __init__(self, directory):
        self.path = data_directory(directory) / "credentials.json"
        self.records = {}
        self.key = None
        try:
            raw = read_shared_bytes(self.path, _LIMIT + 1)
        except FileNotFoundError:
            self.document = None
            return
        try:
            if len(raw) > _LIMIT:
                raise ValueError
            self.document = json.loads(raw.decode("utf-8"))
            if (type(self.document["version"]) is not int or self.document["version"] != 1
                    or not re.fullmatch("[0-9a-f]{32}", self.document["id"])):
                raise ValueError
        except (ValueError, TypeError, KeyError, RecursionError):
            raise VaultError("凭据库版本或格式无效，请恢复完整备份") from None

    @property
    def local(self):
        root = os.environ.get("LOCALAPPDATA")
        if not root:
            raise VaultError("找不到 Windows 用户目录")
        return Path(root) / "HomeworkManager" / "credentials" / (self.document["id"] + ".json")

    def _context(self, purpose):
        return ["HWM", 1, self.document["id"], purpose]

    def _unwrap(self, password):
        kdf = self.document["kdf"]
        return _open(_derive(password, kdf), self.document["master"], self._context(kdf))

    def _wrap(self, password):
        kdf = {"name": "Argon2id", "salt": _encode(os.urandom(16)),
               "memory_kib": 65536, "iterations": 3, "lanes": 4}
        self.document["kdf"] = kdf
        self.document["master"] = _seal(_derive(password, kdf), self.key, self._context(kdf))
        if self._unwrap(password) != self.key:
            raise VaultError("主密钥验证失败")
        # Authenticate the password envelope even on the DPAPI-only path.
        self.document["check"] = _seal(self.key, b"", self._envelope())

    def _envelope(self):
        return self._context(["master", self.document["kdf"], self.document["master"]])

    def _remember(self):
        protected = _dpapi(self.key, True)
        if _dpapi(protected, False) != self.key:
            raise VaultError("本机解锁验证失败")
        _save_json(self.local, {"dpapi": _encode(protected)})

    def create(self, password):
        if self.document is not None:
            raise VaultError("凭据库已存在")
        self.document = {"version": 1, "id": os.urandom(16).hex()}
        self.key = AESGCM.generate_key(bit_length=256)
        self._wrap(password)
        self._remember()

    def unlock(self, password=None):
        if self.document is None:
            raise VaultError("缺少配套凭据库，请恢复完整备份")
        try:
            key = (self._unwrap(password) if password is not None else
                   _dpapi(_decode(read_json_file(self.local)["dpapi"]), False))
            if len(key) != 32 or _open(key, self.document["check"], self._envelope()) != b"":
                raise ValueError
            records = json.loads(_open(key, self.document["entries"], self._context("entries")))
            if not isinstance(records, dict):
                raise ValueError
        except (OSError, ValueError, TypeError, KeyError, IndexError, InvalidTag, RecursionError):
            raise VaultError("请解锁凭据库，密码错误或凭据库损坏时请检查备份") from None
        self.key, self.records = key, records
        if password is not None:
            self._remember()
        return self

    def change_password(self, old, new):
        self.unlock(old)
        self._wrap(new)
        _save_json(self.path, self.document)

    def get(self, component, purpose, ref):
        record = self.records.get(ref) if isinstance(ref, str) else None
        if (not isinstance(record, list) or len(record) != 3
                or record[:2] != [component, purpose] or not isinstance(record[2], str)):
            raise VaultError("凭据 ID 不匹配，请恢复配套的凭据库和推送配置")
        return record[2]

    def put(self, component, purpose, value):
        ref = os.urandom(16).hex()
        self.records[ref] = [component, purpose, value]
        return ref

    def retain(self, component, refs):
        """Remove retired entries only after the owner has committed its new IDs."""
        retired = [ref for ref, record in self.records.items()
                   if record[0] == component and ref not in refs]
        if retired:
            for ref in retired:
                del self.records[ref]
            self.save()

    def save(self):
        context = self._context("entries")
        box = _seal(self.key, _json(self.records), context)
        if json.loads(_open(self.key, box, context)) != self.records:
            raise VaultError("凭据验证失败")
        self.document["entries"] = box
        if len(_json(self.document)) > _LIMIT - 4096:
            raise VaultError("凭据库过大")
        _save_json(self.path, self.document)

