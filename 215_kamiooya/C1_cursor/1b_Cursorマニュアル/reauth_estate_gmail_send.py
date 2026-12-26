#!/usr/bin/env python3
"""token_estate.json を Gmail フルスコープ（readonly+modify+send）で再同意する。

パートナー送信（yoritoori_send）で毎回ブラウザが出るときの是正用。
一度成功すれば refresh_token で自動更新され、毎回の同意は不要。

使い方:
  cd ~/git-repos/215_kamiooya/C1_cursor/1b_Cursorマニュアル
  ~/selenium_env/venv/bin/python reauth_estate_gmail_send.py
  # 送信用の別の鍵（mail_automation/token_estate.json）を直す時:
  ~/selenium_env/venv/bin/python reauth_estate_gmail_send.py --token ../mail_automation/token_estate.json

2026-12-23 から:
  - 先に refresh_token の実際の許可を確かめ、読み取り・変更・送信が残っていれば
    記録を戻すだけで終わる（ブラウザ不要）。--force-consent で必ず同意画面を出す。
  - 同意の結果の実際の許可が 3 つ揃わない時は、既存の token を上書きしない
    （送信だけ等に縮めて読み取りの道具を 403 にしないため）。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import webbrowser
from pathlib import Path

from google_auth_oauthlib.flow import InstalledAppFlow

from gmail_api_scopes import (
    GMAIL_SCOPES_215,
    granted_scopes_from_token_record,
    heal_token_scopes_via_refresh,
    merge_gmail_scopes_for_persist,
    resolve_scopes_for_oauth_flow,
    write_token_file_private,
)
from gmail_to_yoritoori import credentials_path

# gmail_token_sync は mail_automation 配下（yoritoori_send / gmail_to_yoritoori と同じ）
_MAIL_AUTO = Path(__file__).resolve().parent.parent / "mail_automation"
if _MAIL_AUTO.is_dir() and str(_MAIL_AUTO) not in sys.path:
    sys.path.insert(0, str(_MAIL_AUTO))
try:
    from gmail_token_sync import save_token_json_and_sync
except ImportError:
    def save_token_json_and_sync(  # type: ignore[misc]
        token_path: Path,
        creds_json: str,
        *,
        log_prefix: str = "📎 Gmail token",
    ) -> None:
        Path(token_path).parent.mkdir(parents=True, exist_ok=True)
        Path(token_path).write_text(creds_json, encoding="utf-8")
        print(
            f"{log_prefix}: WARN gmail_token_sync 未読込のためローカル保存のみ"
            "（OneDrive / GitHub Secret 同期なし）。"
            f" mail_automation を確認してください: {_MAIL_AUTO}",
            file=sys.stderr,
        )


DEFAULT_TOKEN = Path(__file__).resolve().parent / "token_estate.json"
LOGIN_HINT = "matsuno.estate@gmail.com"


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="estate Gmail token を読み取り・変更・送信で取り直す")
    ap.add_argument(
        "--token",
        default=os.environ.get("REAUTH_ESTATE_TOKEN_PATH", str(DEFAULT_TOKEN)),
        help="直す token の場所（既定: 1b の token_estate.json）",
    )
    ap.add_argument(
        "--force-consent",
        action="store_true",
        help="refresh で戻せても、必ずブラウザの同意をやり直す",
    )
    return ap.parse_args(argv)


def actual_granted_scopes(creds) -> set[str]:
    """同意・refresh の結果として Google が返した実際の許可（無ければ空）。"""
    return set(getattr(creds, "granted_scopes", None) or [])


def _save(token: Path, payload: str) -> None:
    # 1b の token_estate.json だけ OneDrive / GitHub Secret へ追従する。
    # 別の場所の鍵（mail_automation 等）は、その場所に書くだけ（Secret を別の鍵で上書きしない）。
    if token.resolve() == DEFAULT_TOKEN.resolve():
        save_token_json_and_sync(token, payload)
    else:
        write_token_file_private(token, payload)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    TOKEN = Path(args.token).expanduser().resolve()
    if not credentials_path.is_file():
        print(f"credentials.json がありません: {credentials_path}", file=sys.stderr)
        return 1

    print(
        "📎 estate 送信用フルスコープ再同意\n"
        f"   アカウント: {LOGIN_HINT}\n"
        "   ブラウザで「許可」してください（読取・変更・送信）。\n"
        "   一度成功すれば、以後は毎回聞かれません。",
        flush=True,
    )

    existing: dict | None = None
    if TOKEN.is_file():
        try:
            existing = json.loads(TOKEN.read_text(encoding="utf-8"))
        except Exception:
            existing = None
    if existing and not args.force_consent and heal_token_scopes_via_refresh(TOKEN, existing):
        if TOKEN == DEFAULT_TOKEN.resolve():
            _save(TOKEN, TOKEN.read_text(encoding="utf-8"))  # OneDrive / Secret へも追従
        print(
            f"✅ {TOKEN.name}: refresh_token の許可は読み取り・変更・送信のまま。"
            "記録を戻しました（ブラウザ不要）。"
        )
        return 0

    flow_scopes = resolve_scopes_for_oauth_flow(GMAIL_SCOPES_215, existing)

    flow = InstalledAppFlow.from_client_secrets_file(
        str(credentials_path), list(flow_scopes)
    )
    _wb_get = webbrowser.get

    def _get_and_wrap(using=None):
        ctrl = _wb_get(using)
        _ctrl_open = ctrl.open

        def _open_and_echo(url, new=0, autoraise=True):
            print(f"   認可URL: {url}", flush=True)
            if sys.platform == "darwin":
                try:
                    subprocess.run(
                        ["open", "-a", "Google Chrome", url],
                        check=False,
                        capture_output=True,
                        timeout=10,
                    )
                except Exception:
                    pass
            try:
                return _ctrl_open(url, new=new, autoraise=autoraise)
            except Exception:
                return False

        ctrl.open = _open_and_echo  # type: ignore[method-assign]
        return ctrl

    webbrowser.get = _get_and_wrap  # type: ignore[assignment]
    try:
        creds = flow.run_local_server(
            port=0,
            open_browser=True,
            timeout_seconds=600,
            access_type="offline",
            prompt="consent",
            login_hint=LOGIN_HINT,
        )
    finally:
        webbrowser.get = _wb_get  # type: ignore[assignment]

    granted = actual_granted_scopes(creds)
    lacking = sorted(set(GMAIL_SCOPES_215) - granted) if granted else []
    if lacking:
        # 同意画面でチェックを外した等。記録だけ合流すると「付いているふり」になり、
        # 読み取りの道具が 403 で落ちる。既存の token はそのまま残す。
        print(
            f"❌ 許可が足りません（不足: {[s.rsplit('.', 1)[-1] for s in lacking]}）。"
            f" {TOKEN.name} は上書きしていません。同意画面で全部にチェックを入れてやり直してください。",
            file=sys.stderr,
        )
        return 1

    payload = merge_gmail_scopes_for_persist(
        creds.to_json(),
        existing_token_path=TOKEN,
        existing_record=existing,
    )
    # 保存＋ミラー。フルスコープなら GMAIL_ESTATE_TOKEN_B64 も追従（失敗しても送信は止めない）
    _save(TOKEN, payload)
    data = json.loads(TOKEN.read_text(encoding="utf-8"))
    scopes = sorted(granted_scopes_from_token_record(data))
    missing = sorted(set(GMAIL_SCOPES_215) - set(scopes))
    print(f"token 更新: {TOKEN.name}")
    print(f"scopes: {scopes}")
    if missing:
        print(f"不足のまま: {missing}", file=sys.stderr)
        return 1
    if not data.get("refresh_token"):
        print("警告: refresh_token がありません。再度 prompt=consent で実行してください。", file=sys.stderr)
        return 1
    print("✅ 完了。パートナー送信は以後ブラウザ同意なしで動きます。")
    print("   （GMAIL_ESTATE_TOKEN_B64 は gmail_token_sync 経由で追従。失敗時は手動 gh secret）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
