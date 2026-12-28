#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""iMessage 送信係（Mac 常駐）— Slack の［📤 iMessageで送る］で積まれた1通を Messages から送る。

2026-12-02 松野さん: iPhone の Slack でコピペせずに iMessage の返信を送りたい。
流れ（116 メール要対応のチャット返信案）:
  1. Slack カードの［📤 iMessageで送る］→ 確認ダイアログ「送信する」（= 1通ごとの了承）
  2. ダッシュボードが chat_send_jobs に queued で1件積む（宛先は名簿の phones 1件・本文は返信案）
  3. この係が数秒ごとに拾い（queued → sending）、点検してから JarvisiMessageSender.app 経由で Messages から送る
     （12/2: Python から直接 osascript だと「オートメーション」の許可が付かないため、bundle id 付きアプレットに包む）
  4. 結果を triage_items に記録し、Slack のカードを「送信しました」（失敗・取りやめはその旨）に差し替える

安全:
  - 自動の再送はしない。sending のまま止まった行は unknown にして「送れたか不明」と知らせる
  - 積まれてから IMSEND_EXPIRE_MIN 分を過ぎた行は送らない（expired）
  - 送る直前に、要対応が返信済みでないこと・宛先が名簿の番号であること・本文が積んだ時と同じことを確かめる
  - JARVIS_IMESSAGE_SEND_TEST_TO を入れると宛先をそれ（自分）に差し替える（テスト用。実在の相手には送らない）
  - --dry-run は拾う候補を表示するだけ。送らない・DB を変えない
  - 番号・本文はログに出さない

前提（Mac だけで動く）:
  - supabase の入った Python。例の ~/selenium_env/venv は置き場の名前で、Selenium もブラウザも使わない
  - 送信アプリ: launchd/build_imessage_sender_app.sh で ~/Applications/JarvisiMessageSender.app を作り、
    --ping で出る「メッセージを制御」のダイアログを［許可］する（最初の1回だけ・画面が要る）
  - Mac にログイン済みで、メッセージ app が iMessage にサインイン済みであること
  - 画面なしで動く所・動かない所と理由: scripts/imessage_sender_app/README.md

使い方（リポ直下で。先に .env.jarvis_private を source しなくても動く）:
  PY=~/selenium_env/venv/bin/python
  $PY scripts/jarvis_imessage_send_worker.py --check-config  # 設定だけ見る（ネット・アプリ起動なし。秘密は有無だけ）
  $PY scripts/jarvis_imessage_send_worker.py --dry-run       # 送信待ちの件数を見る（送らない・DB を変えない）
  $PY scripts/jarvis_imessage_send_worker.py --ping          # 送らずに許可ダイアログを出す・許可を確かめる
  $PY scripts/jarvis_imessage_send_worker.py --selftest      # 自分宛てに1通【実際に送る】（TEST_TO 必須）
  $PY scripts/jarvis_imessage_send_worker.py --once          # 1巡だけ【積まれた1通があれば実際に送る】
  $PY scripts/jarvis_imessage_send_worker.py                 # 常駐【同上】。launchd はこの形で呼ぶ
常駐の登録: launchd/install_imessage_send_worker_launchd.sh（KeepAlive）
停止: JARVIS_IMESSAGE_SEND_WORKER_DISABLE=1
終了コード: 0=成功／1=失敗・設定の誤り／2=--selftest で TEST_TO が未設定

秘密（値は画面にもログにも出さない）:
  JARVIS_SUPABASE_URL・JARVIS_SUPABASE_SERVICE_ROLE_KEY（必須）／SLACK_BOT_TOKEN（無いとカードを差し替えられない）

設定（すべて任意。見本と既定値は config/jarvis_imessage_send_worker.example.env）:
  JARVIS_IMESSAGE_SEND_TEST_TO              宛先をこれ（自分の番号かメール）に差し替える。読めない値なら送らずに止まる
  JARVIS_IMESSAGE_SENDER_APP                送信アプリの場所
  JARVIS_IMESSAGE_SEND_REQUEST_DIR          送信アプリへ渡す依頼（番号・本文）を一時的に置くフォルダ
  JARVIS_IMESSAGE_SEND_<名前>               POLL_SEC・HEARTBEAT_SEC・SEND_WAIT_SEC・PING_WAIT_SEC・STUCK_MIN・
                                            FAIL_WAIT_BASE_SEC・FAIL_WAIT_MAX_SEC（待ち時間。整数）
  秘密も設定も、環境変数（空の指定も「未設定」として優先）→ JARVIS_ENV_FILE のファイル → リポ直下の .env.jarvis_private
  → ~/git-repos/.env.jarvis_private の順に探す。設定は起動時に1回読む（常駐中に変えたら係の再起動が要る）。
  IMSEND_EXPIRE_MIN はダッシュボードの表示と同じ値でないと困るので、設定にしない。

テスト: python -m unittest scripts/tests/test_jarvis_imessage_send_worker.py（送信・osascript・ネットは全部止めてある）
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from dataclasses import dataclass, fields
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
from jarvis_personal_config import personal_value  # noqa: E402

# 待ち時間の既定。JARVIS_IMESSAGE_SEND_<名前> で変えられる（Settings）
POLL_SEC = 4
HEARTBEAT_SEC = 60
SEND_WAIT_SEC = 60
PING_WAIT_SEC = 120
STUCK_MIN = 5
FAIL_WAIT_BASE_SEC = 10
FAIL_WAIT_MAX_SEC = 300
OPEN_TIMEOUT_SEC = 30
HEARTBEAT_KEY = "imessage_send_worker_at"
IMSEND_EXPIRE_MIN = 30  # apps/jarvis-dashboard/lib/maChatDraftCopy.ts と同じ
TABLE = "chat_send_jobs"
# 送信アプリの側にも書いてある置き場（ping.result はここに固定）
SENDER_DIR = Path.home() / "Library/Application Support/jarvis-imessage-sender"
SECRET_KEYS = ("JARVIS_SUPABASE_URL", "JARVIS_SUPABASE_SERVICE_ROLE_KEY", "SLACK_BOT_TOKEN")


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def now_iso() -> str:
    return now_utc().isoformat(timespec="seconds")


def parse_ts(s: Any) -> datetime | None:
    try:
        d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def norm_phone(v: Any) -> str:
    """数字と先頭の + だけ（ダッシュボードの phonesFromChatIds と同じ）。8〜15桁でなければ空。"""
    s = str(v or "").strip()
    digits = re.sub(r"\D", "", s)
    if not 8 <= len(digits) <= 15:
        return ""
    return ("+" if s.startswith("+") else "") + digits


def e164(phone: str) -> str:
    """Messages に渡す形（日本の 0 始まりは +81）。"""
    p = norm_phone(phone)
    if not p:
        return ""
    if p.startswith("+"):
        return p
    if p.startswith("0"):
        return "+81" + p[1:]
    if p.startswith("81"):
        return "+" + p
    return p


def mask(phone: str) -> str:
    s = str(phone or "")
    return f"{'•' * min(7, len(s) - 4)}{s[-4:]}" if len(s) > 4 else s


def body_hash(body: str) -> str:
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def norm_folder(folder: Any) -> str:
    return re.sub(r"^P(?=\d)", "", str(folder or "").strip())


# ------------------------------------------------------------------ 設定


class ConfigError(ValueError):
    """設定の誤り。文には設定名だけを入れ、値は入れない。"""


def setting(key: str) -> str:
    """環境変数にあればそれ（空も「未設定」として尊重）。無ければ非公開 env から読む。"""
    if key in os.environ:
        return os.environ[key].strip()
    try:
        return personal_value(key).strip()
    except ValueError:
        raise ConfigError(f"{key} を読めません（引用符の閉じ忘れなど）") from None


def sender_app() -> Path:
    """Messages を操作する名前付きアプリ（launchd/build_imessage_sender_app.sh で作る）。"""
    v = setting("JARVIS_IMESSAGE_SENDER_APP")
    return Path(v).expanduser() if v else Path.home() / "Applications/JarvisiMessageSender.app"


def test_to() -> str:
    """自分宛てテストの宛先。電話番号か、iMessage のメールアドレス（自分の iMessage がメールだけの時）。"""
    v = setting("JARVIS_IMESSAGE_SEND_TEST_TO")
    if re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", v):
        return v.lower()
    return e164(v)


@dataclass(frozen=True)
class Settings:
    app: Path
    test_to: str = ""
    request_dir: Path | None = None  # None は SENDER_DIR/requests
    poll_sec: int = POLL_SEC
    heartbeat_sec: int = HEARTBEAT_SEC
    send_wait_sec: int = SEND_WAIT_SEC
    ping_wait_sec: int = PING_WAIT_SEC
    stuck_min: int = STUCK_MIN
    fail_wait_base_sec: int = FAIL_WAIT_BASE_SEC
    fail_wait_max_sec: int = FAIL_WAIT_MAX_SEC


def load_settings() -> Settings:
    got: dict[str, Any] = {"app": sender_app(), "test_to": test_to()}
    # 差し替えたつもりの宛先が読めない時に、実在の相手へ送らない
    if setting("JARVIS_IMESSAGE_SEND_TEST_TO") and not got["test_to"]:
        raise ConfigError("JARVIS_IMESSAGE_SEND_TEST_TO が電話番号でもメールアドレスでもありません")
    raw_dir = setting("JARVIS_IMESSAGE_SEND_REQUEST_DIR")
    if raw_dir:
        d = Path(raw_dir).expanduser()
        if not d.is_absolute():
            raise ConfigError("JARVIS_IMESSAGE_SEND_REQUEST_DIR は絶対パスで指定してください")
        got["request_dir"] = d
    for name in (f.name for f in fields(Settings) if f.name.endswith(("_sec", "_min"))):
        key = f"JARVIS_IMESSAGE_SEND_{name.upper()}"
        raw = setting(key)
        if not raw:
            continue
        # アプリに渡す期限は send_wait_sec の5秒前なので、短すぎる値は通さない
        minimum = 10 if name == "send_wait_sec" else 1
        if not re.fullmatch(r"[0-9]{1,5}", raw) or int(raw) < minimum:
            raise ConfigError(f"{key} は {minimum} 以上 99999 以下の整数で指定してください")
        got[name] = int(raw)
    s = Settings(**got)
    if s.stuck_min * 60 <= s.send_wait_sec + OPEN_TIMEOUT_SEC:
        raise ConfigError("JARVIS_IMESSAGE_SEND_STUCK_MIN が短すぎます（送信を待っている間に「不明」になります）")
    return s


def config_report(s: Settings) -> dict[str, Any]:
    """--check-config の出力。秘密と宛先は有無だけ。"""
    return {
        **{k: "設定あり" if setting(k) else "未設定" for k in SECRET_KEYS},
        "test_to": "設定あり（自分宛てに差し替え）" if s.test_to else "未設定（名簿の相手に送る）",
        "disabled": setting("JARVIS_IMESSAGE_SEND_WORKER_DISABLE") == "1",
        "app": str(s.app),
        "app_exists": s.app.exists(),
        "request_dir": str(s.request_dir or SENDER_DIR / "requests"),
        **{f.name: getattr(s, f.name) for f in fields(s) if f.name.endswith(("_sec", "_min"))},
    }


# ------------------------------------------------------------------ Supabase


def client() -> Any:
    url = setting("JARVIS_SUPABASE_URL")
    key = setting("JARVIS_SUPABASE_SERVICE_ROLE_KEY")
    if not url or not key:
        raise SystemExit("JARVIS_SUPABASE_* 未設定")
    from supabase import create_client

    return create_client(url, key)


def party_phones(sb: Any, folder: Any) -> list[str]:
    f = norm_folder(folder)
    if not f:
        return []
    rows = sb.table("comm_parties").select("chat_ids").in_("partner_folder", [f, f"P{f}"]).execute().data or []
    out: list[str] = []
    for r in rows:
        ids = r.get("chat_ids") if isinstance(r.get("chat_ids"), dict) else {}
        raw = ids.get("phones")
        for v in raw if isinstance(raw, list) else ([raw] if raw else []):
            p = norm_phone(v)
            if p and p not in out:
                out.append(p)
    return out


def fetch_triage(sb: Any, tid: str) -> dict[str, Any] | None:
    rows = (
        sb.table("triage_items")
        .select("id,status,partner,from_email,channel,folder,draft_text,payload")
        .eq("id", tid)
        .limit(1)
        .execute()
        .data
        or []
    )
    return rows[0] if rows else None


def set_job(sb: Any, jid: str, **fields: Any) -> None:
    sb.table(TABLE).update(fields).eq("id", jid).execute()


def claim(sb: Any) -> dict[str, Any] | None:
    rows = sb.table(TABLE).select("*").eq("status", "queued").order("created_at").limit(1).execute().data or []
    if not rows:
        return None
    row = rows[0]
    got = (
        sb.table(TABLE)
        .update({"status": "sending", "claimed_at": now_iso()})
        .eq("id", row["id"])
        .eq("status", "queued")
        .execute()
        .data
    )
    return row if got else None


def heartbeat(sb: Any) -> None:
    ts = now_iso()
    sb.table("sync_meta").upsert({"key": HEARTBEAT_KEY, "value": ts, "updated_at": ts}, on_conflict="key").execute()


# ------------------------------------------------------------------ Slack


def slack_api(method: str, body: dict[str, Any]) -> dict[str, Any]:
    try:
        token = setting("SLACK_BOT_TOKEN")
    except ConfigError:  # 送った後の記録を、カードの都合で止めない
        token = ""
    if not token:
        return {"ok": False, "error": "no SLACK_BOT_TOKEN"}
    req = urllib.request.Request(
        f"https://slack.com/api/{method}",
        data=json.dumps(body).encode("utf-8"),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=utf-8"},
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"{type(e).__name__}"}


def _quote(body: str, n: int = 600) -> str:
    return ">" + body.strip()[:n].replace("\n", "\n>")


def retry_actions(tid: str) -> dict[str, Any]:
    """失敗・取りやめのカードに戻すボタン（action_id/value はダッシュボードの MA_ACTION_IDS と同じ）。"""
    return {
        "type": "actions",
        "elements": [
            {"type": "button", "text": {"type": "plain_text", "text": "作り直す", "emoji": True},
             "action_id": "mail_action_chatdraft", "value": f"ma:chatdraft:{tid}"},
            {"type": "button", "text": {"type": "plain_text", "text": "返信済みにする", "emoji": True},
             "action_id": "mail_action_done", "value": f"ma:done:{tid}"},
            {"type": "button", "text": {"type": "plain_text", "text": "見送り", "emoji": True}, "style": "danger",
             "action_id": "mail_action_skip", "value": f"ma:skip:{tid}"},
        ],
    }


def result_blocks(kind: str, *, tid: str, who: str, handle: str, body: str, detail: str = "", test: bool = False) -> list[dict[str, Any]]:
    tag = "（テスト: 自分宛て）" if test else ""
    if kind == "sent":
        head = f"✅ *iMessage を送信しました*{tag}（{who[:40]}・{mask(handle)}）"
        return [
            {"type": "section", "text": {"type": "mrkdwn", "text": f"{head}\n{_quote(body)}"[:2900]}},
            {"type": "context", "elements": [{"type": "mrkdwn", "text": "Mac のメッセージから送りました。やり取り.md と台帳には次の取り込みで入ります。"}]},
        ]
    heads = {
        "failed": f"❌ *iMessage を送れませんでした*（{who[:40]}）: {detail[:200]}",
        "expired": f"⌛ *iMessage は送っていません*（{who[:40]}）: 送信待ちが {IMSEND_EXPIRE_MIN} 分たっても Mac で拾われませんでした。",
        "unknown": f"⚠️ *送れたか不明です*（{who[:40]}）: 送信の途中で止まりました。メッセージ app で送れているか確かめてください（自動で送り直しはしません）。",
        "cancelled": f"⏹ *iMessage は送っていません*（{who[:40]}）: {detail[:200]}",
    }
    return [
        {"type": "section", "text": {"type": "mrkdwn", "text": f"{heads.get(kind, kind)}\n{_quote(body, 300)}"[:2900]}},
        retry_actions(tid),
    ]


def update_card(job: dict[str, Any], blocks: list[dict[str, Any]], text: str) -> bool:
    ch, ts = str(job.get("slack_channel") or ""), str(job.get("slack_ts") or "")
    if not ch or not ts:
        return False
    return bool(slack_api("chat.update", {"channel": ch, "ts": ts, "text": text, "blocks": blocks}).get("ok"))


# ------------------------------------------------------------------ 送信


class SendUnknown(Exception):
    """送れたか分からない（osascript が時間切れ等）。送り直さず人が確かめる。"""


def _wait_file(p: Path, sec: float) -> str | None:
    end = time.time() + sec
    while time.time() < end:
        if p.exists():
            time.sleep(0.2)  # 書き終わりを待つ
            return p.read_text(encoding="utf-8").strip()
        time.sleep(0.5)
    return None


def send_imessage(handle: str, body: str, settings: Settings | None = None) -> tuple[bool, str]:
    """JarvisiMessageSender.app に依頼dirを渡して1通送る（12/2: Python から直接 osascript だと許可が付かない）。"""
    cfg = settings or load_settings()
    app, wait = cfg.app, cfg.send_wait_sec
    if not app.exists():
        return False, f"送信アプリが未導入です（launchd/build_imessage_sender_app.sh を実行: {app.name}）"
    req_root = cfg.request_dir or SENDER_DIR / "requests"
    req_root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if cfg.request_dir is None:  # 指定されたフォルダの権限は変えない（依頼ごとの job-* は mkdtemp が 700 で作る）
        os.chmod(SENDER_DIR, 0o700)
        os.chmod(req_root, 0o700)
    d = Path(tempfile.mkdtemp(prefix="job-", dir=req_root))
    try:
        # アプリは deadline を過ぎていたら送らない（こちらが諦めた後に許可が押されても送らない）
        for name, val in (("handle", handle), ("body", body), ("deadline", str(int(time.time()) + wait - 5))):
            f = d / name
            f.write_text(val, encoding="utf-8")
            os.chmod(f, 0o600)
        r = subprocess.run(["open", "-g", "-a", str(app), str(d)], capture_output=True, text=True, timeout=OPEN_TIMEOUT_SEC)
        if r.returncode != 0:
            return False, (r.stderr or r.stdout or "").strip()[:300] or f"open rc={r.returncode}"
        res = _wait_file(d / "result", wait)
    finally:
        shutil.rmtree(d, ignore_errors=True)  # 依頼を取り下げる（アプリは handle が無ければ送らない）
    if res is None:
        raise SendUnknown(f"送信アプリが {wait} 秒で終わりませんでした（Messages の操作許可の確認待ちの可能性）")
    if res == "ok":
        return True, ""
    return False, res.replace(handle, mask(handle))[:300]


def ping_sender(settings: Settings | None = None) -> tuple[bool, str]:
    """送らずに、アプリから Messages に1回話しかける（初回は許可ダイアログが出る）。"""
    cfg = settings or load_settings()
    app = cfg.app
    if not app.exists():
        return False, f"送信アプリが未導入です（launchd/build_imessage_sender_app.sh を実行: {app}）"
    SENDER_DIR.mkdir(parents=True, exist_ok=True)
    out = SENDER_DIR / "ping.result"
    out.unlink(missing_ok=True)
    r = subprocess.run(["open", "-g", "-a", str(app)], capture_output=True, text=True, timeout=OPEN_TIMEOUT_SEC)
    if r.returncode != 0:
        return False, (r.stderr or r.stdout or "").strip()[:300]
    res = _wait_file(out, cfg.ping_wait_sec)
    if res is None:
        return False, f"{cfg.ping_wait_sec} 秒待っても返事がありません（許可ダイアログが出ていれば［許可］を押してから --ping をもう一度）"
    return res.startswith("ok"), res


def check_job(sb: Any, job: dict[str, Any]) -> tuple[str, str, dict[str, Any] | None]:
    """送ってよいか。('ok'|'cancelled'|'failed', 理由, triage 行)。"""
    body = str(job.get("body") or "")
    if not body.strip():
        return "failed", "本文が空です", None
    if body_hash(body) != str(job.get("body_hash") or ""):
        return "failed", "本文が積んだ時と違います", None
    row = fetch_triage(sb, str(job.get("triage_id") or ""))
    if not row:
        return "failed", "要対応が見つかりません", None
    if str(row.get("status") or "") == "sent":
        return "cancelled", "もう返信済みになっていたので送っていません", row
    phones = party_phones(sb, row.get("folder"))
    if norm_phone(job.get("to_handle")) not in phones:
        return "failed", "宛先が名簿（連絡先一覧の phones）の番号と合いません", row
    return "ok", "", row


def record_sent(sb: Any, job: dict[str, Any], row: dict[str, Any], *, test: bool) -> None:
    now = now_iso()
    payload = dict(row.get("payload") or {}) if isinstance(row.get("payload"), dict) else {}
    old_msg = payload.pop("chat_draft_msg", None)
    payload["sent_at"] = now
    payload["sent_to"] = f"iMessage {mask(norm_phone(job.get('to_handle')))}" + ("（テスト: 自分宛て）" if test else "")
    payload["imessage_send_job_id"] = job.get("id")
    payload["slack_ma_action"] = {
        "action": "reply",
        "at": now,
        "source": "slack_imsend",
        "channel": "imessage",
        "requested_by": job.get("requested_by") or None,
    }
    payload.pop("last_send_error", None)
    if not test:
        sb.table("triage_items").update(
            {"status": "sent", "draft_text": job.get("body"), "payload": payload, "updated_at": now}
        ).eq("id", row["id"]).execute()
        if isinstance(old_msg, dict) and old_msg.get("channel") and old_msg.get("ts"):
            slack_api("chat.delete", {"channel": old_msg["channel"], "ts": old_msg["ts"]})


def process_job(
    sb: Any,
    job: dict[str, Any],
    *,
    sender: Callable[[str, str], tuple[bool, str]] | None = None,
    now: datetime | None = None,
    settings: Settings | None = None,
) -> str:
    """1件を処理して結果の状態を返す（sent/failed/expired/cancelled/unknown）。"""
    cfg = settings or load_settings()
    jid = str(job["id"])
    tid = str(job.get("triage_id") or "")
    body = str(job.get("body") or "")
    created = parse_ts(job.get("created_at"))
    now = now or now_utc()
    if created and now - created > timedelta(minutes=IMSEND_EXPIRE_MIN):
        set_job(sb, jid, status="expired", finished_at=now_iso(), error="expired before send")
        row = fetch_triage(sb, tid)
        who = str((row or {}).get("partner") or "相手")
        update_card(job, result_blocks("expired", tid=tid, who=who, handle="", body=body), "iMessage は送っていません")
        return "expired"
    state, why, row = check_job(sb, job)
    who = str((row or {}).get("partner") or (row or {}).get("from_email") or "相手")
    if state != "ok":
        set_job(sb, jid, status=state, finished_at=now_iso(), error=why)
        update_card(job, result_blocks(state, tid=tid, who=who, handle="", body=body, detail=why), f"iMessage: {why}")
        return state
    tt = cfg.test_to
    handle = tt or e164(str(job.get("to_handle") or ""))
    try:
        ok, err = sender(handle, body) if sender else send_imessage(handle, body, cfg)
    except SendUnknown as e:
        set_job(sb, jid, status="unknown", finished_at=now_iso(), error=str(e)[:300])
        update_card(job, result_blocks("unknown", tid=tid, who=who, handle=handle, body=body), "送れたか不明です")
        return "unknown"
    if not ok:
        set_job(sb, jid, status="failed", finished_at=now_iso(), error=err)
        update_card(job, result_blocks("failed", tid=tid, who=who, handle=handle, body=body, detail=err), "iMessage を送れませんでした")
        return "failed"
    # テスト（自分宛て）は要対応を返信済みにせず、本番の送信を止めないよう cancelled で残す
    set_job(sb, jid, status=("cancelled" if tt else "sent"), finished_at=now_iso(), error=("test_to: 自分宛てに送信" if tt else None))
    assert row is not None
    record_sent(sb, job, row, test=bool(tt))
    update_card(
        job,
        result_blocks("sent", tid=tid, who=who, handle=handle, body=body, test=bool(tt)),
        f"✅ iMessage を送信しました（{who}）",
    )
    return "sent"


def sweep_stuck(sb: Any, now: datetime | None = None, stuck_min: int = STUCK_MIN) -> int:
    """sending のまま stuck_min 分を過ぎた行を unknown に（自動で送り直さない）。"""
    cut = ((now or now_utc()) - timedelta(minutes=stuck_min)).isoformat()
    rows = sb.table(TABLE).select("*").eq("status", "sending").lt("claimed_at", cut).execute().data or []
    for job in rows:
        set_job(sb, str(job["id"]), status="unknown", finished_at=now_iso(), error="stuck in sending")
        row = fetch_triage(sb, str(job.get("triage_id") or ""))
        who = str((row or {}).get("partner") or "相手")
        update_card(job, result_blocks("unknown", tid=str(job.get("triage_id") or ""), who=who, handle="", body=str(job.get("body") or "")), "送れたか不明です")
    return len(rows)


def fail_wait_sec(streak: int, base: int = FAIL_WAIT_BASE_SEC, longest: int = FAIL_WAIT_MAX_SEC) -> float:
    n = max(1, streak) - 1
    return float(min(longest, base * (2 ** min(n, 10))))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true", help="1 巡だけ")
    ap.add_argument("--dry-run", action="store_true", help="送信待ちの件数を表示するだけ（送らない・DB を変えない）")
    ap.add_argument("--selftest", action="store_true", help="JARVIS_IMESSAGE_SEND_TEST_TO（自分）に1通だけ送る")
    ap.add_argument("--ping", action="store_true", help="送らずに送信アプリから Messages に1回話しかける（許可ダイアログを出す）")
    ap.add_argument("--check-config", action="store_true", help="設定だけ見る（ネット・アプリ起動なし。秘密は有無だけ）")
    args = ap.parse_args(argv)
    try:
        return run(args)
    except ConfigError as e:
        raise SystemExit(f"設定の誤り: {e}") from None


def run(args: argparse.Namespace) -> int:
    if args.check_config:
        print(json.dumps(config_report(load_settings()), ensure_ascii=False, indent=2))
        return 0
    if args.ping:
        ok, msg = ping_sender(load_settings())
        print(f"ping: {'ok' if ok else 'NG'} {msg}")
        return 0 if ok else 1
    if setting("JARVIS_IMESSAGE_SEND_WORKER_DISABLE") == "1":
        print("# imessage_send_worker disabled")
        return 0
    cfg = load_settings()
    if args.selftest:
        to = cfg.test_to
        if not to:
            print("JARVIS_IMESSAGE_SEND_TEST_TO（自分の番号）が未設定なので送りません", file=sys.stderr)
            return 2
        try:
            ok, err = send_imessage(to, f"Jarvis iMessage 送信係のテストです（{datetime.now().strftime('%Y-%m-%d %H:%M')}）", cfg)
        except SendUnknown as e:
            ok, err = False, str(e)
        print(f"selftest to {mask(to)}: {'ok' if ok else 'NG ' + err}")
        return 0 if ok else 1
    sb = client()
    if args.dry_run:
        rows = sb.table(TABLE).select("id,triage_id,created_at,status").in_("status", ["queued", "sending"]).order("created_at").limit(20).execute().data or []
        print(f"# queued/sending {len(rows)}: {[(r['status'], r['created_at']) for r in rows]}")
        print(f"# test_to={'set ' + mask(cfg.test_to) if cfg.test_to else 'unset'}")
        return 0
    last_hb = 0.0
    last_sw = 0.0
    fail_streak = 0
    while True:
        now = time.time()
        try:
            if now - last_hb >= cfg.heartbeat_sec:
                heartbeat(sb)
                last_hb = now
            if now - last_sw >= 60:
                sweep_stuck(sb, stuck_min=cfg.stuck_min)
                last_sw = now
            job = claim(sb)
            fail_streak = 0
            if job:
                print(f"{now_iso()} job {job['id']}: {process_job(sb, job, settings=cfg)}", flush=True)
                continue
        except Exception as e:  # noqa: BLE001
            fail_streak += 1
            wait = fail_wait_sec(fail_streak, cfg.fail_wait_base_sec, cfg.fail_wait_max_sec)
            print(f"{now_iso()} worker error (streak={fail_streak}, wait={wait:.0f}s): {type(e).__name__}: {str(e)[:200]}", flush=True)
            if args.once:
                return 1
            time.sleep(wait)
            continue
        if args.once:
            return 0
        time.sleep(cfg.poll_sec)


if __name__ == "__main__":
    raise SystemExit(main())
