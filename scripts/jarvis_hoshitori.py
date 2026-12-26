#!/usr/bin/env python3
"""星取表（アイテム607）の出来事を残す書き口。kurashift_re_deal_events に足す。
物件の行を直すのは --fix-row（問合せまわり）と owner-said --pass（見送り）を付けた時だけ。

画面は Jarvis ダッシュボードの /hoshitori。ここに残した出来事から○×を毎回組み立てる（表は持たない）。

使う前に:
  cd ~/git-repos && set -a && . ./.env.jarvis_private && set +a
  （consult-receipts / consult-receipt は Gmail を読むので ~/selenium_env/venv/bin/python で動かす）

共通: --deal（物件idの先頭8文字以上）・--at "2026-01-02 10:30"（JST）・--by（記録した人）・--basis（根拠。必須）
      --url（根拠のメール・スレッドの場所）・--dry-run（書かずに中身を出す）

  consult-sent   運営へ購入相談を送った（unei_consult_sent） [--via WeStudy など送った場所]
                 WeStudy の相談ボタンは os7 のフォーム。控えは estate に届く受付メールで、WeStudy 側には残らない
  consult-receipts 受付メールの一覧（estate の Gmail を読むだけ）。未記録の物がわかる
  consult-receipt  受付メール1通を物件に結ぶ（ops_consult_form_submitted） --deal --message <メールid> --by
  consult-reply  運営の回答（unei_reply）           --summary 要点  [--verdict 内見推奨/見送り…]
  viewing-done   内見をした（viewing_done）         [--photos 写真の置き場]
  offer-made     指値・買付を出した（offer_made）   --amount-man 250  （--basis に了承の根拠）
  owner-said     松野さんの一言（owner_said）       --words 言葉そのまま [--step 段 --mark ok|partial|ng|none]
                                                   [--next 次の一手 --owner 担当 --due 2026-01-09]
                                                   [--pass 松野さんが見送ると決めた: 物件の行も見送りにして進行中から外す]
  consult-none   購入相談を送っていないと確かめた
  deskcheck      机上の確認（5項目）  --item land=ok --item road=partial:道路の種別が未確認 …
                 項目: land 土地値 / hazard 災害の区域 / rent 家賃と利回り / repair 修繕の見込み / road 接道と再建築
  inquiry-sent   資料請求を送った  [--fix-row 物件の行の送信日が空なら入れ、段階を返事の有無に合わせる]
  inquiry-reply  返事を受けた      [--missing 接道 …（足りない物。あれば△）]
                 [--fix-row 物件の行が返事待ち（または空）なら inquiry_status だけ has_reply にする]
  list           その物件の出来事を見る
  import-log     物件フォルダの events_log.md をまとめて移す（既定は試し読み。書くのは --apply）

段の名前（--step）: inquiry reply desk consult answer viewing repair offer loan close
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from jarvis_deal_stage import FORWARD, StageError, _rest, set_stage  # noqa: E402

JST = timezone(timedelta(hours=9))
TABLE = "kurashift_re_deal_events"
DESK_KEYS = ("land", "hazard", "rent", "repair", "road")
DESK_STATES = ("ok", "partial", "ng", "unknown")
STEPS = ("inquiry", "reply", "desk", "consult", "answer", "viewing", "repair", "offer", "loan", "close")
MARKS = ("ok", "partial", "ng", "none")


# ---------------------------------------------------------------- 純関数


def parse_at(text: str) -> tuple[str, bool]:
    """JST の日時文字列を ISO にする。戻り値 (iso, 日付だけだったか)。"""
    t = (text or "").strip()
    for fmt, date_only in (("%Y-%m-%d %H:%M", False), ("%Y-%m-%d %H:%M:%S", False), ("%Y-%m-%d", True)):
        try:
            d = datetime.strptime(t, fmt)
        except ValueError:
            continue
        if date_only:
            d = d.replace(hour=12)
        return d.replace(tzinfo=JST).isoformat(), date_only
    try:
        d = datetime.fromisoformat(t)
    except ValueError:
        raise StageError(f"日時が読めない: {t}（例 2026-01-02 10:30）") from None
    return (d if d.tzinfo else d.replace(tzinfo=JST)).isoformat(), False


def parse_items(pairs: list[str]) -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    for p in pairs:
        key, _, rest = p.partition("=")
        state, _, note = rest.partition(":")
        if key not in DESK_KEYS or state not in DESK_STATES:
            raise StageError(f"--item は {'/'.join(DESK_KEYS)} = {'/'.join(DESK_STATES)}[:ひとこと]: {p}")
        out[key] = {"state": state, **({"note": note} if note else {})}
    return out


def event_key(deal_id: str, event_type: str, action: str | None, at: str, text: str) -> str:
    return hashlib.sha1("|".join([deal_id, event_type, action or "", at, text]).encode("utf-8")).hexdigest()[:20]


def jst_minute(iso: str) -> str:
    # Python 3.9 の fromisoformat は小数秒が3桁か6桁でないと読めない（DB は末尾の0を落として返す）
    fixed = re.sub(r"\.(\d+)", lambda m: "." + m.group(1)[:6].ljust(6, "0"), iso.replace("Z", "+00:00"))
    return datetime.fromisoformat(fixed).astimezone(JST).strftime("%Y-%m-%d %H:%M")


def same_event(existing: list[dict[str, Any]], event_type: str, action: str | None, at: str, date_only: bool) -> bool:
    """同じ出来事がもうあるか。時刻まであれば分まで、日付だけなら同じ日で見る。"""
    want = jst_minute(at)
    for e in existing:
        if e.get("event_type") != event_type or (e.get("payload") or {}).get("action") != action:
            continue
        have = jst_minute(e["occurred_at"])
        if have[:10] == want[:10] and (date_only or have == want):
            return True
    return False


def classify_line(what: str) -> tuple[str, str | None] | None:
    """events_log.md の「出来事」の文から (event_type, action)。分からなければ None（移さない）。"""
    w = what.strip()
    for name in ("unei_consult_sent", "unei_reply", "viewing_done", "offer_made", "owner_said"):
        if name in w:
            return name, None
    if w.startswith(("主「", "主 「", "松野さん", "主の")):
        return "owner_said", None
    if "下書き" in w:
        return None
    if "購入相談" in w or "運営相談" in w:
        if re.search(r"まだ|未相談|送っていない|記録なし", w):
            return "note", "unei_consult_checked_none"
        if re.search(r"送った|送信した|送信済", w):
            return "unei_consult_sent", None
        if "回答" not in w:
            return None
    if "運営" in w and "回答" in w:
        return "unei_reply", None
    if "内見" in w and re.search(r"した|実施|行った|済", w) and not re.search(r"打診|予定|依頼", w):
        return "viewing_done", None
    if re.search(r"指値|買付", w) and re.search(r"出した|提示した|送った|入れた", w):
        return "offer_made", None
    if re.search(r"資料請求.*(送った|送信)", w):
        return "inquiry_sent", None
    if "机の上の確認" in w or "机上の確認" in w:
        return ("note", "desk_check_done") if re.search(r"済|した|終", w) else None
    if "返事" in w:
        return "inquiry_reply", None
    return None


def parse_log(text: str) -> tuple[str, list[dict[str, Any]], list[str]]:
    """events_log.md → (物件idの先頭, 行, 移せなかった行)。4列（日時｜出来事｜誰｜根拠）と5列（物件id入り）に対応。"""
    m = re.search(r"deal\s+([0-9a-f]{8}[0-9a-f-]*)", text)
    deal = m.group(1) if m else ""
    rows: list[dict[str, Any]] = []
    skipped: list[str] = []
    for raw in text.splitlines():
        cols = [c.strip() for c in raw.split("｜")]
        if len(cols) < 4 or not re.match(r"\d{4}-\d{2}-\d{2}", cols[0]):
            continue
        at_text, what = cols[0], cols[1]
        line_deal = deal
        rest = cols[2:]
        if len(rest) >= 3 and re.fullmatch(r"(deal\s+)?[0-9a-f]{8}[0-9a-f-]*", rest[0]):
            line_deal = rest[0].split()[-1]
            rest = rest[1:]
        kind = classify_line(what)
        if not kind or not line_deal:
            skipped.append(raw)
            continue
        at, date_only = parse_at(at_text)
        rows.append({"deal": line_deal, "at": at, "date_only": date_only, "event_type": kind[0], "action": kind[1],
                     "what": what, "by": rest[0], "basis": "｜".join(rest[1:])})
    return deal, rows, skipped


def parse_receipt(sender: str, body: str) -> dict[str, str] | None:
    """os7 の受付メールが運営への購入相談（戸建て購入フォーム）なら、フォーム名と物件名を返す。"""
    if "orange-cloud7.com" not in (sender or "").lower():
        return None
    form = re.search(r"フォーム名[：:]\s*(【戸建て購入[^\n]*?)お問合せフォーム", body or "")
    if not form:
        return None
    name = re.search(r"【物件名[^\n]*?】\s*\n\s*([^\n]+)", body.replace("\r", ""))
    return {"form": form.group(1).strip(), "property": name.group(1).strip() if name else ""}


# ---------------------------------------------------------------- Gmail（読むだけ）

RECEIPT_QUERY = "from:orange-cloud7.com 戸建て購入"


def _gmail():
    from jarvis_kurashift_property_mail_match import gmail_service  # Google のライブラリが要る時だけ読む

    return gmail_service("token_estate.json")


def _plain_text(part: dict[str, Any]) -> str:
    data = part.get("body", {}).get("data")
    own = base64.urlsafe_b64decode(data + "==").decode("utf-8", "replace") if part.get("mimeType") == "text/plain" and data else ""
    return own + "".join(_plain_text(p) for p in part.get("parts") or [])


def read_receipt(service: Any, message_id: str) -> dict[str, str] | None:
    m = service.users().messages().get(userId="me", id=message_id, format="full").execute()
    sender = next((h["value"] for h in m["payload"]["headers"] if h["name"].lower() == "from"), "")
    got = parse_receipt(sender, _plain_text(m["payload"]))
    if not got:
        return None
    at = datetime.fromtimestamp(int(m["internalDate"]) / 1000, JST).isoformat(timespec="seconds")
    return {**got, "message_id": message_id, "at": at}


def mail_url(service: Any, message_id: str) -> str:
    me = service.users().getProfile(userId="me").execute()["emailAddress"]
    return f"https://mail.google.com/mail/u/?authuser={me}#all/{message_id}"


def recorded_for(events: list[dict[str, Any]], receipt: dict[str, str]) -> dict[str, Any] | None:
    """この受付メールがもう記録されているか。同じメールid、または同じ日の受付の記録（手で入れた物）で見る。"""
    day = jst_minute(receipt["at"])[:10]
    for e in events:
        if (e.get("payload") or {}).get("gmail_id") == receipt["message_id"]:
            return e
    return next((e for e in events if e.get("event_type") == "ops_consult_form_submitted"
                 and not (e.get("payload") or {}).get("gmail_id") and jst_minute(e["occurred_at"])[:10] == day), None)


def list_receipts(days: int) -> None:
    service = _gmail()
    found = service.users().messages().list(userId="me", q=f"{RECEIPT_QUERY} newer_than:{days}d", maxResults=100).execute()
    events = _rest("GET", TABLE, {"select": "deal_id,event_type,payload,occurred_at",
                                  "event_type": "eq.ops_consult_form_submitted", "limit": "1000"}) or []
    for m in found.get("messages", []):
        r = read_receipt(service, m["id"])
        if r:
            hit = recorded_for(events, r)
            state = f"記録済（物件 {hit['deal_id'][:8]}）" if hit else "未記録"
            print(state, jst_minute(r["at"]), r["message_id"], r["form"], r["property"], sep="｜")


# ---------------------------------------------------------------- Supabase


def resolve_deal(prefix: str) -> dict[str, Any]:
    p = prefix.strip().lower()
    if not re.fullmatch(r"[0-9a-f]{8}[0-9a-f-]*", p):
        raise StageError("--deal は物件idの先頭8文字以上")
    hexa = p.replace("-", "")[:32]

    def uuid(fill: str) -> str:
        h = hexa + fill * (32 - len(hexa))
        return f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:]}"

    rows = _rest("GET", "kurashift_re_deals", {
        "select": "id,title,status,stage,stage_updated_at,inquiry_status,inquiry_sent_at,summary_json",
        "and": f"(id.gte.{uuid('0')},id.lte.{uuid('f')})", "limit": "2",
    }) or []
    if len(rows) != 1:
        raise StageError(f"物件が{'見つからない' if not rows else '1つに決まらない'}: {prefix}")
    return rows[0]


def events_of(deal_id: str) -> list[dict[str, Any]]:
    return _rest("GET", TABLE, {"select": "event_type,actor,summary,payload,occurred_at", "deal_id": f"eq.{deal_id}",
                                "order": "occurred_at.asc"}) or []


def add_event(deal: dict[str, Any], event_type: str, *, at: str, by: str, summary: str, basis: str,
              url: str | None = None, extra: dict[str, Any] | None = None, date_only: bool = False,
              dry_run: bool = False, existing: list[dict[str, Any]] | None = None) -> str:
    """出来事を1行足す。同じ物がもうあれば何もしない。戻り値 "added" / "exists" / "dry-run"。"""
    if not (basis or "").strip():
        raise StageError("--basis（根拠）が必要。根拠の無い物は記録しない")
    if not (by or "").strip():
        raise StageError("--by（記録した人）が必要")
    action = (extra or {}).get("action")
    key = event_key(deal["id"], event_type, action, at, summary)
    have = events_of(deal["id"]) if existing is None else existing
    if any((e.get("payload") or {}).get("key") == key for e in have) or same_event(have, event_type, action, at, date_only):
        return "exists"
    payload = {**(extra or {}), "key": key, "basis": basis.strip(), **({"url": url} if url else {}),
               **({"date_only": True} if date_only else {})}
    row = {"deal_id": deal["id"], "event_type": event_type, "actor": by.strip(), "summary": summary[:500],
           "payload": payload, "occurred_at": at}
    if dry_run:
        print(json.dumps(row, ensure_ascii=False))
        return "dry-run"
    _rest("POST", TABLE, body=row, prefer="return=minimal")
    have.append(row)
    return "added"


def fix_inquiry_row(deal: dict[str, Any], sent_at: str, *, by: str, dry_run: bool) -> dict[str, Any]:
    """資料請求まわりだけ直す: 送信日が空なら入れ、段階が候補のままなら返事の有無に合わせる。前後の値を返す。"""
    sj = deal.get("summary_json") if isinstance(deal.get("summary_json"), dict) else {}
    before = {"inquiry_sent_at": deal.get("inquiry_sent_at"), "summary_json.inquiry_sent_at": sj.get("inquiry_sent_at"),
              "stage": deal.get("stage"), "inquiry_status": deal.get("inquiry_status")}
    patch: dict[str, Any] = {}
    if not deal.get("inquiry_sent_at"):
        patch["inquiry_sent_at"] = sent_at
    if not sj.get("inquiry_sent_at"):
        patch["summary_json"] = {**sj, "inquiry_sent_at": deal.get("inquiry_sent_at") or sent_at}
    to = {"has_reply": "replied", "awaiting_reply": "inquiry"}.get(str(deal.get("inquiry_status")))
    stage = deal.get("stage")
    move = bool(to) and (stage is None or (stage in FORWARD and FORWARD.index(stage) < FORWARD.index(to)))
    after = dict(before)
    if "inquiry_sent_at" in patch:
        after["inquiry_sent_at"] = sent_at
    if "summary_json" in patch:
        after["summary_json.inquiry_sent_at"] = patch["summary_json"]["inquiry_sent_at"]
    if move:
        after["stage"] = to
    if not dry_run:
        if patch:
            _rest("PATCH", "kurashift_re_deals", {"id": f"eq.{deal['id']}"}, patch, prefer="return=minimal")
        if move:
            set_stage(deal["id"], to, actor=by, note="星取表607: 資料請求と返事のメールの記録に合わせて直した")
    return {"before": before, "after": after, "applied": not dry_run}


def fix_reply_row(deal: dict[str, Any], *, dry_run: bool) -> dict[str, Any]:
    """返事が来たのに物件の行が返事待ちのままなら inquiry_status だけ直す。段階などほかの列は触らない。

    行が空でも返事待ちでもない（送る前・調査の依頼中など）時は、食い違いを人が見るので書かない。
    """
    before = deal.get("inquiry_status")
    change = before in (None, "", "none", "awaiting_reply")
    if change and not dry_run:
        _rest("PATCH", "kurashift_re_deals", {"id": f"eq.{deal['id']}"}, {"inquiry_status": "has_reply"}, prefer="return=minimal")
    return {"before": {"inquiry_status": before}, "after": {"inquiry_status": "has_reply" if change else before},
            "applied": change and not dry_run}


def pass_row(deal: dict[str, Any], *, by: str, at: str, dry_run: bool) -> dict[str, Any]:
    """松野さんが見送ると決めた物件の行を見送りにする（status と段階）。画面の「ゲートで見送り」と同じ形。

    届いた返事の印（has_reply）は事実なので残す。返事待ちのままなら none にする。summary_json は列に合わせる。
    """
    sj = deal.get("summary_json") if isinstance(deal.get("summary_json"), dict) else {}
    before = {"status": deal.get("status"), "stage": deal.get("stage"), "inquiry_status": deal.get("inquiry_status"),
              "summary_json.inquiry_status": sj.get("inquiry_status")}
    inquiry = deal.get("inquiry_status")
    if inquiry == "awaiting_reply":
        inquiry = "none"
    gate = sj.get("property_gate") if isinstance(sj.get("property_gate"), dict) else {}
    new_sj = {**sj, "property_gate": gate if gate.get("decision") == "no"
              else {**gate, "decision": "no", "at": at, "source": "hoshitori_owner_said"}}
    new_sj.setdefault("auto_pass_reason", "property_gate_no")
    if "inquiry_status" in sj:
        new_sj["inquiry_status"] = inquiry
    after = {"status": "passed", "stage": "passed", "inquiry_status": inquiry,
             "summary_json.inquiry_status": new_sj.get("inquiry_status")}
    patch: dict[str, Any] = {}
    if deal.get("status") != "passed":
        patch["status"] = "passed"
    if inquiry != deal.get("inquiry_status"):
        patch["inquiry_status"] = inquiry
    if new_sj != sj:
        patch["summary_json"] = new_sj
    if not dry_run:
        if patch:
            _rest("PATCH", "kurashift_re_deals", {"id": f"eq.{deal['id']}"},
                  {**patch, "updated_at": datetime.now(timezone.utc).isoformat()}, prefer="return=minimal")
        set_stage(deal["id"], "passed", actor=by, note="owner-said --pass")
    return {"before": before, "after": after, "applied": not dry_run}


# ---------------------------------------------------------------- CLI


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    def cmd(name: str) -> argparse.ArgumentParser:
        p = sub.add_parser(name)
        p.add_argument("--deal", required=True)
        p.add_argument("--at", required=True)
        p.add_argument("--by", required=True)
        p.add_argument("--basis", required=True)
        p.add_argument("--url")
        p.add_argument("--dry-run", action="store_true")
        return p

    p = cmd("consult-sent")
    p.add_argument("--via", default="", help="送った場所（WeStudy など）")
    p = cmd("consult-reply")
    p.add_argument("--summary", required=True)
    p.add_argument("--verdict")
    p = cmd("viewing-done")
    p.add_argument("--photos")
    p = cmd("offer-made")
    p.add_argument("--amount-man", type=float, required=True)
    p = cmd("owner-said")
    p.add_argument("--words", required=True)
    p.add_argument("--step", choices=STEPS)
    p.add_argument("--mark", choices=MARKS)
    p.add_argument("--next")
    p.add_argument("--owner")
    p.add_argument("--due")
    p.add_argument("--pass", dest="pass_deal", action="store_true")
    cmd("consult-none")
    p = cmd("deskcheck")
    p.add_argument("--item", action="append", default=[], required=True)
    p.add_argument("--source", help="机上の確認のファイル名など")
    p = cmd("inquiry-sent")
    p.add_argument("--via", default="")
    p.add_argument("--fix-row", action="store_true")
    p = cmd("inquiry-reply")
    p.add_argument("--from-name", default="")
    p.add_argument("--missing", action="append", default=[])
    p.add_argument("--fix-row", action="store_true")

    p = sub.add_parser("consult-receipts")
    p.add_argument("--days", type=int, default=180)
    p = sub.add_parser("consult-receipt")
    p.add_argument("--deal", required=True)
    p.add_argument("--message", required=True, help="consult-receipts に出るメールid")
    p.add_argument("--by", required=True)
    p.add_argument("--dry-run", action="store_true")
    p = sub.add_parser("list")
    p.add_argument("--deal", required=True)
    p = sub.add_parser("import-log")
    p.add_argument("files", nargs="+")
    p.add_argument("--apply", action="store_true")
    return ap


def event_of(a: argparse.Namespace) -> tuple[str, str, dict[str, Any]]:
    """コマンド → (event_type, summary, payload の追加分)。"""
    if a.cmd == "consult-sent":
        where = f"（{a.via} から）" if a.via else ""
        return "unei_consult_sent", f"神大家運営へ購入相談を送った{where}", {"via": a.via} if a.via else {}
    if a.cmd == "consult-reply":
        return "unei_reply", f"運営の回答: {a.summary}", {"verdict": a.verdict} if a.verdict else {}
    if a.cmd == "viewing-done":
        return "viewing_done", "内見をした", {"photos": a.photos} if a.photos else {}
    if a.cmd == "offer-made":
        return "offer_made", f"指値・買付を提示 {a.amount_man:g}万", {"amount_man": a.amount_man}
    if a.cmd == "owner-said":
        if bool(a.step) != bool(a.mark):
            raise StageError("--step と --mark は一緒に使う")
        extra = {k: v for k, v in {"words": a.words, "step": a.step, "mark": a.mark, "next_action": a.next,
                                   "owner": a.owner, "due": a.due}.items() if v}
        return "owner_said", f"松野さん: {a.words}", extra
    if a.cmd == "consult-none":
        return "note", "運営への購入相談は未送信と確かめた", {"action": "unei_consult_checked_none"}
    if a.cmd == "deskcheck":
        extra = {"action": "desk_check", "items": parse_items(a.item)}
        if a.source:
            extra["source_path"] = a.source
        return "note", "机上の確認", extra
    if a.cmd == "inquiry-sent":
        return "inquiry_sent", f"資料請求を送った{f'（{a.via}）' if a.via else ''}", {}
    if a.cmd == "inquiry-reply":
        missing = [m for m in a.missing if m]
        who = f"（{a.from_name}）" if a.from_name else ""
        return "inquiry_reply", f"返事を受けた{who}", {"missing": missing} if missing else {}
    raise StageError(f"不明なコマンド: {a.cmd}")


def import_logs(files: list[str], apply: bool) -> None:
    for f in files:
        _, rows, skipped = parse_log(Path(f).expanduser().read_text(encoding="utf-8"))
        deals: dict[str, tuple[dict[str, Any], list[dict[str, Any]]]] = {}
        counts = {"added": 0, "exists": 0, "dry-run": 0}
        for r in rows:
            if r["deal"] not in deals:
                d = resolve_deal(r["deal"])
                deals[r["deal"]] = (d, events_of(d["id"]))
            deal, have = deals[r["deal"]]
            extra: dict[str, Any] = {"imported_from": Path(f).name}
            if r["action"]:
                extra["action"] = r["action"]
            if r["event_type"] == "owner_said":
                extra["words"] = r["what"]
            res = add_event(deal, r["event_type"], at=r["at"], by=r["by"] if r["by"] not in ("", "—") else "ワムウ",
                            summary=r["what"], basis=r["basis"] or f"{Path(f).name} の記録", extra=extra,
                            date_only=r["date_only"], dry_run=not apply, existing=have)
            counts[res] += 1
        print(f"# {f}: 追加 {counts['added']}・もうある {counts['exists']}・試し {counts['dry-run']}・移せない {len(skipped)}")
        for s in skipped:
            print(f"#   移せない行（手で記録する）: {s}")


def main(argv: list[str] | None = None) -> int:
    a = build_parser().parse_args(argv)
    try:
        if a.cmd == "import-log":
            import_logs(a.files, a.apply)
            return 0
        if a.cmd == "consult-receipts":
            list_receipts(a.days)
            return 0
        deal = resolve_deal(a.deal)
        if a.cmd == "consult-receipt":
            service = _gmail()
            r = read_receipt(service, a.message)
            if not r:
                raise StageError("運営への購入相談の受付メールではない")
            have = events_of(deal["id"])
            if recorded_for(have, r):
                print(json.dumps({"deal": deal["id"], "event_type": "ops_consult_form_submitted", "result": "exists"}, ensure_ascii=False))
                return 0
            res = add_event(deal, "ops_consult_form_submitted", existing=have, at=r["at"], by=a.by, summary="運営の購入相談フォームの受付メール",
                            basis=f"受付メール（{r['form']}・{r['property']}）", extra={"gmail_id": r["message_id"]},
                            url=mail_url(service, r["message_id"]),
                            dry_run=a.dry_run)
            print(json.dumps({"deal": deal["id"], "event_type": "ops_consult_form_submitted", "result": res}, ensure_ascii=False))
            return 0
        if a.cmd == "list":
            for e in events_of(deal["id"]):
                print(jst_minute(e["occurred_at"]), e["event_type"], e["actor"], e["summary"], sep="｜")
            return 0
        at, date_only = parse_at(a.at)
        event_type, summary, extra = event_of(a)
        res = add_event(deal, event_type, at=at, by=a.by, summary=summary, basis=a.basis, url=a.url, extra=extra,
                        date_only=date_only, dry_run=a.dry_run)
        print(json.dumps({"deal": deal["id"], "event_type": event_type, "result": res}, ensure_ascii=False))
        if getattr(a, "fix_row", False):
            fixed = (fix_reply_row(deal, dry_run=a.dry_run) if a.cmd == "inquiry-reply"
                     else fix_inquiry_row(deal, at, by=a.by, dry_run=a.dry_run))
            print(json.dumps(fixed, ensure_ascii=False))
        if getattr(a, "pass_deal", False):
            print(json.dumps(pass_row(deal, by=a.by, at=at, dry_run=a.dry_run), ensure_ascii=False))
    except (StageError, OSError) as e:
        print(f"エラー: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
