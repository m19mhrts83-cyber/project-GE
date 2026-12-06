#!/usr/bin/env python3
"""パスワードの保存の入口（アイテム321 P0・設計案 6.2）。

ボットが変えたパスワードを置く・読む入口を 1 つに集約する。
保存先（バックエンド）は差し替え可能。今は Mac キーチェーン（暫定）。
本線の保存先（1Password の書込み用保管庫など）はアイテム322 の松野さんの決定待ちで、
決まったら Backend を 1 つ足して JARVIS_CRED_BACKEND で切り替えるだけにする。

入口（4 つ）:
  exists(site, field)               あるか（有無だけ。値は返さない）
  read(site, field)                 今の値を読む
  save_next(site, field, value)     次の値を保存し、読み戻して一致を確かめる（今の値は上書きしない）
  promote(site, field)              次→今に上げる。前の今は「前」に 1 世代だけ残す

パスワードを変える手順は「次を保存 → 読み戻し → サイトで変更 → 新しい方でログイン確認 → promote」。
結果が不明な時は promote せず、今と次の両方を残して止める（呼び出し側の責務）。

守り:
  - 値は例外・ログ・監査に出さない。監査（jarvis_relogin_audit）には「どのサイトの・どの欄を・
    いつ・どの保存先で・どの run が」だけ残す。
  - キーチェーンへ渡す値は argv に載せない（security -i の標準入力・16 進）。
  - 送金・振込の経路からは使わない（このモジュールは財務連携の再ログイン用）。
"""
from __future__ import annotations

import base64
import os
import re
import subprocess
from typing import Callable, Protocol

import jarvis_relogin_audit as audit

SLOTS = ("current", "next", "previous")
_NAME_RE = re.compile(r"^[a-z0-9_]{1,40}$")
SERVICE_PREFIX = "jarvis.relogin"


class CredentialStoreError(RuntimeError):
    """保存・読み出しの失敗。メッセージに値は入れない（理由の種類だけ）。"""


class Backend(Protocol):
    name: str

    def get(self, site: str, field: str, slot: str) -> str | None: ...
    def set(self, site: str, field: str, slot: str, value: str) -> None: ...
    def delete(self, site: str, field: str, slot: str) -> None: ...


def _check_name(site: str, field: str) -> None:
    if not _NAME_RE.match(site or "") or not _NAME_RE.match(field or ""):
        raise CredentialStoreError("invalid_site_or_field")


# ---------------------------------------------------------------- バックエンド


class MemoryBackend:
    """テスト・dry-run 用。プロセスが終わると消える。"""

    name = "memory"

    def __init__(self) -> None:
        self._d: dict[tuple[str, str, str], str] = {}

    def get(self, site: str, field: str, slot: str) -> str | None:
        return self._d.get((site, field, slot))

    def set(self, site: str, field: str, slot: str, value: str) -> None:
        self._d[(site, field, slot)] = value

    def delete(self, site: str, field: str, slot: str) -> None:
        self._d.pop((site, field, slot), None)


Runner = Callable[..., "subprocess.CompletedProcess[str]"]


class KeychainBackend:
    """Mac キーチェーン（暫定の保存先）。

    値は base64 の ASCII 文字列にして保存する（非 ASCII・記号でも `security` の出力が
    16 進表示に化けない。読み戻しの曖昧さをなくす）。書く時は argv に値を載せず、
    `security -i` の標準入力へ 16 進で渡す。
    """

    name = "keychain"
    _PREFIX = "b64:"

    def __init__(self, runner: Runner | None = None, keychain: str | None = None) -> None:
        self._run = runner or subprocess.run
        self._keychain = keychain or os.environ.get("JARVIS_CRED_KEYCHAIN", "").strip() or None

    @staticmethod
    def _service(site: str, slot: str) -> str:
        return f"{SERVICE_PREFIX}.{site}.{slot}"

    def get(self, site: str, field: str, slot: str) -> str | None:
        cmd = [
            "security",
            "find-generic-password",
            "-a",
            field,
            "-s",
            self._service(site, slot),
            "-w",
        ]
        if self._keychain:
            cmd.append(self._keychain)
        proc = self._run(cmd, capture_output=True, text=True)
        if proc.returncode != 0:
            return None  # 無い（44）も読めない場合も None。読めない理由は値を含まないので出さない
        raw = (proc.stdout or "").rstrip("\n")
        if not raw.startswith(self._PREFIX):
            raise CredentialStoreError("unexpected_item_format")
        try:
            return base64.b64decode(raw[len(self._PREFIX) :].encode("ascii")).decode("utf-8")
        except Exception as e:
            raise CredentialStoreError("unexpected_item_format") from e

    def set(self, site: str, field: str, slot: str, value: str) -> None:
        enc = (self._PREFIX + base64.b64encode(value.encode("utf-8")).decode("ascii")).encode("ascii")
        parts = [
            "add-generic-password",
            "-U",
            "-a",
            field,
            "-s",
            self._service(site, slot),
            "-X",
            enc.hex(),
        ]
        if self._keychain:
            parts.append(self._keychain)
        # 値は標準入力（security -i）で渡し、argv（ps で見える）に載せない
        proc = self._run(
            ["security", "-i"], input=" ".join(parts) + "\n", capture_output=True, text=True
        )
        if proc.returncode != 0 or "error" in (proc.stderr or "").lower():
            raise CredentialStoreError("keychain_write_failed")

    def delete(self, site: str, field: str, slot: str) -> None:
        cmd = ["security", "delete-generic-password", "-a", field, "-s", self._service(site, slot)]
        if self._keychain:
            cmd.append(self._keychain)
        self._run(cmd, capture_output=True, text=True)  # 無くても失敗にしない


_BACKENDS: dict[str, Callable[[], Backend]] = {
    "keychain": KeychainBackend,
    "memory": MemoryBackend,
}


def register_backend(name: str, factory: Callable[[], Backend]) -> None:
    """本線の保存先（1Password の書込み用保管庫など）を足す口。"""
    _BACKENDS[name] = factory


def default_backend() -> Backend:
    name = os.environ.get("JARVIS_CRED_BACKEND", "keychain").strip() or "keychain"
    try:
        return _BACKENDS[name]()
    except KeyError as e:
        raise CredentialStoreError("unknown_backend") from e


# ---------------------------------------------------------------- 入口


def exists(site: str, field: str, *, slot: str = "current", backend: Backend | None = None) -> bool:
    _check_name(site, field)
    if slot not in SLOTS:
        raise CredentialStoreError("invalid_slot")
    be = backend or default_backend()
    return be.get(site, field, slot) is not None


def read(site: str, field: str, *, slot: str = "current", backend: Backend | None = None) -> str:
    _check_name(site, field)
    if slot not in SLOTS:
        raise CredentialStoreError("invalid_slot")
    be = backend or default_backend()
    value = be.get(site, field, slot)
    if value is None:
        raise CredentialStoreError("not_found")
    audit.register_secret(value)
    return value


def save_next(
    site: str,
    field: str,
    value: str,
    *,
    run_id: str = "",
    backend: Backend | None = None,
) -> None:
    """次の値を保存し、読み戻して一致を確かめる。今の値には触らない。"""
    _check_name(site, field)
    if not value:
        raise CredentialStoreError("empty_value")
    be = backend or default_backend()
    audit.register_secret(value)
    try:
        be.set(site, field, "next", value)
        back = be.get(site, field, "next")
    except CredentialStoreError:
        audit.record(
            "cred_save_next", run_id=run_id, site=site, changed_field=field,
            store=be.name, slot="next", result="failed", reason="write_failed",
        )
        raise
    if back != value:
        audit.record(
            "cred_save_next", run_id=run_id, site=site, changed_field=field,
            store=be.name, slot="next", result="failed", reason="readback_mismatch",
        )
        raise CredentialStoreError("readback_mismatch")
    audit.record(
        "cred_save_next", run_id=run_id, site=site, changed_field=field,
        store=be.name, slot="next", result="ok",
    )


def promote(
    site: str,
    field: str,
    *,
    run_id: str = "",
    backend: Backend | None = None,
) -> None:
    """次→今。前の「今」は「前」に 1 世代だけ残す。失敗した時は今と次を両方残す。"""
    _check_name(site, field)
    be = backend or default_backend()
    nxt = be.get(site, field, "next")
    if nxt is None:
        audit.record(
            "cred_promote", run_id=run_id, site=site, changed_field=field,
            store=be.name, result="failed", reason="no_next",
        )
        raise CredentialStoreError("no_next")
    audit.register_secret(nxt)
    cur = be.get(site, field, "current")
    try:
        if cur is not None:
            audit.register_secret(cur)
            be.set(site, field, "previous", cur)
            if be.get(site, field, "previous") != cur:
                raise CredentialStoreError("readback_mismatch")
        be.set(site, field, "current", nxt)
        if be.get(site, field, "current") != nxt:
            raise CredentialStoreError("readback_mismatch")
    except CredentialStoreError as e:
        audit.record(
            "cred_promote", run_id=run_id, site=site, changed_field=field,
            store=be.name, slot="current", result="failed", reason=str(e),
        )
        raise
    be.delete(site, field, "next")  # 今に上がったので次は空ける（前は残す）
    audit.record(
        "cred_promote", run_id=run_id, site=site, changed_field=field,
        store=be.name, slot="current", result="ok",
    )
