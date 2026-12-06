#!/usr/bin/env python3
"""パスワードの保存の入口（アイテム321 P0・設計案 6.2）。

ボットが変えたパスワードを置く・読む入口を 1 つに集約する。
保存先（バックエンド）は差し替え可能（JARVIS_CRED_BACKEND）。
  - keychain  : Mac キーチェーン（暫定。予備）
  - 1password : エージェント保管庫（本線・既定。書込み鍵 jarvis-agents-rw。2026-12-06 松野さん決定・65_ の決まり3つ）
                ①消さない（直すだけ。欄を空にすることはあっても項目・欄は消さない）
                ②変えたら Slack で一報（項目と時刻だけ。値なし）③値はログ・チャット・Slack に出さない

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
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Protocol
from zoneinfo import ZoneInfo

import jarvis_relogin_audit as audit

SLOTS = ("current", "next", "previous")
_NAME_RE = re.compile(r"^[a-z0-9_]{1,40}$")
SERVICE_PREFIX = "jarvis.relogin"
JST = ZoneInfo("Asia/Tokyo")
REPO = Path(__file__).resolve().parents[1]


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


class OnePasswordBackend:
    """エージェント保管庫（1Password）。本線の保存先。

    - 鍵: サービスアカウント jarvis-agents-rw（キーチェーン `-s op-sa-jarvis-agents-rw`）。書く処理だけがこの鍵を読む。
      op にだけ環境変数で渡し、argv・ログには出さない。
    - 項目: `relogin_<site>`（セキュアノート。PASSWORD 種別は主パスワード欄が必須で合わないため）。欄は `<field>_current` / `<field>_next` / `<field>_previous`。
    - 書き込み: `op item create|edit --template <0600 の一時ファイル>`（値を argv に載せない）。
    - 読み取りに失敗した時は「無い」と区別して例外にする（読取失敗を無いものとして扱わない）。
    - 消さない: delete() は欄を空にするだけ（項目・欄は残る。履歴は 1Password 側に残る）。
    """

    name = "1password"
    TOKEN_SERVICE = "op-sa-jarvis-agents-rw"

    def __init__(
        self,
        runner: Runner | None = None,
        vault: str | None = None,
        op_bin: str | None = None,
        token_reader: Callable[[], str] | None = None,
    ) -> None:
        self._run = runner or subprocess.run
        self._vault = vault or os.environ.get("JARVIS_OP_AGENT_VAULT", "").strip() or "エージェント"
        self._op = op_bin or os.environ.get("OP_BIN", "").strip() or "/usr/local/bin/op"
        self._token_reader = token_reader or self._read_token_from_keychain

    @staticmethod
    def _title(site: str) -> str:
        return f"relogin_{site}"

    @staticmethod
    def _label(field: str, slot: str) -> str:
        return f"{field}_{slot}"

    def _read_token_from_keychain(self) -> str:
        proc = self._run(
            # 65_ の書き方どおりサービス名だけで引く（この鍵の項目のアカウント名は $USER ではない）
            ["security", "find-generic-password", "-s", self.TOKEN_SERVICE, "-w"],
            capture_output=True,
            text=True,
        )
        tok = (proc.stdout or "").strip() if proc.returncode == 0 else ""
        if not tok:
            raise CredentialStoreError("op_write_token_missing")
        return tok

    def _op_run(self, args: list[str]) -> "subprocess.CompletedProcess[str]":
        env = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "USER", "LANG", "TMPDIR")}
        env["OP_SERVICE_ACCOUNT_TOKEN"] = self._token_reader()
        return self._run([self._op, *args], capture_output=True, text=True, env=env)

    def _titles(self) -> set[str]:
        proc = self._op_run(["item", "list", "--vault", self._vault, "--format", "json"])
        if proc.returncode != 0:
            raise CredentialStoreError("op_list_failed")
        try:
            return {str(it.get("title") or "") for it in json.loads(proc.stdout or "[]")}
        except ValueError as e:
            raise CredentialStoreError("op_list_failed") from e

    def get(self, site: str, field: str, slot: str) -> str | None:
        title = self._title(site)
        if title not in self._titles():
            return None
        # `op read op://…` は日本語の保管庫名を受け付けないので、項目を指定して欄だけ取る
        proc = self._op_run(
            ["item", "get", title, "--vault", self._vault, "--fields", f"label={self._label(field, slot)}",
             "--reveal", "--format", "json"]
        )
        if proc.returncode != 0:
            err = (proc.stderr or "").lower()
            if "isn't a field" in err or "does not have a field" in err or "no field" in err:
                return None
            raise CredentialStoreError("op_read_failed")
        try:
            data = json.loads(proc.stdout or "{}")
        except ValueError as e:
            raise CredentialStoreError("op_read_failed") from e
        if isinstance(data, list):
            data = data[0] if data else {}
        value = data.get("value") if isinstance(data, dict) else None
        return value if value else None

    def _with_template(self, args_head: list[str], template: dict[str, Any]) -> None:
        fd, tmp = tempfile.mkstemp(prefix="relogin_op_", suffix=".json")
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(template, f)
            proc = self._op_run([*args_head, "--template", tmp, "--vault", self._vault, "--format", "json"])
        finally:
            Path(tmp).unlink(missing_ok=True)
        if proc.returncode != 0:
            raise CredentialStoreError("op_write_failed")  # stderr は値を含みうるので出さない

    def set(self, site: str, field: str, slot: str, value: str) -> None:
        title, label = self._title(site), self._label(field, slot)
        new_field = {"id": label, "label": label, "type": "CONCEALED", "value": value}
        if title not in self._titles():
            self._with_template(
                ["item", "create"],
                {"title": title, "category": "SECURE_NOTE", "fields": [new_field]},
            )
            return
        got = self._op_run(["item", "get", title, "--vault", self._vault, "--format", "json"])
        if got.returncode != 0:
            raise CredentialStoreError("op_read_failed")
        try:
            item = json.loads(got.stdout)
        except ValueError as e:
            raise CredentialStoreError("op_read_failed") from e
        fields = item.setdefault("fields", [])
        for f in fields:
            if f.get("label") == label:
                f["value"] = value
                break
        else:
            fields.append(new_field)
        self._with_template(["item", "edit", title], item)

    def delete(self, site: str, field: str, slot: str) -> None:
        # 消さない：欄を空にするだけ。項目が無い・欄が無い時は何もしない
        if self.get(site, field, slot) is None:
            return
        self.set(site, field, slot, "")


_BACKENDS: dict[str, Callable[[], Backend]] = {
    "keychain": KeychainBackend,
    "1password": OnePasswordBackend,
    "memory": MemoryBackend,
}


def register_backend(name: str, factory: Callable[[], Backend]) -> None:
    """本線の保存先（1Password の書込み用保管庫など）を足す口。"""
    _BACKENDS[name] = factory


def default_backend() -> Backend:
    name = os.environ.get("JARVIS_CRED_BACKEND", "1password").strip() or "1password"
    try:
        return _BACKENDS[name]()
    except KeyError as e:
        raise CredentialStoreError("unknown_backend") from e


# ---------------------------------------------------------------- 変えたら Slack で一報（項目と時刻だけ）

Notifier = Callable[[dict[str, str]], None]
_notifier: Notifier | None = None


def slack_notifier(event: dict[str, str]) -> None:
    """Slack #ai-hub へ短く一報。項目名・保存先・時刻だけ。値は書かない（65_ 決まり②③）。"""
    what = {
        "save_next": "次のパスワードを保存しました",
        "promote": "パスワードを切り替えました",
        "import_current": "パスワードを保管庫へ移しました",
    }.get(event.get("event", ""), "パスワードを更新しました")
    store = {"1password": "1Password エージェント保管庫", "keychain": "Mac キーチェーン（暫定）"}.get(
        event.get("store", ""), event.get("store", "")
    )
    text = (
        f"【613 財務ログイン】{what}\n\n"
        f"項目: {event.get('site', '')} の {event.get('field', '')}\n"
        f"保存先: {store}\n"
        f"時刻: {event.get('time', '')}\n\n"
        "値は書きません。個人の保管庫は、この一報を見て直してください"
    )
    cmd = [
        sys.executable, str(REPO / "scripts" / "jarvis_slack_webhook_post.py"),
        "--channel", "hub", "--agent", "613", "--signal", "none", "--text", text,
    ]
    if not any(os.environ.get(k) for k in ("SLACK_WEBHOOK_AI_TEAM_HUB", "SLACK_WEBHOOK_AI_TEAM_REPORT")):
        env_file = Path.home() / "git-repos" / ".env.jarvis_private"
        if env_file.is_file():  # Webhook は .env.jarvis_private にある（zsh で source して渡す）
            cmd = ["/bin/zsh", "-c", 'set -a; source "$1"; set +a; shift; exec "$@"', "zsh", str(env_file), *cmd]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if proc.returncode != 0:  # 0 以外（未設定・失敗・結果不明）は「一報できた」とは言わない
        raise RuntimeError(f"slack_rc_{proc.returncode}")


def set_notifier(fn: Notifier | None) -> None:
    global _notifier
    _notifier = fn


def use_slack_notice() -> None:
    """本番の処理（パスワードを変える・移す）が呼ぶ。JARVIS_CRED_NOTIFY=0 で止められる。"""
    if os.environ.get("JARVIS_CRED_NOTIFY", "1").strip() != "0":
        set_notifier(slack_notifier)


def _announce(event: str, site: str, field: str, be: Backend, run_id: str) -> None:
    if _notifier is None or be.name == "memory":
        return
    try:
        _notifier(
            {
                "event": event,
                "site": site,
                "field": field,
                "store": be.name,
                "time": datetime.now(JST).strftime("%m/%d %H:%M"),
            }
        )
        res = "ok"
    except Exception:  # 一報の失敗で保存は失敗にしない。ただし監査に残す
        res = "failed"
    audit.record("cred_notice", run_id=run_id, site=site, changed_field=field, store=be.name, result=res)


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
    _announce("save_next", site, field, be, run_id)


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
    _announce("promote", site, field, be, run_id)


def import_current(
    site: str,
    field: str,
    value: str,
    *,
    run_id: str = "",
    backend: Backend | None = None,
) -> str:
    """別の置き場にある今のパスワードを、この保存先の「今」へ移す（一度きりの移行用）。

    すでに「今」がある時は上書きしない。同じ値なら "same"、違う値なら "conflict" を返して何もしない。
    移した時は "imported"。移し元は消さない。
    """
    _check_name(site, field)
    if not value:
        raise CredentialStoreError("empty_value")
    be = backend or default_backend()
    audit.register_secret(value)
    cur = be.get(site, field, "current")
    if cur is not None:
        audit.register_secret(cur)
        return "same" if cur == value else "conflict"
    be.set(site, field, "current", value)
    if be.get(site, field, "current") != value:
        audit.record(
            "cred_import", run_id=run_id, site=site, changed_field=field,
            store=be.name, slot="current", result="failed", reason="readback_mismatch",
        )
        raise CredentialStoreError("readback_mismatch")
    audit.record(
        "cred_import", run_id=run_id, site=site, changed_field=field,
        store=be.name, slot="current", result="ok",
    )
    _announce("import_current", site, field, be, run_id)
    return "imported"
