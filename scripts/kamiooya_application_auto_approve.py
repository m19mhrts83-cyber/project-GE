#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""神大家AIナビ: 申込シートの取り込みのたびに、承認待ちの人を照らして自動承認する（2026-12-21 松野さん決定）。

登録の瞬間の自動承認（apps/kamiooya-qa-web/lib/raimoAuthAdapter.ts の autoApprove）だけだと、登録時点で
「支払い済み」でなかった人は、後でシートが「支払い済み」になっても人が押すまで承認待ちのまま残る。
ここでは取り込みの後に、承認待ちの全員を同じ条件で照らし、合う人を承認して同じ承認メール（/notify/approval）を送る。

条件（登録時の autoApprove と同じ。緩めない）:
  - 会員番号＋メールのキー（lib/applicationAccess.ts の applicationKey と同じ。表記ゆれの吸収も同じ）がシートにあり、支払い済み
  - 承認待ちの中に同じ会員番号が2人以上いない（いれば人の確認へ。matchApplications の duplicate）
  - 同じ会員番号の承認済みアカウントがいない（いれば人の確認へ。rosterMatch.ts の memberNoAlreadyApproved）
  - スイッチ auto_approval（qa_feature_flags）がその人に効く（featureFlags.ts の featureAllowed。役割は渡さない＝登録時と同じ）

対象の決め方: 「承認待ちで、今の状態が条件に合う人」を毎回全部拾う（取りこぼし防止）。前回の状態との差分
（今回新たに支払い済みになったシートの行）は件数として記録する。二重承認・二重メールは、承認の直前に承認待ちを
読み直すことと、qa_application_auto_approvals の user_id（主キー）で防ぐ。

モード（環境変数 KAMIOOYA_APPLICATION_AUTO_APPROVE、または --auto-approve）:
  off      … 何もしない
  dry-run  … 照らして件数を出すだけ（承認しない・メールを送らない）。既定
  on       … 承認してメールを送る（本番の有効化は松野さんの一言の後に .env.jarvis_private へ書く）

ログ・画面に出すのは件数だけ。会員の名前・メール・会員番号は出さない。
"""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from typing import Callable, Iterable

# raimo-auth（supabase/functions/raimo-auth/index.ts）と同じ Raimo の窓口。秘密はゲートウェイの証明（RAIMO_AUTH_GATEWAY_SECRET）だけ。
RAIMO_BASE = "https://ma-54t2keqdelz3.raimo-app.buzz/miniAppApi/be_nXbcTm3EumRbotHtAwGGXb45raHz0"
MODES = ("off", "dry-run", "on")
FEATURE_STAGES = ("off", "owner", "reviewers", "admins", "all")
UA = "kamiooya-application-sync"


# ---- 判定（純粋な関数。テストはここを叩く） -------------------------------------------------

def _names(v: object) -> list[str]:
    return [str(x).strip().lower() for x in v if str(x).strip()] if isinstance(v, list) else []


def feature_allowed(flag: dict | None, email: str) -> bool:
    """featureFlags.ts の featureAllowed を、登録時の autoApprove と同じ {id:'', email} で呼んだ時と同じ。
    役割は渡さないので admins の段階では効かない（安全側）。知らない段階・壊れた行は off。"""
    if not flag or flag.get("stage") not in FEATURE_STAGES:
        return False
    stage = flag["stage"]
    if stage == "all":
        return True
    if stage == "off":
        return False
    e = str(email or "").strip().lower()
    if e and e in _names(flag.get("owner_ids")):
        return True
    if stage == "admins":
        return False
    return stage == "reviewers" and bool(e) and e in _names(flag.get("reviewer_ids"))


def plan(pending: list[dict], approved: list[dict], states: dict[str, str], flag: dict | None,
         normalize_member_no: Callable[[object], str], normalize_email: Callable[[object], str],
         application_key: Callable[[object, object], str]) -> list[dict]:
    """承認待ちの一人ずつに決定を付ける。decision は
      approve          … 自動承認する
      review_duplicate … 支払い済みに合うが、承認待ちに同じ番号が複数（人の確認へ）
      review_approved  … 支払い済みに合うが、同じ番号の承認済みがいる（人の確認へ）
      switch_off       … 支払い済みに合うが、スイッチ auto_approval がこの人に効かない
      unpaid / none / missing … シートにあるが支払い済みでない／シートに無い／番号かメールが空（承認待ちのまま）
    states は key_hash → paid/unpaid/withdrawn/unknown（申込シートの今の状態）。"""
    count: dict[str, int] = {}
    for u in pending:
        n = normalize_member_no(u.get("member_no"))
        if n:
            count[n] = count.get(n, 0) + 1
    approved_nos: dict[str, set[str]] = {}
    for u in approved:
        n = normalize_member_no(u.get("member_no"))
        if n:
            approved_nos.setdefault(n, set()).add(str(u.get("id")))
    out = []
    for u in pending:
        uid, n, m = str(u.get("id")), normalize_member_no(u.get("member_no")), normalize_email(u.get("email"))
        if not n or not m:
            out.append({"id": uid, "decision": "missing"})
            continue
        key = application_key(n, m)
        st = states.get(key)
        if st is None:
            d = "none"
        elif st != "paid":
            d = "unpaid"
        elif count.get(n, 0) > 1:
            d = "review_duplicate"
        elif approved_nos.get(n, set()) - {uid}:
            d = "review_approved"
        elif not feature_allowed(flag, m):
            d = "switch_off"
        else:
            d = "approve"
        out.append({"id": uid, "decision": d, "key_hash": key, "email": m})
    return out


def summarize(decisions: Iterable[dict]) -> dict[str, int]:
    keys = ("approve", "review_duplicate", "review_approved", "switch_off", "unpaid", "none", "missing")
    c = {k: 0 for k in keys}
    for d in decisions:
        c[d["decision"]] = c.get(d["decision"], 0) + 1
    return c


def summary_line(mode: str, pending_n: int, newly_paid: int | None, c: dict[str, int], done: dict[str, int] | None) -> str:
    review = c["review_duplicate"] + c["review_approved"]
    head = "自動承認（試し・承認もメールもしない）" if mode != "on" else "自動承認"
    s = (f"{head}: 承認待ち {pending_n} 人・条件に合う {c['approve']} 人・人の確認へ {review} 人"
         f"（番号重複 {c['review_duplicate']}・同じ番号の承認済み {c['review_approved']}）"
         f"・スイッチ外 {c['switch_off']}・シート一致で未払い {c['unpaid']}・シートになし {c['none']}・番号かメールが空 {c['missing']}")
    if newly_paid is not None:
        s += f"／今回新たに支払い済みになった行 {newly_paid} 件"
    if done is not None:
        s += f"／承認 {done['approved']} 人・メール失敗 {done['mail_failed']} 件・承認失敗 {done['failed']} 件・済みのため飛ばした {done['skipped']} 件"
    return s


# ---- Raimo（承認待ち・承認・承認メール） ----------------------------------------------------

class Raimo:
    def __init__(self, secret: str, base: str = RAIMO_BASE, opener: Callable = urllib.request.urlopen):
        if len(secret) < 32:
            raise SystemExit("RAIMO_AUTH_GATEWAY_SECRET が未設定です（値は表示しません）")
        self.secret, self.base, self.opener = secret, base, opener

    def call(self, method: str, path: str, data: dict | None = None) -> dict:
        # raimoAuthAdapter.ts の backend と同じ: GET は /internal/read を付けた POST、証明は本文に入れる（URL に出さない）
        url = self.base + ("/internal/read" if method == "GET" else "") + path
        body = json.dumps({**(data or {}), "__gateway_secret": self.secret}).encode()
        req = urllib.request.Request(url, data=body, method="POST" if method == "GET" else method,
                                     headers={"Content-Type": "application/json", "User-Agent": UA})
        try:
            with self.opener(req, timeout=60) as r:
                return json.loads(r.read().decode() or "{}")
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"Raimo {method} {path.split('/')[1] if '/' in path else path}: HTTP {e.code}") from None

    def pending(self) -> list[dict]:
        users = self.call("GET", "/admin/users/pending").get("users")
        if not isinstance(users, list):
            raise RuntimeError("Raimo: 承認待ちの一覧が読めません")
        return users

    def approved(self) -> list[dict]:
        users = self.call("GET", "/admin/users").get("users")
        if not isinstance(users, list):
            raise RuntimeError("Raimo: 承認済みの一覧が読めません")
        return users

    def approve(self, user_id: str) -> None:
        if not re.fullmatch(r"[0-9A-Za-z_\-]{1,64}", user_id):
            raise RuntimeError("Raimo: ユーザーIDの形が不正")
        self.call("PUT", "/admin/users/" + user_id + "/approve")

    def notify_approval(self, email: str) -> None:
        self.call("POST", "/notify/approval", {"email": email})


# ---- DB（Management API 経由の SQL。mgmt_query を渡す） -------------------------------------

def load_flag(q: Callable[[str], list]) -> dict | None:
    rows = q("select stage, owner_ids, reviewer_ids from public.qa_feature_flags where feature='auto_approval' limit 1") or []
    return rows[0] if rows else None


def log_table_ready(q: Callable[[str], list]) -> bool:
    rows = q("select to_regclass('public.qa_application_auto_approvals') is not null as t,"
             " exists(select 1 from information_schema.columns where table_schema='public' and table_name='qa_application_meta'"
             " and column_name='auto_approve') as c") or [{}]
    return bool(rows[0].get("t")) and bool(rows[0].get("c"))


def _uid_sql(user_id: str) -> str:
    assert re.fullmatch(r"[0-9A-Za-z_\-]{1,64}", user_id)
    return "'" + user_id + "'"


def claim(q: Callable[[str], list], user_id: str, key_hash: str) -> bool:
    """承認の前に行を作る。既にあれば（前の回で承認・メール済み、または別の回が処理中）False＝飛ばす。"""
    assert re.fullmatch(r"[0-9a-f]{64}", key_hash)
    rows = q("insert into public.qa_application_auto_approvals(user_id,key_hash,status) values"
             f" ({_uid_sql(user_id)},'{key_hash}','approving') on conflict (user_id) do nothing returning 1 as ok") or []
    return bool(rows)


def finish(q: Callable[[str], list], user_id: str, status: str) -> None:
    assert status in ("approved", "mail_failed")
    q(f"update public.qa_application_auto_approvals set status='{status}', approved_at=now() where user_id={_uid_sql(user_id)}")


def release(q: Callable[[str], list], user_id: str) -> None:
    # 承認そのものが失敗した時は行を消し、次の回にもう一度試せるようにする（承認待ちのまま）
    q(f"delete from public.qa_application_auto_approvals where user_id={_uid_sql(user_id)} and status='approving'")


def save_summary(q: Callable[[str], list], summary: dict) -> None:
    q("update public.qa_application_meta set auto_approve='" + json.dumps(summary, ensure_ascii=False).replace("'", "''")
      + "'::jsonb where id=1")


# ---- 本体 ---------------------------------------------------------------------------------

def resolve_mode(cli: str | None) -> str:
    m = (cli or os.environ.get("KAMIOOYA_APPLICATION_AUTO_APPROVE") or "dry-run").strip().lower()
    if m not in MODES:
        raise SystemExit(f"自動承認のモードは {'/'.join(MODES)} のどれか（今: {m}）")
    return m


def run(mode: str, states: dict[str, str], newly_paid: int | None, raimo: Raimo, q: Callable[[str], list] | None,
        sync_helpers: dict, write: bool = True) -> str:
    """states: 取り込んだ申込シートの key_hash → state。q が None なら DB に何も書かない（--dry-run）。"""
    flag = load_flag(q) if q else sync_helpers.get("flag")
    pending = raimo.pending()
    approved = raimo.approved()
    decisions = plan(pending, approved, states, flag, sync_helpers["normalize_member_no"],
                     sync_helpers["normalize_email"], sync_helpers["application_key"])
    c = summarize(decisions)
    done = None
    ready = bool(q) and write and log_table_ready(q)
    if mode == "on":
        if not ready:
            raise RuntimeError("自動承認: マイグレーション 20261221_qa_application_auto_approve.sql が未適用のため承認しません")
        done = {"approved": 0, "mail_failed": 0, "failed": 0, "skipped": 0}
        for d in decisions:
            if d["decision"] != "approve":
                continue
            # 直前に読み直し、まだ承認待ちの人だけ（登録時の自動承認・運営の手動承認と重ならないように）
            if d["id"] not in {str(u.get("id")) for u in raimo.pending()}:
                done["skipped"] += 1
                continue
            if not claim(q, d["id"], d["key_hash"]):
                done["skipped"] += 1
                continue
            try:
                raimo.approve(d["id"])
            except Exception:
                release(q, d["id"])
                done["failed"] += 1
                continue
            try:
                raimo.notify_approval(d["email"])
                finish(q, d["id"], "approved")
                done["approved"] += 1
            except Exception:
                # 承認は済んでいる（ログインはできる）。メールだけ失敗。同じ人に二度は送らない
                finish(q, d["id"], "mail_failed")
                done["approved"] += 1
                done["mail_failed"] += 1
    line = summary_line(mode, len(pending), newly_paid, c, done)
    if ready:
        save_summary(q, {"mode": mode, "pending": len(pending), "newly_paid": newly_paid, **c,
                         **({"done": done} if done else {}), "at": sync_helpers.get("now_iso")})
    return line
