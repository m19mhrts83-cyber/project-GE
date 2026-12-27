#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""神大家AIナビ: 登録人数の今日の件数を qa_registration_daily に残す（2026-12-27 松野さん・アイテム670）。

申込シートの取り込み（kamiooya_application_sync.py）の最後に呼ばれ、今日（日本時間）の行を上書きする。
登録者の正本は Raimo の users。承認待ちの数は後から分からないので、毎回ここで数えて残す。件数だけで、誰かは残さない・出さない。

数え方（管理画面の lib/registrationStats.ts と同じ）:
  有効 = 承認済みで停止していない人（管理者を含む）／停止中 = 承認済みの一般会員で、申込シートの退会・滞納の翌月1日を過ぎた人
  承認待ち = 承認待ちの一覧の人数／全体 = 有効＋停止中＋承認待ち（退会・却下した人は含まない）
"""
from __future__ import annotations

from typing import Callable

STOPPED_SQL = (
    "select key_hash from public.qa_application_entries where state in ('unpaid','withdrawn') and inactive_since is not null"
    " and (date_trunc('month', inactive_since) + interval '1 month')::date <= (now() at time zone 'Asia/Tokyo')::date"
)


def count(approved: list[dict], pending: list[dict], stopped_keys: set[str], application_key: Callable[[object, object], str]) -> dict[str, int]:
    stopped = sum(1 for u in approved if u.get("role") == "user" and application_key(u.get("member_no"), u.get("email")) in stopped_keys)
    return {"total": len(approved) + len(pending), "active": len(approved) - stopped, "pending": len(pending), "stopped": stopped}


def upsert_sql(c: dict[str, int]) -> str:
    n = {k: int(c[k]) for k in ("total", "active", "pending", "stopped")}
    return (
        "insert into public.qa_registration_daily(day,total,active,pending,stopped,recorded_at) values"
        f" ((now() at time zone 'Asia/Tokyo')::date,{n['total']},{n['active']},{n['pending']},{n['stopped']},now())"
        " on conflict (day) do update set total=excluded.total, active=excluded.active, pending=excluded.pending,"
        " stopped=excluded.stopped, recorded_at=excluded.recorded_at"
    )


def record(raimo, q: Callable[[str], list], application_key: Callable[[object, object], str]) -> str:
    ready = q("select to_regclass('public.qa_registration_daily') is not null as t") or [{}]
    if not ready[0].get("t"):
        return "登録人数の記録: 表がまだ無いため残していません（20261227_qa_registration_daily.sql）"
    keys = {str(r["key_hash"]) for r in (q(STOPPED_SQL) or [])}
    c = count(raimo.approved(), raimo.pending(), keys, application_key)
    q(upsert_sql(c))
    return f"登録人数の記録: 全体 {c['total']}・有効 {c['active']}・承認待ち {c['pending']}・停止中 {c['stopped']}"
