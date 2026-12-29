#!/usr/bin/env python3
"""Gmail・カレンダーの OAuth token の許可（スコープ）と refresh の有無を一覧し、再認証が要る物を示す。

何をする物か:
  token ファイルの記録を読み、足りない許可と、直すためのコマンドを表示する。再認証そのものはしない。
  メールの読取・送信・変更はしない。AI は呼ばない。
  Google へつなぐのは、記録の許可が足りず refresh_token がある時の自己修復だけ（下の「書き込み」を参照）。
  記録を見る点検なので、Google 側で失効した token は、記録の許可が足りていれば OK と出る。

見る token:
  215 のマニュアルフォルダの token_*.json・token.json と、mail_automation/token_estate.json。
  場所は、このスクリプトのあるリポの中で決まる（どこで起動しても同じ）。無いファイルは「なし」と出すだけで NG にしない。

引数（どれも省略可）:
  --mark-prompted  促した日時を状態ファイルに記録する（朝オープン・パートナー確認の相乗り用）
  --quiet-ok       問題が無い時は何も出さない
  --force          停止の設定と、下の「出し過ぎ防止」を無視して出す
  --json           結果を JSON で出す（315 の点検が使う。出し過ぎ防止は効かない）
  出し過ぎ防止: --mark-prompted で記録した前回と同じ結果なら、NG は 6 時間・OK は 24 時間、表示を省く（終了コードは同じ）

設定（どれも任意。環境変数 → .env.jarvis_private の順。名前の一覧は config/personal.example.env）:
  別の personal.env に実値を置く時は JARVIS_ENV_FILE で指定する（非公開の場所に置く）。
  表示する再認証コマンドの中身にだけ使う。未設定でも点検はできる。
  GMAIL_ADMIN_EMAIL     カレンダー再認証の --login-hint（無ければ --login-hint を付けない）
  YORITOORI_BASE_PATH   パートナー相談フォルダ（無ければ JARVIS_ONEDRIVE_ROOT の下、それも無ければホームの OneDrive の下）
  JARVIS_PYTHON_MAC     再認証に使う Python（無ければホーム直下の selenium_env）
  次の 2 つは環境変数だけを見る:
  JARVIS_GMAIL_TOKEN_HEALTH_DISABLE=1  点検を止める（状態ファイルの "disabled": true でも止まる）
  JARVIS_GMAIL_TOKEN_SELF_HEAL=0       自己修復を止める（Google へつながず、token も書き換えない）

書き込み:
  .jarvis_state/gmail_token_health.json  点検日時・促した日時・直近 7 日の NG（毎回）
  token ファイル                          自己修復が通った時だけ。Google 側の許可が全部生きている時に記録を戻す
  token の中身は表示しない。token も状態ファイルも公開リポに入れない。

終了コード:
  0 問題なし・停止中／1 再認証が要る物がある／2 引数の誤り

画面（ブラウザ）:
  使わない。launchd・SSH からも動く（起動例の selenium_env は共用の Python 環境の名前で、Selenium は使わない）。
  表示されるコマンドの方は、Google の同意を本人が画面で押す必要があり、画面なしにはできない。

起動例:
  cd ~/git-repos
  ~/selenium_env/venv/bin/python scripts/jarvis_gmail_token_health.py
  ~/selenium_env/venv/bin/python scripts/jarvis_gmail_token_health.py --quiet-ok --mark-prompted
  JARVIS_GMAIL_TOKEN_SELF_HEAL=0 ~/selenium_env/venv/bin/python scripts/jarvis_gmail_token_health.py --force

呼び出し元: 朝オープン（jarvis_morning_mac_refresh.py）・315 の点検（jarvis_ops_health_315.py）・パートナー確認の前半
テスト: scripts/tests/test_jarvis_gmail_token_health.py（ネット・画面・本物の token なし）
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
MANUAL = REPO / "215_kamiooya/C1_cursor/1b_Cursorマニュアル"
STATE_PATH = REPO / ".jarvis_state" / "gmail_token_health.json"
JST = timezone(timedelta(hours=9))

sys.path.insert(0, str(MANUAL))
sys.path.insert(0, str(REPO / "scripts"))

from gmail_api_scopes import (  # noqa: E402
    GMAIL_SCOPES_215,
    granted_scopes_from_token_record,
    heal_token_scopes_via_refresh,
    token_satisfies_215_scopes,
    token_satisfies_read_modify_scopes,
)
from jarvis_personal_config import personal_value  # noqa: E402

TOKENS = (
    ("admin", "token_livingsupport.json"),
    ("estate", "token_estate.json"),
    ("m19m", "token_m19m.json"),
    ("jarvis", "token_jarvis.json"),
    ("m19m_legacy", "token.json"),
    ("calendar", "token_calendar.json"),
)

# 1b 以外に置いてある Gmail token（label, 絶対パス）。
# mail_automation/token_estate.json は estate の送信に使う別の鍵（2026-12-23 に送信専用へ縮んだ）。
MAIL_AUTOMATION_ESTATE = REPO / "215_kamiooya/C1_cursor/mail_automation/token_estate.json"
EXTRA_TOKENS = (("estate_mail_automation", MAIL_AUTOMATION_ESTATE),)


def _token_entries() -> list[tuple[str, Path]]:
    return [(label, MANUAL / name) for label, name in TOKENS] + list(EXTRA_TOKENS)


PARTNERS_REL = Path("215_神・大家さん倶楽部/C2_ルーティン作業/26_パートナー社への相談")


def _path_setting(key: str) -> Path | None:
    raw = personal_value(key).strip()
    return Path(os.path.expandvars(raw)).expanduser() if raw else None


def _shell_path(path: Path) -> str:
    """端末に貼れる形のパス。ホームは ~ か $HOME に縮め、記号や空白があれば引用符で囲む。"""
    try:
        head, rest = "~/", path.relative_to(Path.home()).as_posix()
    except ValueError:
        head, rest = "", path.as_posix()
    if re.fullmatch(r"[\w./-]+", rest):
        return head + rest
    return '"' + head.replace("~", "$HOME") + re.sub(r'([\\"$`])', r"\\\1", rest) + '"'


def _partners_dir() -> Path:
    base = _path_setting("YORITOORI_BASE_PATH")
    if base:
        return base
    onedrive = _path_setting("JARVIS_ONEDRIVE_ROOT") or Path.home() / "Library/CloudStorage/OneDrive-個人用"
    return onedrive / PARTNERS_REL


def _manual_command(script: str) -> str:
    python = _path_setting("JARVIS_PYTHON_MAC") or Path.home() / "selenium_env/venv/bin/python"
    return f"{_shell_path(python)} {script}"


def reauth_command(token: str) -> str:
    return (
        f"cd {_shell_path(MANUAL)} && "
        f"export YORITOORI_BASE_PATH={_shell_path(_partners_dir())} && "
        f"export GMAIL_TOKEN_PATHS={token} && "
        + _manual_command("gmail_to_yoritoori.py --include-read")
    )


def reauth_estate_send_command() -> str:
    return f"cd {_shell_path(MANUAL)} && " + _manual_command("reauth_estate_gmail_send.py")


def calendar_reauth_hint() -> str:
    email = personal_value("GMAIL_ADMIN_EMAIL").strip()
    return "google_calendar_create.py --auth-console" + (f" --login-hint {shlex.quote(email)}" if email else "")


# 促しすぎ防止（重大 NG は短め）
PROMPT_COOLDOWN_HOURS_OK = 24
PROMPT_COOLDOWN_HOURS_NG = 6


def _truthy(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


def _now() -> datetime:
    return datetime.now(JST)


def _load_state() -> dict:
    if not STATE_PATH.is_file():
        return {
            "disabled": False,
            "last_checked_at": None,
            "last_prompted_at": None,
            "last_issues": [],
            "ng_events": [],
        }
    try:
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {"disabled": False}


def _save_state(data: dict) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _parse_iso(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=JST)
        return dt.astimezone(JST)
    except Exception:
        return None


def try_self_heal(path: Path, record: dict) -> bool:
    """記録上のスコープが足りないとき、Google 側の実際の許可を確かめて記録を直す。

    2026-11-10: 狭いスコープでの保存で scopes 記録だけが readonly に落ち、実際は送信の
    許可が生きているのに「要再同意」と出続けていた。refresh_token で全スコープを要求して
    通れば、scopes 記録をフルに戻す（ブラウザ・再同意なし）。通らなければ何もしない。
    停止: JARVIS_GMAIL_TOKEN_SELF_HEAL=0
    """
    if os.environ.get("JARVIS_GMAIL_TOKEN_SELF_HEAL", "").strip() == "0":
        return False
    ok = heal_token_scopes_via_refresh(path, record)
    if not ok and record.get("refresh_token"):
        print(f"# self-heal 不可 {path.name}（本当の再同意が要る）", file=sys.stderr)
    return ok


def collect_health() -> tuple[list[str], list[str], bool]:
    """Returns (lines, issues, estate_send_missing)."""
    lines: list[str] = ["📎 Gmail token ヘルス"]
    issues: list[str] = []
    estate_send_missing = False

    for label, path in _token_entries():
        name = path.name if path.parent == MANUAL else str(path.relative_to(REPO))
        if not path.is_file():
            lines.append(f"- {label} ({name}): なし")
            continue
        try:
            d = json.loads(path.read_text(encoding="utf-8"))
        except Exception as e:
            lines.append(f"- {label}: 読取失敗 ({e})")
            issues.append(label)
            continue
        granted = sorted(granted_scopes_from_token_record(d))
        refresh = bool(d.get("refresh_token"))
        if label == "calendar":
            ok = "https://www.googleapis.com/auth/calendar.events" in granted
            status = "OK" if ok else "要再認証"
            lines.append(
                f"- {label} ({name}): {status} · refresh={'あり' if refresh else 'なし'}"
            )
            if not ok:
                issues.append(label)
                lines.append(f"    再認証: {calendar_reauth_hint()}")
            continue
        full = token_satisfies_215_scopes(d)
        if not full and refresh and try_self_heal(path, d):
            d = json.loads(path.read_text(encoding="utf-8"))
            granted = sorted(granted_scopes_from_token_record(d))
            full = token_satisfies_215_scopes(d)
            lines.append(f"- {label} ({name}): 記録のスコープを自動で直しました（Google 側の許可は有効・再同意なし）")
        read_mod = token_satisfies_read_modify_scopes(d)
        status = (
            "OK"
            if full
            else (
                "read/modifyのみ（取込可・送信は要再同意）"
                if read_mod
                else "要再認証"
            )
        )
        lines.append(
            f"- {label} ({name}): {status} · refresh={'あり' if refresh else 'なし'} · scopes={len(granted)}"
        )
        missing = set(GMAIL_SCOPES_215) - set(granted)
        if missing:
            for m in sorted(missing):
                lines.append(f"    不足: {m.split('/')[-1]}")
            if label == "estate" and not full:
                estate_send_missing = True
                issues.append("estate_send")
                lines.append(
                    "    ※取込は readonly でも可。パートナー送信にはフルスコープ再同意が必要。"
                )
                lines.append(f"    → {reauth_estate_send_command()}")
            elif not full:
                issues.append(label)
        if not refresh:
            issues.append(label)

    if issues:
        lines.append("")
        lines.append("⚠️ 再認証（ブラウザで対象アカウントを選んで許可）:")
        for label, name in TOKENS:
            if label in issues and (MANUAL / name).is_file():
                lines.append(reauth_command(name))
        for label, path in EXTRA_TOKENS:
            if label in issues and path.is_file():
                lines.append(f"{reauth_estate_send_command()} --token {_shell_path(path)}")
        if estate_send_missing or "estate_send" in issues:
            lines.append("")
            lines.append("⚠️ estate 送信用（readonly+modify+send を一度に付与）:")
            lines.append(reauth_estate_send_command())
            lines.append(
                "   ※必ず reauth_estate_gmail_send.py（取込の狭い再同意では send が戻らない）"
            )
        lines.append("")
        lines.append(
            "ヒント: GCP OAuth は本番公開済みなら7日切れは起きにくい。"
            " 取込は token に付いている最小スコープで動く（readonly 単独でもブラウザ不要）。"
            " 送信はフルスコープ必須。保存時は既存 gmail.send を落とさない。"
        )
    else:
        lines.append("")
        lines.append("判定: 取込・送信に必要な token は OK")

    return lines, issues, estate_send_missing


def _should_suppress(state: dict, issues: list[str], *, force: bool) -> bool:
    if force:
        return False
    last = _parse_iso(state.get("last_prompted_at"))
    if not last:
        return False
    hours = PROMPT_COOLDOWN_HOURS_NG if issues else PROMPT_COOLDOWN_HOURS_OK
    return (_now() - last) < timedelta(hours=hours) and list(
        state.get("last_issues") or []
    ) == list(issues)


def _record_ng_event(state: dict, issues: list[str]) -> None:
    """社員化判断用に NG 履歴を残す（7日窓）。"""
    if not issues:
        return
    events = list(state.get("ng_events") or [])
    events.append(
        {
            "at": _now().isoformat(timespec="seconds"),
            "issues": list(issues),
        }
    )
    cutoff = _now() - timedelta(days=7)
    kept = []
    for ev in events:
        at = _parse_iso(ev.get("at") if isinstance(ev, dict) else None)
        if at and at >= cutoff:
            kept.append(ev)
    state["ng_events"] = kept[-20:]
    state["ng_count_7d"] = len(kept)


def main() -> int:
    ap = argparse.ArgumentParser(description="Gmail token ヘルスチェック")
    ap.add_argument(
        "--mark-prompted",
        action="store_true",
        help="促し日時を state に記録（朝・パートナー確認相乗り）",
    )
    ap.add_argument(
        "--quiet-ok",
        action="store_true",
        help="問題なしのとき出力しない（パートナー確認向け）",
    )
    ap.add_argument(
        "--force",
        action="store_true",
        help="cooldown / disable を無視して出力",
    )
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    if _truthy("JARVIS_GMAIL_TOKEN_HEALTH_DISABLE") and not args.force:
        if args.json:
            print(json.dumps({"disabled": True, "issues": []}, ensure_ascii=False))
        return 0

    state = _load_state()
    if state.get("disabled") and not args.force:
        if args.json:
            print(json.dumps({"disabled": True, "issues": []}, ensure_ascii=False))
        return 0

    lines, issues, estate_send_missing = collect_health()
    state["last_checked_at"] = _now().isoformat(timespec="seconds")
    _record_ng_event(state, issues)

    if args.json:
        print(
            json.dumps(
                {
                    "issues": issues,
                    "estate_send_missing": estate_send_missing,
                    "ng_count_7d": state.get("ng_count_7d", 0),
                    "lines": lines,
                },
                ensure_ascii=False,
            )
        )
        if args.mark_prompted:
            state["last_prompted_at"] = _now().isoformat(timespec="seconds")
            state["last_issues"] = list(issues)
            _save_state(state)
        else:
            _save_state(state)
        return 1 if issues else 0

    if _should_suppress(state, issues, force=args.force):
        _save_state(state)
        return 1 if issues else 0

    if args.quiet_ok and not issues:
        if args.mark_prompted:
            state["last_prompted_at"] = _now().isoformat(timespec="seconds")
            state["last_issues"] = []
            _save_state(state)
        else:
            _save_state(state)
        return 0

    print("\n".join(lines))
    if args.mark_prompted:
        state["last_prompted_at"] = _now().isoformat(timespec="seconds")
        state["last_issues"] = list(issues)
    _save_state(state)
    return 1 if issues else 0


if __name__ == "__main__":
    raise SystemExit(main())
