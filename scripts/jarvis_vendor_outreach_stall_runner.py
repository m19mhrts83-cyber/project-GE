#!/usr/bin/env python3
"""業者開拓 stall — S2/S4/S9 のキュー枯渇・未着を検知し、自律 refill / sync / Slack。

対外 Web 送信はしない（Grok／人が送る）。Mac 側の補給・投影・報告だけ。

  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  ~/selenium_env/venv/bin/python scripts/jarvis_vendor_outreach_stall_runner.py --dry-run
  ~/selenium_env/venv/bin/python scripts/jarvis_vendor_outreach_stall_runner.py --apply --lane all
  ~/selenium_env/venv/bin/python scripts/jarvis_vendor_outreach_stall_runner.py --apply --lane s9 --force-refill
  ~/selenium_env/venv/bin/python scripts/jarvis_vendor_outreach_stall_runner.py --apply --evening
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable
from zoneinfo import ZoneInfo

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))

import jarvis_slack_signal as sig  # noqa: E402
from jarvis_personal_config import personal_value  # noqa: E402
from jarvis_bucho_bridge_lib import (  # noqa: E402
    folder,
    list_queue_files,
    outbox_dir_for_target,
    sanitize_title,
)
from jarvis_kurashift_vendor_list import (  # noqa: E402
    FORM_BLOCK_RULES,
    FORM_REROUTE_TAGS,
    LIST_PATH as S2_LIST,
    build_batch_week_payload,
    daily_candidate_limit,
    effective_channel,
    grok_weekly_kickoff,
    is_phone_only,
    load_list as load_s2,
    next_pending as s2_next_pending,
    outreach_phase_settings,
    summary as s2_summary,
)
from jarvis_kurashift_mgmt_vendor_list import (  # noqa: E402
    LIST_PATH as S9_LIST,
    load_list as load_s9,
    next_pending as s9_next_pending,
    summary as s9_summary,
)
from jarvis_kurashift_repair_vendor_list import (  # noqa: E402
    LIST_PATH as S4_LIST,
    load_list as load_s4,
    next_for_contact as s4_next_for_contact,
    summary as s4_summary,
)
from jarvis_vendor_url_lib import (  # noqa: E402
    domain_duplicate_ids,
    normalize_vendor_urls,
)

JST = ZoneInfo("Asia/Tokyo")
STATE_PATH = REPO / ".jarvis_state" / "vendor_outreach_stall.json"
EXAMPLE_PATH = REPO / ".jarvis_state" / "vendor_outreach_stall.example.json"
# 日報メールの --mark 取込（jarvis_grok_bucho_mail_apply.py、朝の mac_refresh）の状態
MARK_IMPORT_STATE_PATH = REPO / ".jarvis_state" / "grok_bucho_mail_apply.json"
# 取込がこれより古いと「取込が走っていない」とみなし、取込待ちで赤を止めない
MARK_IMPORT_MAX_AGE_HOURS = 36
PY = Path.home() / "selenium_env" / "venv" / "bin" / "python"
SLACK_POST = REPO / "scripts" / "jarvis_slack_webhook_post.py"

LANE_CFG: dict[str, dict[str, Any]] = {
    "s2": {
        "label": "S2地場紹介",
        # Slack UI: 状態行に担当を必ず添える（2026-10-22 FB）
        "role": "地場の管理会社・仲介への紹介依頼",
        "sync": REPO / "scripts" / "jarvis_kurashift_vendor_sync.py",
        "meta_key": "vendor_outreach_stall",
        "url": "https://jarvis-trade-desk.vercel.app/realestate/vendors",
        "list_path": S2_LIST,
    },
    "s4": {
        "label": "S4修繕",
        "role": "修繕業者の開拓・見積依頼",
        "sync": REPO / "scripts" / "jarvis_kurashift_repair_vendor_sync.py",
        "meta_key": "vendor_outreach_stall_s4",
        "url": "https://jarvis-trade-desk.vercel.app/realestate/repair-vendors",
        "list_path": S4_LIST,
    },
    "s9": {
        "label": "S9管理会社",
        "role": "管理会社の事前確認・開拓",
        "sync": REPO / "scripts" / "jarvis_kurashift_mgmt_vendor_sync.py",
        "meta_key": "vendor_outreach_stall_s9",
        "url": "https://jarvis-trade-desk.vercel.app/realestate/mgmt-vendors",
        "list_path": S9_LIST,
    },
}


def lane_role(lane: str) -> str:
    return str((LANE_CFG.get(str(lane or "").lower()) or {}).get("role") or "")


def format_lane_heading(r: dict[str, Any]) -> str:
    """週次／ops 見出し。例: *S2地場紹介*（地場の…）"""
    label = str(r.get("label") or r.get("lane") or "?").strip()
    role = str(r.get("role") or lane_role(str(r.get("lane") or ""))).strip()
    if role:
        return f"*{label}*（{role}）"
    return f"*{label}*"


def build_ops_status_block(results: list[dict[str, Any]]) -> str:
    """複数レーンの現状。担当役割を必ず書く（Slack UI FB 2026-10-22）。"""
    lines = ["*現状*"]
    for r in results:
        label = str(r.get("label") or r.get("lane") or "?").strip()
        role = str(r.get("role") or lane_role(str(r.get("lane") or ""))).strip()
        status = _stall_status_ja(str(r.get("stall_status") or ""))
        detail = str(r.get("ops_reason") or "").strip()
        role_bit = f"／{role}" if role else ""
        line = f"・{label}{role_bit}: {status}"
        if detail and str(r.get("stall_status") or "") not in ("ok", ""):
            line += f"（{detail}）"
        lines.append(line)
    return "\n".join(lines)

REFILL_NAME_RE = re.compile(
    r"S2.*(週次|キュー|再生成|next\s*3|--next)|週次キュー再生成|--next\s*3|"
    r"S9.*(事前|キュー|再生成|--next)|S4.*(キュー|生存|再生成)",
    re.I,
)
REFILL_BODY_RE = re.compile(
    r"(--batch-week|--next\s*3|S2週次キュー再生成|週次バッチ.*再生成|"
    r"s9_precheck|--next\s*2\s*--balanced|S4.*生存キュー)",
    re.I,
)

REFILL_COOLDOWN_HOURS = 12
SEND_RESUME_COOLDOWN_HOURS = 6
# 同じ社を送信再開で N 回渡しても mark が無ければ「保留」として外す（送り手が社ごとの理由を書く）。
# 以前は S9 の保留先（ボス了承待ち）が 6 時間ごとに通算47回、S2 chubu-083〜085（W40 で
# 処理済み・skip）が繰り返し再投入され、他の社に進めず止まっていた（2026-11-06）。
OFFER_HOLD_COUNT = 2
# 保留にするのは最後に渡してからこの時間が過ぎても mark が無いとき（受け手が送る時間を残す。
# 2026-11-28 オーナー了承）。N 回渡した社はこの猶予中も再投入しない（渡すと時計が戻るため）
OFFER_HOLD_GRACE_HOURS = 24
# 保留はこの日数で自動解除して 1 回だけ再挑戦（理由が書かれていなければ送り手が送る）。
# 送り手かオーナーが「送って」と答えた社は 14 日を待たず、--release-hold で翌日の束の先頭へ戻す（2026-12-18）
OFFER_HOLD_DAYS = 14
# 初回だけ outbox／archive から offers を復元するときに見る日数
OFFER_SEED_DAYS = 28
# S2: mark 停滞時は「送信再開」ではなく週途中の追加バッチを出す（送り手はバッチの箱からしか送らない）
S2_STALE_REFILL_COOLDOWN_HOURS = 24

# --- 送り手（2026-12-13 オーナー #ops・000 大佐指示／2026-12-18 オーナー決定で S9 も）---
# S2（売買の業者）・S9（管理会社）の送信は番頭さん（VM）だけ。ホークは S2・S9 を送らない（二重送信防止）。
# S4（修繕）の担当は変えない（従来どおりホーク）。
# Slack のユーザー ID は差し替え: config/personal.example.env（実値は .env.jarvis_private を source）。
SENDER_SLACK_ID_ENV: dict[str, str] = {"番頭さん": "SLACK_BANTO_USER_ID", "ホーク": "SLACK_HAWK_USER_ID"}
LANE_SENDER: dict[str, str] = {"s2": "番頭さん", "s9": "番頭さん"}
DEFAULT_SENDER = "ホーク"
# 台帳の印の note から送り手を読む（例: 「… Banto代行」「番頭・完了画面」）。先に当たった方
SENDER_NOTE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("番頭さん", re.compile(r"banto|番頭", re.I)),
    ("ホーク", re.compile(r"hawk|ホーク|grok", re.I)),
)


def lane_sender(lane: str) -> str:
    """そのレーンの送り手の呼び名（Slack・outbox の文面用）。"""
    return LANE_SENDER.get(str(lane or "").lower(), DEFAULT_SENDER)


def sender_mention(name: str) -> str:
    """Slack で送り手に届く書き方（番頭さん・ホークはメンション）。"""
    env_key = SENDER_SLACK_ID_ENV.get(name)
    sid = personal_value(env_key).strip() if env_key else ""
    return f"<@{sid}> {name}" if sid else name


def _note_sender(note: str) -> str | None:
    """note の最後の区切りから順に、送り手の名を探す。"""
    for seg in reversed([x for x in str(note or "").split(" | ") if x.strip()]):
        for name, pat in SENDER_NOTE_PATTERNS:
            if pat.search(seg):
                return name
    return None


def ledger_last_sender(vendors: list[Any]) -> str | None:
    """台帳で最後に送った日（contacted_at の最新日）の社の印から送り手を読む。

    2026-12-18 4者協議の決まり3: 保留の理由を書く人は「最後に送った人」。
    12/14 以降の管理会社は番頭さん代行（印の note に「Banto代行」）だが、文面は Grok 宛てのままだった。
    最後に送った日の印に送り手の名が無ければ None（呼び出し側がレーンの既定の送り手にする）。
    """
    latest = ""
    rows: list[dict[str, Any]] = []
    for v in vendors or []:
        if not isinstance(v, dict):
            continue
        d = str(v.get("contacted_at") or "")[:10]
        if not d:
            continue
        if d > latest:
            latest, rows = d, [v]
        elif d == latest:
            rows.append(v)
    for v in rows:
        name = _note_sender(str(v.get("notes") or ""))
        if name:
            return name
    return None


def held_reason_writer(lane: str, vendors: list[Any] | None = None) -> str:
    """保留の理由を書く人。

    送り手が決まっているレーン（S2・S9＝番頭さん）はその人。ほかは台帳の最後の送り手、
    分からなければレーンの既定（2026-12-18 決まり3 → 同日 S9 も番頭さんに固定）。
    """
    key = str(lane or "").lower()
    if key in LANE_SENDER:
        return LANE_SENDER[key]
    if vendors is None:
        loader = {"s2": load_s2, "s4": load_s4, "s9": load_s9}.get(str(lane or "").lower())
        try:
            vendors = (loader().get("vendors") or []) if loader else []
        except Exception as e:
            print(f"# {lane} last sender soft-fail: {e}", file=sys.stderr)
            vendors = []
    return ledger_last_sender(vendors) or lane_sender(lane)


def lane_sender_mention(lane: str) -> str:
    """Slack で送り手に届く書き方。番頭さんが送るレーン（S2・S9）はメンションする。"""
    who = lane_sender(lane)
    if who == "番頭さん":
        return sender_mention(who)
    return who


# 上限は束ごとでなく日ごと（2026-12-18 PR #1129 点検）
DAILY_TOTAL_RULE = (
    "上限は束ごとでなく、日ごとに全部の束を合わせて数える（週次バッチ・追加バッチ・送信再開・保留の出口）。"
    "今日すでに送った社があれば、その数を引く。前の束で今日送った社は送らない（--mark 前でも）。"
)
# 戻す印は、この日数たっても束に入らなければ消す（理由を残す）
RELEASE_MAX_DAYS = 14


S2_SENDER_NOTE = (
    "【S2 の送り手は番頭さん（2026-12-13 オーナー決定）】"
    "このバッチのフォーム送信は番頭さんだけが行う。ホークは送らず、そのまま番頭さんへ渡す（二重送信防止）。"
)
S9_SENDER_NOTE = (
    "【S9 の送り手は番頭さん（2026-12-18 オーナー決定）】"
    "管理会社への事前確認の送信は番頭さんだけが行う。ホークは送らず、そのまま番頭さんへ渡す（二重送信防止）。"
)
LANE_SENDER_NOTE: dict[str, str] = {"s2": S2_SENDER_NOTE, "s9": S9_SENDER_NOTE}
# 本線は毎日 09:00「不動産Daily · 本日分」（Hawk/部長 2026-10-20）。
# mark が平日2日以上空いたら #ops 見守り。上書き: state / env JARVIS_VENDOR_STALE_MARK_BUSINESS_DAYS
STALE_MARK_BUSINESS_DAYS_DEFAULT = 2

# --- 緑・黄・赤の基準（2026-11-09 オーナー「516が止まっていると毎回来る」見直し）---
# 実績: S2 は週1〜2回のまとめ送信（直近5週で週9件ほど）、S9 は約2週に1回、S4 は送信なしの探索中心。
# 毎日送る前提の「平日2日で停滞」は実態に合わず誤通知になっていたため、レーンごとに置き直した。
#   green  = 回っている / yellow = 遅れ気味（週次まとめに出す。通知はしない）/ red = オーナーの判断が要る
HEALTH_RULES: dict[str, dict[str, Any]] = {
    # gap = 最後の contacted からの日数（S2 は土日も数える暦日・S9 は平日。2026-12-29）
    "s2": {"min_7d": 5, "yellow_gap": 5, "red_gap": 8},
    "s9": {"min_7d": None, "yellow_gap": 10, "red_gap": 15},
    "s4": {"min_7d": None, "yellow_gap": None, "red_gap": None},  # 送信なし。キューと生存確認で見る
}


def stale_marks_threshold_days(state: dict[str, Any] | None = None) -> int | None:
    """上書き指定（env / state）があればその平日数。無ければ None＝レーン別の既定（HEALTH_RULES）。"""
    raw = (os.environ.get("JARVIS_VENDOR_STALE_MARK_BUSINESS_DAYS") or "").strip()
    if not raw and isinstance(state, dict):
        raw = str(state.get("stale_marks_business_days") or "").strip()
    if raw:
        try:
            n = int(raw)
            if n >= 1:
                return n
        except ValueError:
            pass
    return None


def contacted_within(vendors: list[Any], days: int, *, today: date | None = None) -> int:
    """直近 days 日（今日を含む）に contacted/replied になった件数。"""
    today = today or date.today()
    n = 0
    for v in vendors:
        if not isinstance(v, dict):
            continue
        if str(v.get("status") or "") not in {"contacted", "replied"}:
            continue
        try:
            d = date.fromisoformat(str(v.get("contacted_at") or "")[:10])
        except ValueError:
            continue
        if 0 <= (today - d).days < days:
            n += 1
    return n


def health_rating(
    lane: str,
    q: dict[str, Any],
    *,
    bridge_ok: bool = True,
    today: date | None = None,
    import_cutoff: date | None = None,
) -> tuple[str, str]:
    """(green|yellow|red, 理由)。通知は red のみ、yellow は週次まとめに出す。

    import_cutoff を渡すと、赤の判定だけ「日報メール取込で反映済みの日」までで数える（取込待ちを赤にしない）。
    """
    rule = HEALTH_RULES.get(lane) or HEALTH_RULES["s2"]
    today = today or date.today()
    if not bridge_ok:
        return "red", "Mac／Drive につながっていません"
    if lane == "s2" and q.get("needs_refill"):
        return "red", "送信できる候補が足りません"
    gap: int | None = None
    lc = q.get("last_contacted")
    if lc:
        try:
            gap = lane_gap_days(lane, date.fromisoformat(str(lc)), today)
        except ValueError:
            gap = None
    red_gap_n = gap
    if gap is not None and import_cutoff is not None and import_cutoff < today:
        red_gap_n = lane_gap_days(lane, date.fromisoformat(str(lc)), import_cutoff)
    w = lane_day_word(lane)
    reasons: list[str] = []
    level = "green"
    if rule["red_gap"] is not None and red_gap_n is not None and red_gap_n >= rule["red_gap"]:
        return "red", f"最後の送信から{w}{gap}日（{rule['red_gap']}日で要対応）"
    if rule["red_gap"] is not None and gap is not None and gap >= rule["red_gap"]:
        level = "yellow"
        reasons.append(f"最後の送信から{w}{gap}日（日報メール取込待ちの可能性）")
    if rule["yellow_gap"] is not None and gap is not None and gap > rule["yellow_gap"]:
        level = "yellow"
        reasons.append(f"最後の送信から{w}{gap}日（目安{rule['yellow_gap']}日以内）")
    min7 = rule.get("min_7d")
    n7 = q.get("contacted_7d")
    if min7 is not None and n7 is not None and n7 < min7:
        level = "yellow"
        reasons.append(f"直近7日の送信 {n7}件（目安{min7}件以上）")
    if q.get("needs_refill"):
        level = "yellow"
        reasons.append("候補の補充待ち")
    if lane == "s2" and (q.get("contacted_today") or 0) == 0 and gap is None:
        level = "yellow"
        reasons.append("送信履歴なし")
    return level, "／".join(reasons)


# 立ち上げ・変更直後の「見守り期間」: この間だけ毎日、緑でも状態を #report に出す。
# 期間が過ぎたら自動で止める（オペレーション系は「便りがないのが良い便り」。オーナー 2026-11-09）。
GREEN_SIGNAL_DAYS = 7


def green_signal_active(state: dict[str, Any], *, today: date | None = None, dry: bool = False) -> bool:
    """見守り期間中か。初回は今日から GREEN_SIGNAL_DAYS 日後を state に記録する。"""
    today = today or now_jst().date()
    raw = str(state.get("green_signal_until") or "")
    until: date | None = None
    if raw:
        try:
            until = date.fromisoformat(raw[:10])
        except ValueError:
            until = None
    if until is None:
        until = today + timedelta(days=GREEN_SIGNAL_DAYS - 1)
        if not dry:
            state["green_signal_until"] = until.isoformat()
    return today <= until


def build_green_signal(results: list[dict[str, Any]], *, until: str = "") -> str:
    """見守り期間中の毎日の一言。先頭行は共通の「判定」行。"""
    overall = sig.worst(r.get("health", "none") for r in results)
    lines = ["[516 業者開拓フォロー] *見守り*", sig.head_line(overall)]
    for r in results:
        q = r["q"]
        health = str(r.get("health") or "none")
        why = str(r.get("health_reason") or "").strip()
        tail = f"（{why}）" if why else ""
        lines.append(
            sig.item_line(
                health,
                f"{r.get('label')}: 直近7日の送信 {q.get('contacted_7d', 0)}件・"
                f"最終 {_short_date(q.get('last_contacted'))}{tail}",
            )
        )
    if until:
        lines.append(f"この毎日の報告は {until} まで。以降は🔴のときだけ #ops に出ます。")
    return "\n".join(lines)


def now_jst() -> datetime:
    return datetime.now(JST)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def load_state() -> dict[str, Any]:
    if STATE_PATH.is_file():
        try:
            data = json.loads(STATE_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("lanes", {})
                return data
        except Exception:
            pass
    if EXAMPLE_PATH.is_file():
        try:
            data = json.loads(EXAMPLE_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("lanes", {})
                return dict(data)
        except Exception:
            pass
    return {"disabled": False, "lanes": {}}


def save_state(state: dict[str, Any]) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    state["last_run_at"] = now_iso()
    STATE_PATH.write_text(
        json.dumps(state, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def parse_iso(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        return None


# 土日・休日も送るレーン（2026-12-29 松野さん: S2 は土日も送り、見張りも土日を見る）。
# このレーンの止まりは暦日で数える。S9 は従来どおり平日だけ数える。
# 年末年始に送信を止める決まりは無い（2026-12-30 確認。台帳・docs・コードのどこにも無い）。
EVERY_DAY_LANES = frozenset({"s2"})


def business_days_between(start: date, end: date, *, every_day: bool = False) -> int:
    """start の翌日から end までの日数。every_day=False は平日だけ、True は土日も数える。"""
    if end <= start:
        return 0
    if every_day:
        return (end - start).days
    n = 0
    d = start + timedelta(days=1)
    while d <= end:
        if d.weekday() < 5:
            n += 1
        d += timedelta(days=1)
    return n


def lane_gap_days(lane: str | None, start: date, end: date) -> int:
    """止まりの判定に使う日数。土日も送るレーンは暦日、それ以外は平日。"""
    return business_days_between(start, end, every_day=(lane or "") in EVERY_DAY_LANES)


def lane_day_word(lane: str | None) -> str:
    """理由文の日数の言い方（S2 は「日」、平日で数えるレーンは「平日」）。"""
    return "" if (lane or "") in EVERY_DAY_LANES else "平日"


def lane_state(state: dict[str, Any], lane: str) -> dict[str, Any]:
    lanes = state.setdefault("lanes", {})
    if not isinstance(lanes, dict):
        lanes = {}
        state["lanes"] = lanes
    cur = lanes.get(lane)
    if not isinstance(cur, dict):
        cur = {}
        # migrate s2 top-level keys
        if lane == "s2":
            for k in ("last_refill_at", "last_ops_alert_at", "last_sync_at"):
                if state.get(k) and not cur.get(k):
                    cur[k] = state[k]
        lanes[lane] = cur
    return cur


def count_followup(vendors: list[Any]) -> int:
    today = date.today()
    n = 0
    for v in vendors:
        if not isinstance(v, dict):
            continue
        st = str(v.get("status") or "")
        if st == "replied":
            n += 1
            continue
        if st != "contacted":
            continue
        ca = str(v.get("contacted_at") or "")[:10]
        if not ca:
            continue
        try:
            sent = date.fromisoformat(ca)
        except ValueError:
            continue
        if (today - sent).days >= 7:
            n += 1
    return n


def contacted_today(vendors: list[Any]) -> int:
    today = date.today().isoformat()
    n = 0
    for v in vendors:
        if not isinstance(v, dict):
            continue
        if str(v.get("status") or "") not in {"contacted", "replied"}:
            continue
        if str(v.get("contacted_at") or "")[:10] == today:
            n += 1
    return n


def last_contacted_date(vendors: list[Any]) -> date | None:
    latest: date | None = None
    for v in vendors:
        if not isinstance(v, dict):
            continue
        if str(v.get("status") or "") not in {"contacted", "replied"}:
            continue
        ca = str(v.get("contacted_at") or "")[:10]
        if not ca:
            continue
        try:
            d = date.fromisoformat(ca)
        except ValueError:
            continue
        if latest is None or d > latest:
            latest = d
    return latest


def assess_s2() -> dict[str, Any]:
    data = load_s2()
    settings = data.get("settings") or {}
    phase, daily = outreach_phase_settings(settings)
    pending = s2_next_pending(limit=max(daily * 7, daily))
    summ = s2_summary(data)
    by = summ.get("by_status") or {}
    vendors = list(data.get("vendors") or [])
    pending_n = int(by.get("pending") or 0) + int(by.get("discovered") or 0)
    return {
        "lane": "s2",
        "phase": phase,
        "daily_limit": daily,
        "queue_ready": len(pending),
        "pending_discovered": pending_n,
        "needs_refill": len(pending) < daily,
        "followup": count_followup(vendors),
        "contacted_today": contacted_today(vendors),
        "contacted_7d": contacted_within(vendors, 7),
        "last_contacted": (
            last_contacted_date(vendors).isoformat()
            if last_contacted_date(vendors)
            else None
        ),
        "by_status": by,
        "total": summ.get("total") or 0,
        "extra": {},
    }


S9_SENDABLE_CHANNELS = frozenset({"email", "web_form"})


def s9_focus_lane() -> str:
    """S9 の送信対象レーン（ボス方針 2026-10-20「緑区 1 社/日」）。空なら全レーン。"""
    return (os.environ.get("JARVIS_S9_FOCUS_LANE", "midori_caramel") or "").strip()


def s9_sendable_focus(
    limit: int, *, exclude: set[str] | frozenset[str] | None = None
) -> list[dict[str, Any]]:
    """送信再開・補給で渡す S9 候補。優先レーンのメール／フォームだけ。

    以前は balanced（北区と緑区の混在）で先頭を渡していたため、daily=1 だと台帳順の
    北区（例: 名古屋駅の FC 店）が毎回選ばれ、方針外として送られず mark 停滞 →
    6時間ごとの送信再開で同じ会社が再投入され続けた（2026-10-27 · 通算6回）。
    """
    lane = s9_focus_lane() or None
    excl = set(exclude or ()) | domain_duplicate_ids(load_s9().get("vendors") or [])
    return [
        normalize_vendor_urls(v)
        for v in s9_next_pending(limit=max(limit * 10, 10) + len(excl), lane=lane)
        if effective_channel(v) in S9_SENDABLE_CHANNELS
        and str(v.get("id") or "") not in excl
    ][:limit]


def assess_s9() -> dict[str, Any]:
    data = load_s9()
    settings = data.get("settings") or {}
    daily = int(settings.get("daily_outreach_limit") or 1)
    if daily < 1:
        daily = 1
    # S9 はメール／フォームでしか送らない。電話のみの行を「送信可能」に数えると、緑区が
    # 電話 18 社だけでも queue_ready>0＝正常と判定し、送れないまま止まっていた（2026-10-24）
    items = [
        v
        for v in s9_next_pending(limit=max(daily * 10, 10), balanced=True)
        if effective_channel(v) in S9_SENDABLE_CHANNELS
    ][: max(daily * 3, daily)]
    # 優先レーン（緑区＝ボス方針 2026-10-20「緑区 1 社/日」）で送れる相手が 0 なら補給が要る
    focus_lane = s9_focus_lane() or "all"
    focus_ready = len(s9_sendable_focus(10))
    summ = s9_summary()
    by = summ.get("by_status") or {}
    vendors = list(data.get("vendors") or [])
    pending_n = int(by.get("pending") or 0) + int(by.get("discovered") or 0)
    return {
        "lane": "s9",
        "phase": None,
        "daily_limit": daily,
        "queue_ready": len(items),
        "focus_lane": focus_lane,
        "focus_ready": focus_ready,
        "pending_discovered": pending_n,
        "needs_refill": len(items) < daily or focus_ready < daily,
        "followup": count_followup(vendors),
        "contacted_today": contacted_today(vendors),
        "contacted_7d": contacted_within(vendors, 7),
        "last_contacted": (
            last_contacted_date(vendors).isoformat()
            if last_contacted_date(vendors)
            else None
        ),
        "by_status": by,
        "total": summ.get("total") or 0,
        "extra": {
            "alive_ok": summ.get("alive_ok"),
            "vacancy_listing_ok": summ.get("vacancy_listing_ok"),
        },
    }


def assess_s4() -> dict[str, Any]:
    data = load_s4()
    settings = data.get("settings") or {}
    daily = int(settings.get("daily_outreach_limit") or data.get("daily_limit") or 2)
    if daily < 1:
        daily = 2
    items = s4_next_for_contact(limit=max(daily * 3, daily), alive_ok_first=True)
    summ = s4_summary()
    by = summ.get("by_status") or {}
    vendors = [v for v in (data.get("vendors") or []) if isinstance(v, dict)]
    pending_n = int(by.get("pending") or 0) + int(by.get("discovered") or 0)
    alive_queue = len(
        [v for v in items if str(v.get("alive_status") or "") == "ok"]
    )
    return {
        "lane": "s4",
        "phase": None,
        "daily_limit": daily,
        "queue_ready": len(items),
        "pending_discovered": pending_n,
        # S4 は探索中心のため「薄い」＝生存OK連絡候補が日次枠未満
        "needs_refill": alive_queue < daily and pending_n < daily,
        "followup": count_followup(vendors),
        "contacted_today": contacted_today(vendors),
        "contacted_7d": contacted_within(vendors, 7),
        "last_contacted": (
            last_contacted_date(vendors).isoformat()
            if last_contacted_date(vendors)
            else None
        ),
        "by_status": by,
        "total": summ.get("total") or 0,
        "extra": {"alive_ok": summ.get("alive_ok"), "alive_queue": alive_queue},
    }


ASSESSORS: dict[str, Callable[[], dict[str, Any]]] = {
    "s2": assess_s2,
    "s4": assess_s4,
    "s9": assess_s9,
}


def find_inbox_refill_requests() -> list[Path]:
    try:
        inbox = folder("inbox_from_grok")
    except Exception:
        return []
    hits: list[Path] = []
    for p in list_queue_files(inbox):
        name_hit = bool(REFILL_NAME_RE.search(p.name))
        body_hit = False
        if not name_hit:
            try:
                text = p.read_text(encoding="utf-8", errors="replace")[:4000]
                body_hit = bool(REFILL_BODY_RE.search(text))
            except Exception:
                body_hit = False
        if name_hit or body_hit:
            hits.append(p)
    return hits


def archive_inbox_files(paths: list[Path], *, dry_run: bool) -> list[str]:
    if not paths:
        return []
    try:
        arch = folder("archive")
    except Exception as e:
        print(f"# archive folder missing: {e}", file=sys.stderr)
        return []
    moved: list[str] = []
    for p in paths:
        dest = arch / p.name
        if dest.exists():
            stem, suf = p.stem, p.suffix
            dest = arch / f"{stem}_archived{suf}"
        if dry_run:
            print(f"# dry-run archive: {p.name} → {dest.name}")
            moved.append(p.name)
            continue
        shutil.move(str(p), str(dest))
        moved.append(p.name)
        print(f"📎 archive refill request: {dest}")
    return moved


def bridge_available() -> bool:
    try:
        outbox_dir_for_target("re")
        return True
    except Exception:
        return False


def _md_payload(text: str) -> dict[str, Any]:
    """MD に載せた束の JSON（読めなければ空）。"""
    i, j = text.find("{"), text.rfind("}")
    if i < 0 or j <= i:
        return {}
    try:
        payload = json.loads(text[i : j + 1])
    except ValueError:
        return {}
    return payload if isinstance(payload, dict) else {}


def _bundle_key(payload: dict[str, Any]) -> tuple[Any, ...] | None:
    """束が「同じ中身」かを比べる鍵。社の並び・各社の送り方・今日の上限・S2 は週（batch_id）。

    作成日（day）や文面の差は見ない。社が同じでも経路（メールへ回した等）や残りの上限が変われば別の束。
    S2 は送り手が batch_id の週でキューを持つので、週が替われば同じ並びでも出す。
    """
    vendors = [v for v in (payload.get("vendors") or []) if isinstance(v, dict) and v.get("id")]
    if not vendors:
        return None
    week = re.sub(r"-r\d+$", "", str(payload.get("batch_id") or ""))
    route_keys = ("id", "channel", "contact_url", "contact_email", "email", "route_note")
    return (
        week,
        str(payload.get("daily_limit") or ""),
        tuple(tuple(str(v.get(k) or "") for k in route_keys) for v in vendors),
    )


def find_unprocessed_duplicate(
    out_dir: Path, *, action: str, body: str
) -> tuple[Path, dict[str, Any]] | None:
    """re/ に残る同じ action の最新の版が、これから出す束と同じ中身ならその版を返す（読むだけ）。

    受け手は処理した版を 90_archive へ移す（または名前に _done・末尾に processed:）。残っていれば未処理。
    比べるのは最新の版だけ（A→B→A と変わった時は A をもう一度出す）。読めない時は重複と見なさない。
    """
    key = _bundle_key(_md_payload(body))
    if key is None:
        return None
    lane = action[:2].upper()
    try:
        files = sorted((p for p in out_dir.glob("*.md") if f"_{lane}" in p.name), reverse=True)
    except OSError:
        return None
    for p in files:
        try:
            text = p.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as e:
            print(f"# outbox 前の版を読めず重複の確認をしない: {p.name}: {type(e).__name__}", file=sys.stderr)
            return None
        head = text.split("\n---\n", 1)[0].splitlines()
        if f"action: {action}" not in [x.strip() for x in head]:
            continue
        if p.stem.endswith("_done") or re.search(r"^processed:", text, re.M):
            return None  # 最新の版は処理済み
        old = _md_payload(text)
        return (p, old) if _bundle_key(old) == key else None
    return None


def write_outbox_md(
    *,
    action: str,
    title: str,
    body: str,
    dry_run: bool,
    priority: str = "high",
) -> dict[str, Any]:
    day = now_jst().strftime("%Y-%m-%d")
    hm = now_jst().strftime("%H%M")
    name = f"{day}_{hm}_{sanitize_title(title)}.md"
    try:
        out_dir = outbox_dir_for_target("re")
    except Exception as e:
        return {"ok": False, "error": f"outbox unavailable: {e}"}
    dup = find_unprocessed_duplicate(out_dir, action=action, body=body)
    if dup:
        # 受け手が処理しないまま同じ物が積まれるのを止める（2026-12-25）。前の版は動かさない。
        # ok=True なので呼び出し側は従来どおり「渡した」と数え、2日で保留→次の社へ進む
        old_path, old_payload = dup
        print(f"📎 outbox 追加なし: 同じ中身の未処理の版あり {old_path.name}")
        return {
            "ok": True,
            "skipped": True,
            "duplicate": True,
            "path": str(old_path),
            "existing_batch_id": str(old_payload.get("batch_id") or ""),
            "reason": f"同じ中身の未処理の版あり: {old_path.name}",
        }
    path = out_dir / name
    text = (
        f"# Jarvis → Grok\n"
        f"target: re\n"
        f"priority: {priority}\n"
        f"action: {action}\n"
        f"title: {title}\n"
        f"---\n"
        f"{body}\n"
    )
    if dry_run:
        print(f"# dry-run outbox → {path}")
        print(text[:600] + ("…" if len(text) > 600 else ""))
        return {"ok": True, "dry_run": True, "path": str(path)}
    path.write_text(text, encoding="utf-8")
    print(f"📎 refill outbox: {path}")
    return {"ok": True, "path": str(path)}


def s2_next_batch_id(lst: dict[str, Any], now: datetime | None = None) -> str:
    """今週まだバッチが無ければ ISO 週、あれば `-r2` 以降（週途中の追加バッチ）。"""
    now = now or now_jst()
    week = now.astimezone(JST).isocalendar()
    base = f"{week[0]}-W{week[1]:02d}"
    last_id = str(lst.get("last_batch_id") or "")
    if not last_id and not s2_weekly_rollover_due(lst.get("last_refill_at"), now):
        last_id = base  # 記録前の今週バッチ（旧版）が既にある
    if not last_id.startswith(base):
        return base
    m = re.search(r"-r(\d+)$", last_id)
    return f"{base}-r{(int(m.group(1)) if m else 1) + 1}"


def write_s2_refill(
    *,
    dry_run: bool,
    exclude: set[str] | None = None,
    batch_id: str | None = None,
    prefer: set[str] | None = None,
    first: list[str] | None = None,
) -> dict[str, Any]:
    payload = build_batch_week_payload(
        batch_days=7, exclude_ids=exclude, batch_id=batch_id, prefer_ids=prefer,
        first_ids=first,
    )
    if not payload.get("vendors"):
        return {
            "ok": False,
            "skipped": True,
            "reason": "s2_batch: 渡していない送信候補0件（探索・台帳追加が必要）",
        }
    kickoff = grok_weekly_kickoff(payload)
    kickoff = re.sub(
        r"キュー残り0または不足: [^\n]*?へ Jarvis で --batch-week --grok-kickoff 再生成を依頼（Instructions §週次バッチ）",
        "キュー残り0または不足: 部長ボックスへの再依頼は不要。"
        "516／Jarvis の自律 refill（stall runner）を待つ。"
        "2営業日空いたら Slack #ops を確認",
        kickoff,
    )
    batch_id = str(payload.get("batch_id") or "")
    if "-r" in batch_id:
        kickoff = (
            f"【追加バッチ · {batch_id}】前のバッチで送信が止まったため、"
            "このバッチに切り替えてください。"
            "前のバッチで渡したが送られていない社（--mark なし）はこのバッチに戻してあります。"
            "送った社（--mark あり）と保留中の社は除いてあります。\n\n" + kickoff
        )
    released_in = [i for i in (first or []) if i in {str(v.get("id") or "") for v in payload.get("vendors") or []}]
    if released_in:
        kickoff = (
            f"【保留の出口】「送って」と答えた {len(released_in)} 社を先頭に置きました（先に送る）。\n\n"
            + kickoff
        )
    kickoff = (
        S2_SENDER_NOTE
        + "\n定型フォームはオーナーの了承なしで送る（2026-11-17 オーナー）。"
        "止めるのは懸念がある時だけ（同じ社へ2回目以降・誤字脱字・窓口が違う等）。"
        "止めた社は「社名・何が気になるか・どうすれば送れるか」を1行ずつ書く"
        "（「安全確認を通らなかった」だけは不可）。\n"
        + DAILY_TOTAL_RULE
        + "\n\n"
        + kickoff
    )
    body = kickoff + "\n\n" + json.dumps(payload, ensure_ascii=False, indent=2)
    title = f"S2週次バッチ_{batch_id}_自律refill"
    out = write_outbox_md(action="s2_batch", title=title, body=body, dry_run=dry_run)
    # 出さなかった時は、箱に残っている版の番号のまま（-rN を進めない）
    out["batch_id"] = out.get("existing_batch_id") or batch_id
    out["vendors"] = len(payload.get("vendors") or [])
    out["vendor_ids"] = [str(v.get("id") or "") for v in payload.get("vendors") or []]
    return out


def write_s9_refill(
    *, dry_run: bool, exclude: set[str] | None = None, first: list[str] | None = None
) -> dict[str, Any]:
    items = _with_first("s9", s9_sendable_focus(2, exclude=exclude), first, 2, exclude=exclude)
    if not items:
        return {
            "ok": False,
            "skipped": True,
            "reason": f"s9_precheck: 優先レーン {s9_focus_lane() or 'all'} で送れる候補0件（探索・台帳追加が必要）",
        }
    payload = {
        "ok": True,
        "mode": "s9_precheck",
        "count": len(items),
        "focus_lane": s9_focus_lane() or "all",
        "vendors": items,
        "note": (
            "自律 refill。再依頼不要。"
            "本日分で事前確認メール下書き〜送信（ゲート遵守）。"
        ),
    }
    body = (
        "【S9 事前確認キュー · 自律 refill】\n"
        + S9_SENDER_NOTE
        + "\n"
        "優先レーン（既定: 緑区）のメール／フォーム候補のみ。キュー不足時の再依頼 MD は不要"
        "（516／stall runner が補給）。2営業日空いたら Slack #ops。\n\n"
        + json.dumps(payload, ensure_ascii=False, indent=2)
    )
    out = write_outbox_md(
        action="s9_precheck",
        title="S9事前確認_自律refill",
        body=body,
        dry_run=dry_run,
    )
    out["vendors"] = len(items)
    out["vendor_ids"] = [str(v.get("id") or "") for v in items]
    out["batch_id"] = f"s9-{date.today().isoformat()}"
    return out


def s4_sendable(limit: int, *, exclude: set[str] | None = None) -> list[dict[str, Any]]:
    """S4 の連絡候補（保留中・同ドメイン接触済みの疑いを除く）。"""
    excl = set(exclude or ()) | domain_duplicate_ids(load_s4().get("vendors") or [])
    return [
        normalize_vendor_urls(v)
        for v in s4_next_for_contact(limit=limit + len(excl), alive_ok_first=True)
        if str(v.get("id") or "") not in excl
    ][:limit]


def write_s4_refill(
    *, dry_run: bool, exclude: set[str] | None = None, first: list[str] | None = None
) -> dict[str, Any]:
    items = _with_first("s4", s4_sendable(4, exclude=exclude), first, 4, exclude=exclude)
    payload = {
        "ok": True,
        "mode": "s4_alive_queue",
        "count": len(items),
        "vendors": items,
        "note": (
            "生存OK優先の連絡候補。探索は別途可。"
            "再依頼不要（stall runner 補給）。"
        ),
    }
    body = (
        "【S4 修繕生存キュー · 自律 refill】\n"
        "alive_ok 優先の連絡候補。再依頼 MD は不要。"
        "2営業日空いたら Slack #ops。\n\n"
        + json.dumps(payload, ensure_ascii=False, indent=2)
    )
    out = write_outbox_md(
        action="s4_queue",
        title="S4修繕生存キュー_自律refill",
        body=body,
        dry_run=dry_run,
    )
    out["vendors"] = len(items)
    # S4 の補給は offers に数えない（従来どおり）。「戻す」印を消すためだけに渡した id を残す
    out["given_ids"] = [str(v.get("id") or "") for v in items]
    out["batch_id"] = f"s4-{date.today().isoformat()}"
    return out


def _with_first(
    lane: str,
    items: list[dict[str, Any]],
    first: list[str] | None,
    limit: int,
    *,
    exclude: set[str] | None = None,
) -> list[dict[str, Any]]:
    """「送って」と答えた社（保留の出口）を先頭に足す。合計は limit 社まで。

    入れるのは released_insertable を通った社だけ（台帳で未送信・重複の疑いでない・S9 はメール／フォーム）。
    exclude（保留中の社）も通す。
    """
    if not first:
        return items[:limit]
    ok = set(released_insertable(lane, list(first), extra_exclude=exclude))
    rows = {str(v.get("id") or ""): v for v in pending_vendors(lane, ok)}
    head = [normalize_vendor_urls(rows[i]) for i in first if i in rows][:limit]
    ids = {str(v.get("id") or "") for v in head}
    rest = [v for v in items if str(v.get("id") or "") not in ids]
    return (head + rest)[:limit]


def write_s2_release_addon(
    *,
    dry_run: bool,
    first: list[str],
    exclude: set[str] | None = None,
    lst: dict[str, Any] | None = None,
    sent_today: int = 0,
) -> dict[str, Any]:
    """S2 の保留の出口だけの追加分（今のバッチは置き換えない）。台帳で今日送った数は上限から引く。

    追加バッチ（-r2）にすると「渡したが印がまだ無い社」も先頭に戻り、今日送った社への二重送信の道になる
    （PR #1129 点検）。ここでは「送って」と答えた社だけを渡す。
    """
    data = load_s2()
    _, daily = outreach_phase_settings(data.get("settings") or {})
    daily = max(daily - int(sent_today or 0), 0)
    if not daily:
        return {
            "ok": False,
            "skipped": True,
            "reason": f"保留の出口: 今日は上限まで送信済み（{int(sent_today or 0)}社）",
        }
    items = _with_first("s2", [], first, daily, exclude=set(exclude or ()))
    if not items:
        return {"ok": False, "skipped": True, "reason": "保留の出口: 束に入れられる社が無い"}
    vendors = [_slim_vendor_for_kick(v, "s2") for v in items]
    cur = str((lst or {}).get("last_batch_id") or "今のバッチ")
    payload = {
        "ok": True,
        "mode": "s2_release",
        "lane": "s2",
        "day": date.today().isoformat(),
        "daily_limit": daily,
        "daily_limit_counts": "sent",
        "count": len(vendors),
        "vendors": vendors,
    }
    body = (
        "【S2 保留の出口 · 追加分】\n"
        + S2_SENDER_NOTE
        + "\n"
        f"「送って」と答えた {len(vendors)} 社です。{cur} はそのまま使い、この社を先頭で送ってください。\n"
        + DAILY_TOTAL_RULE
        + "\n"
        + FORM_BLOCK_RULES.lstrip("- ")
        + "\n完了後: 部長日報に --mark 行を集約。\n\n"
        + json.dumps(payload, ensure_ascii=False, indent=2)
    )
    out = write_outbox_md(
        action="s2_release",
        title="S2送信再開_保留の出口",
        body=body,
        dry_run=dry_run,
        priority="high",
    )
    out["vendors"] = len(vendors)
    out["vendor_ids"] = [str(v.get("id") or "") for v in vendors]
    out["batch_id"] = f"s2-release-{date.today().isoformat()}"
    out["mode"] = "release"
    return out


REFILLERS: dict[str, Callable[..., dict[str, Any]]] = {
    "s2": write_s2_refill,
    "s4": write_s4_refill,
    "s9": write_s9_refill,
}


def ledger_ok(lane: str) -> bool:
    """台帳が読めるか。S2/S9 は段階2で Supabase 正本（JARVIS_VENDOR_LEDGER_BACKEND=supabase）なら常に可。"""
    if lane == "s2":
        import jarvis_kurashift_vendor_list as m

        if m.ledger_db_mode():
            return True
    elif lane == "s9":
        import jarvis_kurashift_mgmt_vendor_list as m

        if m.ledger_db_mode():
            return True
    path = {"s2": S2_LIST, "s4": S4_LIST, "s9": S9_LIST}.get(lane) or LANE_CFG[lane]["list_path"]
    return Path(path).is_file()


def run_sync(script: Path, *, dry_run: bool) -> dict[str, Any]:
    if not script.is_file():
        return {"ok": False, "error": f"missing {script.name}"}
    if dry_run:
        print(f"# dry-run {script.name} --apply")
        return {"ok": True, "dry_run": True}
    cmd = [str(PY if PY.is_file() else sys.executable), str(script), "--apply"]
    r = subprocess.run(
        cmd, cwd=str(REPO), env=os.environ.copy(), capture_output=True, text=True
    )
    if r.stdout:
        print(r.stdout.rstrip())
    if r.returncode != 0:
        if r.stderr:
            print(r.stderr.rstrip(), file=sys.stderr)
        return {"ok": False, "returncode": r.returncode}
    return {"ok": True}


def post_slack(*, channel: str, text: str, dry_run: bool) -> dict[str, Any]:
    if dry_run:
        print(f"# dry-run slack #{channel}\n{text[:800]}")
        return {"ok": True, "dry_run": True, "channel": channel}
    if not SLACK_POST.is_file():
        return {"ok": False, "error": "slack post script missing"}
    cmd = [
        str(PY if PY.is_file() else sys.executable),
        str(SLACK_POST),
        "--channel",
        channel,
        "--text",
        text,
        "--username",
        "516 業者開拓フォロー",
        "--agent",
        "516",
    ]
    r = subprocess.run(
        cmd, cwd=str(REPO), env=os.environ.copy(), capture_output=True, text=True
    )
    if r.stdout:
        print(r.stdout.rstrip())
    if r.returncode != 0:
        if r.stderr:
            print(r.stderr.rstrip(), file=sys.stderr)
        return {"ok": False, "returncode": r.returncode, "channel": channel}
    return {"ok": True, "channel": channel}


def push_sync_meta(key: str, summary: dict[str, Any], *, dry_run: bool) -> None:
    if dry_run:
        print(f"# dry-run sync_meta {key}")
        return
    url = (os.environ.get("JARVIS_SUPABASE_URL") or "").strip()
    skey = (os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not url or not skey:
        print("# sync_meta skip: JARVIS_SUPABASE_* missing", file=sys.stderr)
        return
    try:
        from supabase import create_client

        sb = create_client(url, skey)
        now = now_iso()
        sb.table("sync_meta").upsert(
            {
                "key": key,
                "value": json.dumps(summary, ensure_ascii=False),
                "updated_at": now,
            },
            on_conflict="key",
        ).execute()
        print(f"📎 sync_meta upserted: {key}")
    except Exception as e:
        print(f"# sync_meta upsert failed: {e}", file=sys.stderr)


OPS_ALERT_META_KEY = "vendor_outreach_ops_alert"
# 🔴 は同じ状態で毎日鳴らさない（3日に1回まで）
OPS_ALERT_COOLDOWN_HOURS = 72


def _sb_client():
    url = (os.environ.get("JARVIS_SUPABASE_URL") or "").strip()
    skey = (os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not url or not skey:
        return None
    try:
        from supabase import create_client

        return create_client(url, skey)
    except Exception as e:
        print(f"# supabase client failed: {e}", file=sys.stderr)
        return None


def fetch_shared_ops_alerts() -> dict[str, str]:
    """Mac と GHA で共有する ops 通知時刻（lane → ISO）。

    GHA は毎回まっさらな state で動くため、ローカル state だけでは
    同じ日に Mac と GHA が同じ #ops を2回出していた（2026-10-26 S9）。
    """
    sb = _sb_client()
    if sb is None:
        return {}
    try:
        res = (
            sb.table("sync_meta")
            .select("value")
            .eq("key", OPS_ALERT_META_KEY)
            .limit(1)
            .execute()
        )
        rows = getattr(res, "data", None) or []
        if not rows:
            return {}
        val = rows[0].get("value")
        data = json.loads(val) if isinstance(val, str) else (val or {})
        return {str(k): str(v) for k, v in data.items() if v} if isinstance(data, dict) else {}
    except Exception as e:
        print(f"# shared ops alert fetch failed: {e}", file=sys.stderr)
        return {}


def remember_shared_ops_alert(lane: str, at_iso: str, *, dry_run: bool) -> None:
    if dry_run:
        return
    cur = fetch_shared_ops_alerts()
    cur[lane] = at_iso
    push_sync_meta(OPS_ALERT_META_KEY, cur, dry_run=False)


def shared_ops_alert_recent(lane: str, shared: dict[str, str]) -> bool:
    last = parse_iso(shared.get(lane))
    return bool(
        last
        and (datetime.now(timezone.utc) - last)
        < timedelta(hours=OPS_ALERT_COOLDOWN_HOURS)
    )


MARK_IMPORT_META_KEY = "vendor_mark_import"


def fetch_shared_mark_import_last_run() -> str | None:
    """日報メール取込（--mark）の最終実行時刻（Mac が sync_meta に置く）。読めなければ None。"""
    sb = _sb_client()
    if sb is None:
        return None
    try:
        res = (
            sb.table("sync_meta")
            .select("value")
            .eq("key", MARK_IMPORT_META_KEY)
            .limit(1)
            .execute()
        )
        rows = getattr(res, "data", None) or []
        if not rows:
            return None
        val = rows[0].get("value")
        data = json.loads(val) if isinstance(val, str) else (val or {})
        if isinstance(data, dict) and data.get("last_run_at"):
            return str(data["last_run_at"])
    except Exception as e:
        print(f"# shared mark import fetch failed: {e}", file=sys.stderr)
    return None


def remember_mark_import(last_run_at: str, *, dry_run: bool = False) -> None:
    """取込が走った時刻を sync_meta に置く（GHA の見守りが取込待ちを赤にしないため）。"""
    if not last_run_at:
        return
    push_sync_meta(MARK_IMPORT_META_KEY, {"last_run_at": last_run_at}, dry_run=dry_run)


def mark_import_cutoff(
    *, path: Path | None = None, now: datetime | None = None
) -> date | None:
    """日報メール取込で台帳に反映済みとみなせる最後の日（JST）。

    取込は朝に走るので、取込日の当日分（朝以降の送信）はまだ入っていない＝前日までが反映済み。
    取込の状態が読めない・取込が MARK_IMPORT_MAX_AGE_HOURS より古い（取込が止まっている）ときは None
    （取込待ちとして赤を止めない＝従来どおりの判定）。
    """
    use_shared = path is None
    path = path or MARK_IMPORT_STATE_PATH
    now = now or datetime.now(timezone.utc)
    last: datetime | None = None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            last = parse_iso(data.get("last_run_at"))
    except (OSError, ValueError):
        last = None
    if use_shared:
        # GHA は Mac の取込状態ファイルを持たない。sync_meta の取込時刻を見る（2026-12-29:
        # GHA の夜の見守りが取込前の台帳だけ見て、送信済みの S2 を「送信が止まっています」と赤にした）
        shared = parse_iso(fetch_shared_mark_import_last_run())
        if shared and (last is None or shared > last):
            last = shared
    if not last:
        return None
    if now - last > timedelta(hours=MARK_IMPORT_MAX_AGE_HOURS) or last > now + timedelta(minutes=5):
        return None
    return last.astimezone(JST).date() - timedelta(days=1)


def stale_marks_import_pending(
    q: dict[str, Any],
    *,
    threshold_days: int | None = None,
    lane: str | None = None,
    import_cutoff: date | None = None,
) -> str:
    """停滞に見えるが、日報メール取込の後に出た送信が未取込なだけかもしれないときの理由文（🟡）。"""
    if import_cutoff is None:
        return ""
    if not stale_marks_reason(q, threshold_days=threshold_days, lane=lane):
        return ""
    if stale_marks_reason(
        q, threshold_days=threshold_days, lane=lane, import_cutoff=import_cutoff
    ):
        return ""
    after = import_cutoff + timedelta(days=1)
    return (
        f"最終 contacted {q.get('last_contacted') or '—'}・"
        f"{after.month}/{after.day}以降の送信は日報メール取込待ち（次の朝の取込で確認）"
    )


def stale_marks_reason(
    q: dict[str, Any],
    *,
    threshold_days: int | None = None,
    lane: str | None = None,
    import_cutoff: date | None = None,
) -> str:
    """送信停滞の理由文（空なら停滞なし）。補給・再開キックの起点に使う（通知は health_rating の red のみ）。

    threshold_days 指定（env/state の上書き）があれば「その平日数以上」。
    無ければレーン別の目安（HEALTH_RULES.yellow_gap）を「超えたら」。送信しないレーン(S4)は常に空。

    import_cutoff（mark_import_cutoff の結果）を渡すと、停滞の数え終わりを「取込で反映済みの日」までにする。
    取込の後に出た送信（--mark 行は日報メールに出ているが台帳へは次の朝の取込で入る）を
    送信なしと数えない（続く赤の決まり②: 見張りの判定ずれは赤にしない。2026-12-22）。
    本当に送信が無く、取込も走っている場合は数え終わりまでに目安を超えるので従来どおり停滞。
    """
    rule = HEALTH_RULES.get(lane or "") if lane else None
    if threshold_days is not None:
        thr, strict = threshold_days, False
    elif rule is not None:
        if rule["yellow_gap"] is None:
            return ""
        thr, strict = int(rule["yellow_gap"]), True
    else:
        thr, strict = STALE_MARK_BUSINESS_DAYS_DEFAULT, False
    last_c = q.get("last_contacted")
    if last_c:
        try:
            lc = date.fromisoformat(str(last_c))
            end = date.today()
            if import_cutoff is not None and import_cutoff < end:
                end = import_cutoff
            gap = lane_gap_days(lane, lc, end)
            over = gap > thr if strict else gap >= thr
            if over and int(q.get("contacted_today") or 0) == 0:
                w = lane_day_word(lane)
                return (
                    f"最終 contacted から{w}{gap}日"
                    f"（目安{thr}{w or '日'}）・本日 mark なし（{last_c}）"
                )
        except ValueError:
            return ""
    elif q.get("needs_refill") and (q.get("total") or 0) > 0:
        return "送信可能キュー不足かつ contacted 履歴なし"
    return ""


def should_ops_alert(
    *,
    q: dict[str, Any],
    lst: dict[str, Any],
    bridge_ok: bool,
    skip_refill: bool = False,
    threshold_days: int | None = None,
    lane: str = "s2",
    import_cutoff: date | None = None,
) -> tuple[bool, str]:
    """#ops に出すのは 🔴（オーナーの判断・対応が要るとき）だけ。🟡 は週次まとめに出す。"""
    health, reason = health_rating(
        lane, q, bridge_ok=bridge_ok or skip_refill, import_cutoff=import_cutoff
    )
    if threshold_days is not None:
        # 上書き指定（運用で閾値を締めたいとき）は従来どおり停滞も通知対象にする
        stale = stale_marks_reason(
            q, threshold_days=threshold_days, lane=lane, import_cutoff=import_cutoff
        )
        if stale:
            health, reason = "red", stale
    if health != "red":
        return False, ""
    last_ops = parse_iso(lst.get("last_ops_alert_at"))
    if last_ops and (datetime.now(timezone.utc) - last_ops) < timedelta(
        hours=OPS_ALERT_COOLDOWN_HOURS
    ):
        return False, ""
    return True, reason


def _slim_vendor_for_kick(v: dict[str, Any], lane: str = "") -> dict[str, Any]:
    keys = (
        "id",
        "name",
        "area",
        "prefecture",
        "city",
        "url",
        "contact_url",
        "channel",
        "contact_email",
        "email",
        "phone",
        "status",
        "list_region",
        "alive_status",
    )
    out = {k: v.get(k) for k in keys if v.get(k) not in (None, "")}
    # 電話の道はやめた（2026-12-23・S2/S9 だけ）。channel=phone でもメールの宛先があれば email で渡す
    if lane in ("s2", "s9"):
        ch = effective_channel(v)
        if ch:
            out["channel"] = ch
    # フォームの止まりでメールへ回した社は、その印を送り手に渡す（フォームを開き直さない）
    route = [
        seg.strip()
        for seg in str(v.get("notes") or "").split(" | ")
        if any(t in seg for t in FORM_REROUTE_TAGS)
    ]
    if route:
        out["route_note"] = route[-1]
    return out


def s9_daily_handoff_due(
    lst: dict[str, Any], q: dict[str, Any], *, today: date | None = None
) -> str:
    """S9 の本日分をまだ渡していない平日なら理由文（渡す）。渡さない時は空。

    S9 は平日だけ送る（土日は送らない）。送れる候補が無い・今日の上限まで送った・
    今日すでに誰かを渡した（送信再開・保留の出口など）日は渡さない。
    """
    today = today or now_jst().date()
    if today.weekday() >= 5:
        return ""
    if int(q.get("queue_ready") or 0) <= 0:
        return ""
    if int(q.get("contacted_today") or 0) >= max(1, int(q.get("daily_limit") or 1)):
        return ""
    ds = today.isoformat()
    if str(lst.get("release_forced_day") or "") == ds:
        return ""
    last_resume = parse_iso(lst.get("last_send_resume_at"))
    if last_resume and last_resume.astimezone(JST).date() == today:
        return ""
    for o in (lst.get("offers") or {}).values():
        if isinstance(o, dict) and ds in (o.get("days") or []):
            return ""
    return f"今日（{ds}）の S9 の受け渡しがまだ無い"


def write_send_resume(
    lane: str,
    *,
    dry_run: bool,
    exclude: set[str] | None = None,
    first: list[str] | None = None,
    sent_today: int = 0,
) -> dict[str, Any]:
    """キュー充足なのに mark 停滞 → 本日分だけ送る kickoff（週次バッチの再投下ではない）。

    2026-12-18 決まり1: 上限は「送れた数」。候補は上限の2倍（補欠つき）渡し、送れた数が上限に届いたら止める。
    上限は束ごとでなく日ごと（全部の束の合計）。sent_today（台帳で今日送った数）は上限から引く。
    """
    daily = 3
    vendors: list[dict[str, Any]] = []
    action = f"{lane}_send_resume"
    if lane == "s2":
        data = load_s2()
        settings = data.get("settings") or {}
        _, daily = outreach_phase_settings(settings)
        daily = max(daily - int(sent_today or 0), 0)
        cand = daily_candidate_limit(daily) if daily else 0
        excl = set(exclude or ()) | domain_duplicate_ids(data.get("vendors") or [])
        vendors = [
            _slim_vendor_for_kick(v, lane)
            for v in _with_first(
                "s2",
                [
                    normalize_vendor_urls(v)
                    for v in s2_next_pending(limit=cand * 4 + len(excl))
                    if str(v.get("id") or "") not in excl
                ],
                first,
                cand,
                exclude=excl,
            )
        ][:cand]
        how = (
            f"本日分は送れた数で **{daily}社** まで。候補 {len(vendors)} 社を上から順に定型テンプレで Web／メール送信し、"
            f"送れた数が {daily} 社になったら止める（残りは補欠。skip・失敗は数えず次の社へ）。"
            "各社 `--mark ID --status contacted|skip` を報告。"
            "週次バッチ JSON の再読は不要（キュー先頭から本日分のみ）。"
        )
    elif lane == "s9":
        data = load_s9()
        settings = data.get("settings") or {}
        daily = int(settings.get("daily_outreach_limit") or 2)
        if daily < 1:
            daily = 1
        daily = max(daily - int(sent_today or 0), 0)
        cand = daily_candidate_limit(daily) if daily else 0
        vendors = [
            _slim_vendor_for_kick(v, lane)
            for v in _with_first(
                "s9", s9_sendable_focus(cand, exclude=exclude), first, cand, exclude=exclude
            )
        ] if cand else []
        how = (
            f"本日分は送れた数で **{daily}社** まで。候補 {len(vendors)} 社を上から順に事前確認メール（定型）で送り、"
            f"送れた数が {daily} 社になったら止める（残りは補欠）。"
            "`--mark ID --status contacted|skip` を報告。"
            "キュー補給（s9_precheck）の再投下待ちではない。"
        )
    elif lane == "s4":
        data = load_s4()
        settings = data.get("settings") or {}
        daily = int(settings.get("daily_outreach_limit") or data.get("daily_limit") or 2)
        if daily < 1:
            daily = 2
        daily = max(daily - int(sent_today or 0), 0)
        cand = daily_candidate_limit(daily) if daily else 0
        vendors = [
            _slim_vendor_for_kick(v, lane)
            for v in _with_first(
                "s4", s4_sendable(cand, exclude=exclude), first, cand, exclude=exclude
            )
        ] if cand else []
        how = (
            f"本日分は送れた数で **{daily}社** まで（生存OK優先）。候補 {len(vendors)} 社を上から順に定型連絡し、"
            f"送れた数が {daily} 社になったら止める（残りは補欠）。"
            "`--mark` を報告。探索レポートだけでは mark にならない。"
        )
    else:
        return {"ok": False, "error": f"unknown lane {lane}"}

    if not daily:
        return {
            "ok": False,
            "skipped": True,
            "reason": f"send_resume: 今日は上限まで送信済み（{int(sent_today or 0)}社）",
            "mode": "send_resume",
        }
    if not vendors:
        return {
            "ok": False,
            "skipped": True,
            "reason": "send_resume: 本日候補0件（保留中の社を除くと送る先なし）",
            "mode": "send_resume",
        }

    payload = {
        "ok": True,
        "mode": "send_resume",
        "lane": lane,
        "day": date.today().isoformat(),
        "daily_limit": daily,
        "daily_limit_counts": "sent",
        "daily_candidates": len(vendors),
        "count": len(vendors),
        "vendors": vendors,
        "note": (
            "516 stall: mark 停滞のため本日送信を再開。"
            "キューは足りている。週次 refill ではなく **今日の送信＋mark** が本線。"
        ),
    }
    body = (
        f"【{lane.upper()} 送信再開 · 本日分】\n"
        + (LANE_SENDER_NOTE[lane] + "\n" if lane in LANE_SENDER_NOTE else "")
        + "発信: 516／jarvis_vendor_outreach_stall_runner（stale_marks）。\n"
        f"{how}\n"
        f"{DAILY_TOTAL_RULE}\n"
        "定型フォーム・定型メールはオーナーの了承なしで送る（2026-11-17 オーナー）。\n"
        "止めるのは懸念がある時だけ（同じ社へ2回目以降・誤字脱字・窓口が違う等）。\n"
        "止めた社は「社名・何が気になるか・どうすれば送れるか」を1行ずつ部長日報に書く"
        "（「安全確認を通らなかった」だけは不可）。\n"
        + FORM_BLOCK_RULES.lstrip("- ")
        + "\n完了後: 部長日報に --mark 行を集約。\n\n"
        + json.dumps(payload, ensure_ascii=False, indent=2)
    )
    out = write_outbox_md(
        action=action,
        title=f"{lane.upper()}送信再開_本日分",
        body=body,
        dry_run=dry_run,
        priority="high",
    )
    out["vendors"] = len(vendors)
    out["vendor_ids"] = [str(v.get("id") or "") for v in vendors]
    out["batch_id"] = f"{lane}-resume-{date.today().isoformat()}"
    out["mode"] = "send_resume"
    return out


def s2_weekly_rollover_due(last_refill_at: str | None, now: datetime | None = None) -> bool:
    """S2 週次バッチ（batch_id=ISO週）が今週分まだ出ていないか。

    部長は batch_id の週単位でキューを持つため、前週バッチの残りが台帳上に残っていても
    月曜以降は「今週のバッチ未着・送信先なし」になる（2026-10-27 W44 未着）。
    キュー不足だけを補給条件にしていたので、週が替わってもバッチが出なかった。
    """
    last = parse_iso(last_refill_at)
    if last is None:
        return True
    cur = (now or now_jst()).astimezone(JST).isocalendar()[:2]
    return last.astimezone(JST).isocalendar()[:2] != cur


def s2_batch_spent(
    lst: dict[str, Any], daily_limit: int, now: datetime | None = None
) -> str:
    """最後に渡した S2 の束を、日ごとの候補数（上限の2倍）で使い切った日なら理由を返す。

    2026-12-24: 束（W52-r2）が27社しかなく、1日12社ずつ試して3日目に「未試行0社」になったが、
    台帳の未送信は42社あるので queue_ready は足りて見え、印の取込待ちで停滞判定も保留され、
    週替わりまで次の束が出なかった（12/25 S2 0社・アイテム541）。
    渡した日を1日目として ceil(束の社数 / 1日の候補数) 日たったら使い切りとみなす。
    7日分ある束（週次の満杯）は週替わりに任せる。束の社数の記録が無い時（旧版）は判定しない。
    """
    size = int(lst.get("last_batch_size") or 0)
    last = parse_iso(lst.get("last_refill_at"))
    if size <= 0 or last is None or daily_limit <= 0:
        return ""
    cand = daily_candidate_limit(daily_limit)
    if size >= 7 * cand:
        return ""
    days = -(-size // cand)
    given = last.astimezone(JST).date()
    today = (now or now_jst()).astimezone(JST).date()
    if (today - given).days < days:
        return ""
    return f"束 {lst.get('last_batch_id') or '—'} {size}社を1日{cand}社で{days}日分使い切り（{given.isoformat()} に渡した）"


# ---------------------------------------------------------------------------
# 渡した社の記録（offers）: 同じ社の再投入ループを止める
# ---------------------------------------------------------------------------

OFFER_FILE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})_(\d{4})_(S2週次バッチ|S2送信再開|S9送信再開|S9事前確認|S4送信再開)")


def lane_offers(lst: dict[str, Any]) -> dict[str, dict[str, Any]]:
    offers = lst.get("offers")
    if not isinstance(offers, dict):
        offers = {}
        lst["offers"] = offers
    return offers


def record_offers(
    lst: dict[str, Any],
    ids: list[str],
    *,
    via: str,
    at: datetime | None = None,
) -> None:
    """vendor id を「送り手に渡した」として記録（同じ日の重複は数えない）。"""
    at = at or datetime.now(timezone.utc)
    day = at.astimezone(JST).date().isoformat()
    offers = lane_offers(lst)
    for vid in ids:
        if not vid:
            continue
        o = offers.get(vid)
        if not isinstance(o, dict):
            o = {"count": 0, "days": [], "via": []}
            offers[vid] = o
        days = list(o.get("days") or [])
        if day not in days:
            days.append(day)
            o["count"] = int(o.get("count") or 0) + 1
        o["days"] = days[-10:]
        vias = list(o.get("via") or [])
        if via not in vias:
            vias.append(via)
        o["via"] = vias[-5:]
        o["last"] = at.isoformat()
        o.setdefault("first", at.isoformat())


def no_reoffer_ids(lst: dict[str, Any], *, now: datetime | None = None) -> set[str]:
    """再投入しない社: OFFER_HOLD_COUNT 回以上渡し、最終から OFFER_HOLD_DAYS 以内。

    猶予中（まだ保留でない）の社と保留中の社の両方。バッチ・送信再開の除外に使う。
    呼び出し側は pending の社だけを候補にするので、mark 済みの社はここに残っても影響しない。
    """
    now = now or datetime.now(timezone.utc)
    out: set[str] = set()
    for vid, o in lane_offers(lst).items():
        if not isinstance(o, dict) or int(o.get("count") or 0) < OFFER_HOLD_COUNT:
            continue
        last = parse_iso(o.get("last"))
        if last and (now - last) < timedelta(days=OFFER_HOLD_DAYS):
            out.add(vid)
    return out


def held_ids(lst: dict[str, Any], *, now: datetime | None = None) -> set[str]:
    """保留: 再投入しない社のうち、最終から猶予時間を過ぎても mark が無い社。

    人の判断待ちではない。送り手が社ごとに止めた理由を書き、理由が無ければ再挑戦で送る。
    """
    now = now or datetime.now(timezone.utc)
    grace = timedelta(hours=OFFER_HOLD_GRACE_HOURS)
    offers = lane_offers(lst)
    return {
        vid
        for vid in no_reoffer_ids(lst, now=now)
        if now - parse_iso(offers[vid].get("last")) >= grace
    }


def returning_ids(lst: dict[str, Any], *, now: datetime | None = None) -> set[str]:
    """前に渡したが送られていない（--mark なし）ので候補に戻す社。

    2026-12-13: 以前は「過去28日に渡した社」を mark の有無に関係なく次のバッチから外していた。
    候補は台帳の pending／discovered だけなので、外れていたのは送られずに戻った社だけで、
    追加バッチ（-r2）や翌週のバッチの候補が痩せていた。送った社（mark あり）は台帳の status が
    変わるので候補に出ない。保留中（no_reoffer_ids）の社はここに含めない。
    呼び出し側は pending の社だけを候補にするので、mark 済みの社がここに残っても影響しない。
    """
    held = no_reoffer_ids(lst, now=now)
    return {vid for vid in lane_offers(lst) if vid not in held}


# ---------------------------------------------------------------------------
# 保留の出口（2026-12-18 4者協議の決まり2）
# ---------------------------------------------------------------------------


def lane_for_vendor_id(vid: str) -> str:
    """vendor id の接頭辞からレーン（mgmt- → s9、repair- → s4、他は s2）。"""
    v = str(vid or "")
    if v.startswith("mgmt-"):
        return "s9"
    if v.startswith("repair-"):
        return "s4"
    return "s2"


def release_holds(
    lst: dict[str, Any], ids: list[str], *, by: str, at: datetime | None = None
) -> list[str]:
    """「送って」と答えた社を保留から外し、次の束の先頭へ戻す印を付ける。

    offers（渡した回数）と #consult 済みの記録を消すので、14 日待ちの対象から外れる。
    実際に束へ入ったら clear_released で印を消す。戻した id を返す。
    受け付けてよいか（保留中か）は呼び出し側（run_release）が release_rejections で確かめる。
    """
    at = at or datetime.now(timezone.utc)
    rel = lst.get("released")
    if not isinstance(rel, dict):
        rel = {}
        lst["released"] = rel
    offers = lane_offers(lst)
    consulted = lst.get("held_consulted") if isinstance(lst.get("held_consulted"), dict) else {}
    out: list[str] = []
    for vid in ids:
        vid = str(vid or "").strip()
        if not vid:
            continue
        offers.pop(vid, None)
        consulted.pop(vid, None)
        rel[vid] = {"at": at.isoformat(), "by": by}
        out.append(vid)
    return out


def release_rejections(
    lane: str, lst: dict[str, Any], ids: list[str], *, now: datetime | None = None
) -> dict[str, str]:
    """--release-hold で受け付けない id と理由。保留中（held_ids）か #consult に出した社だけ受け付ける。"""
    held = held_ids(lst, now=now)
    consulted = lst.get("held_consulted") if isinstance(lst.get("held_consulted"), dict) else {}
    bad: dict[str, str] = {}
    for vid in ids:
        if lane_for_vendor_id(vid) != lane:
            bad[vid] = f"レーン違い（この id は {lane_for_vendor_id(vid)}）"
        elif vid not in held and vid not in consulted:
            bad[vid] = "保留中ではない（猶予中・未保留の社は戻さない）"
    return bad


def released_ids(lst: dict[str, Any]) -> list[str]:
    """戻す印の付いた社（答えた順）。"""
    rel = lst.get("released")
    if not isinstance(rel, dict):
        return []
    return [
        vid
        for vid, _ in sorted(
            rel.items(), key=lambda kv: str((kv[1] or {}).get("at") or "") if isinstance(kv[1], dict) else ""
        )
    ]


def drop_released(lst: dict[str, Any], vid: str, reason: str) -> None:
    """戻す印を消し、消した理由を残す（束が出続けないように）。"""
    rel = lst.get("released")
    if isinstance(rel, dict):
        rel.pop(vid, None)
    dropped = lst.get("release_dropped")
    if not isinstance(dropped, dict):
        dropped = {}
        lst["release_dropped"] = dropped
    dropped[vid] = {"at": now_iso(), "reason": reason}
    print(f"# 保留の出口: {vid} の戻す印を消した（{reason}）")


def released_insertable(
    lane: str, ids: list[str], *, extra_exclude: set[str] | None = None
) -> list[str]:
    """戻す印の社のうち、束に入れられる社（台帳で未送信・重複の疑いでない・S9 はメール／フォーム）。"""
    if not ids:
        return []
    loader = {"s2": load_s2, "s4": load_s4, "s9": load_s9}[lane]
    try:
        vendors = loader().get("vendors") or []
    except Exception:
        return []
    suspects = domain_duplicate_ids(vendors) | set(extra_exclude or ())
    rows = {str(v.get("id") or ""): v for v in pending_vendors(lane, set(ids))}
    out: list[str] = []
    for vid in ids:
        v = rows.get(vid)
        if not v or vid in suspects:
            continue
        if lane == "s9" and effective_channel(v) not in S9_SENDABLE_CHANNELS:
            continue
        if lane in ("s2", "s9") and is_phone_only(v):  # 電話の道はやめた（2026-12-23・S4 は従来どおり）
            continue
        out.append(vid)
    return out


def released_pending_ids(
    lane: str, lst: dict[str, Any], *, now: datetime | None = None
) -> list[str]:
    """戻す印の付いた社のうち、束に入れられる社。入れられない社の印はここで消して理由を残す。

    消す理由: 台帳で送った・外した／接触済みと同じドメイン（重複の疑い）／S9 で電話だけ／電話だけ（S2・S9）／
    RELEASE_MAX_DAYS たっても束に入らない。
    """
    ids = released_ids(lst)
    if not ids:
        return []
    now = now or datetime.now(timezone.utc)
    rel = lst.get("released") or {}
    loader = {"s2": load_s2, "s4": load_s4, "s9": load_s9}[lane]
    try:
        vendors = loader().get("vendors") or []
    except Exception as e:
        # 読めない時は印を消さない（読取失敗を「送った」と扱わない）。今回は戻さない
        print(f"# {lane} 保留の出口: 台帳を読めず今回は戻さない: {e}", file=sys.stderr)
        return []
    by_id = {str(v.get("id") or ""): v for v in vendors if isinstance(v, dict)}
    suspects = domain_duplicate_ids(vendors)
    out: list[str] = []
    for vid in ids:
        v = by_id.get(vid)
        at = parse_iso(str((rel.get(vid) or {}).get("at") or ""))
        if v is None:
            drop_released(lst, vid, "台帳に無い")
        elif str(v.get("status") or "pending") not in ("pending", "discovered"):
            drop_released(lst, vid, f"台帳で {v.get('status')}（送った・外した）")
        elif vid in suspects:
            drop_released(lst, vid, "接触済みと同じドメイン（重複の疑い）")
        elif lane == "s9" and effective_channel(v) not in S9_SENDABLE_CHANNELS:
            drop_released(lst, vid, f"S9 はメール／フォームだけ（channel={v.get('channel') or '—'}）")
        elif lane in ("s2", "s9") and is_phone_only(v):
            drop_released(lst, vid, "電話だけ（メールの宛先なし・電話の道はやめた）")
        elif at and (now - at) > timedelta(days=RELEASE_MAX_DAYS):
            drop_released(lst, vid, f"{RELEASE_MAX_DAYS}日たっても束に入らない")
        else:
            out.append(vid)
    return out


def today_release_ids(lst: dict[str, Any], *, now: datetime | None = None) -> set[str]:
    """今日（JST）保留の出口・追加分で渡した社。別の日の記録なら空。"""
    g = lst.get("release_given")
    if not isinstance(g, dict):
        return set()
    today = (now or now_jst()).astimezone(JST).date().isoformat()
    if str(g.get("day") or "") != today:
        return set()
    return {str(i) for i in (g.get("ids") or []) if i}


def release_force_allowed(lst: dict[str, Any], *, now: datetime | None = None) -> bool:
    """戻す印だけを理由に束を出してよいか。1日1回まで、今日まだ束を渡していない日だけ。

    2026-12-18 点検: 印の取り込みは翌朝なので、今日の送信は台帳にまだ出ない。今日すでに束を渡した
    （週次バッチ・追加バッチ・送信再開）日は出さず、翌日に回す（上限超え・二重送信を防ぐ）。
    """
    today = (now or now_jst()).astimezone(JST).date().isoformat()
    if str(lst.get("release_forced_day") or "") == today:
        return False
    for k in ("last_refill_at", "last_send_resume_at", "last_release_at"):
        t = parse_iso(lst.get(k))
        if t and t.astimezone(JST).date().isoformat() == today:
            return False
    return True


def clear_released(lst: dict[str, Any], given_ids: list[str]) -> None:
    """束に入れた社の「戻す」印を消す（以後は通常の offers で数える）。"""
    rel = lst.get("released")
    if not isinstance(rel, dict):
        return
    for vid in given_ids:
        rel.pop(str(vid or ""), None)


def _offer_file_ids(path: Path) -> list[str]:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return []
    i = text.find("{")
    j = text.rfind("}")
    if i < 0 or j <= i:
        return []
    try:
        payload = json.loads(text[i : j + 1])
    except Exception:
        return []
    return [
        str(v.get("id") or "")
        for v in (payload.get("vendors") or [])
        if isinstance(v, dict) and v.get("id")
    ]


def seed_offers_from_outbox(state: dict[str, Any], *, dry_run: bool) -> int:
    """初回だけ、outbox／90_archive に残る過去のバッチ・送信再開 MD から offers を復元。"""
    if state.get("offers_seeded_at"):
        return 0
    dirs: list[Path] = []
    for getter in (lambda: outbox_dir_for_target("re"), lambda: folder("archive")):
        try:
            dirs.append(getter())
        except Exception:
            pass
    if not dirs:
        return 0
    n = 0
    since = (now_jst() - timedelta(days=OFFER_SEED_DAYS)).date()
    for d in dirs:
        try:
            files = sorted(d.glob("*.md"))
        except Exception:
            continue
        for p in files:
            m = OFFER_FILE_RE.match(p.name)
            if not m:
                continue
            try:
                day = date.fromisoformat(m.group(1))
            except ValueError:
                continue
            if day < since:
                continue
            kind = m.group(3)
            lane = kind[:2].lower()
            hm = m.group(2)
            at = datetime(day.year, day.month, day.day, int(hm[:2]), int(hm[2:]), tzinfo=JST)
            ids = _offer_file_ids(p)
            if not ids:
                continue
            via = "batch" if "バッチ" in kind else "send_resume"
            record_offers(lane_state(state, lane), ids, via=via, at=at)
            n += 1
    if not dry_run:
        state["offers_seeded_at"] = now_iso()
    print(f"📎 offers seeded from outbox/archive: {n} files")
    return n


def pending_vendors(lane: str, ids: set[str]) -> list[dict[str, Any]]:
    """ids のうち台帳でまだ pending／discovered の社（mark 済みは除く）。"""
    if not ids:
        return []
    loader = {"s2": load_s2, "s4": load_s4, "s9": load_s9}[lane]
    try:
        vendors = loader().get("vendors") or []
    except Exception:
        return []
    return [
        v
        for v in vendors
        if isinstance(v, dict)
        and str(v.get("id") or "") in ids
        and str(v.get("status") or "pending") in ("pending", "discovered")
    ]


def lane_duplicate_suspects(lane: str) -> list[str]:
    """同じドメインに接触済みの社があるので渡さない discovered 社（台帳は書き換えない）。"""
    loader = {"s2": load_s2, "s4": load_s4, "s9": load_s9}[lane]
    try:
        return sorted(domain_duplicate_ids(loader().get("vendors") or []))
    except Exception as e:
        print(f"# {lane} duplicate check soft-fail: {e}", file=sys.stderr)
        return []


def build_held_consult(
    lane: str,
    vendors: list[dict[str, Any]],
    lst: dict[str, Any],
    *,
    writer: str | None = None,
) -> str:
    """保留になった社を #consult に 1 回だけ出す（末尾「次の担当」3行）。

    2026-11-17 オーナー: 業者開拓は定型なので了承なしで送る。止めるのは懸念がある時だけで、
    その時は具体的に聞く。「止まってます」だけでは返事ができないので、社ごとに
    送り手（S2 は番頭さん・2026-12-13〜）が止めた理由を書く前提の文にし、
    ボスへの一律の了承依頼（「人判断のみ」「判断待ち」）はしない。
    writer: 理由を書く人（2026-12-18 決まり3・台帳の最後の送り手。run_lane が渡す）。無ければレーンの既定。
    「送って」と答えた社は --release-hold で翌日の束の先頭へ戻す（決まり2）。
    """
    label = LANE_CFG[lane]["label"]
    who = writer or lane_sender(lane)
    who_at = sender_mention(who)
    offers = lane_offers(lst)
    # 色は 🟡（2026-12-23・続く赤の決まり①④）: 束は次の社へ進み、答えが無くても送る前提なので
    # 「今日だれかが手を打たないと損が出る」赤ではない。#consult の既定（🔴）に任せると
    # 毎日の保留が /kpi/red の「516 S2」の赤を延ばし続けるので、判定行を明示する。
    lines = [
        f"【consult】516 業者開拓フォロー｜{label}",
        sig.head_line("yellow", "保留の理由待ち（送り手）"),
        "2回以上渡して1日たっても送った記録が無い社があります。再依頼を止めて次の社に進めます。",
    ]
    for v in vendors[:5]:
        vid = str(v.get("id") or "")
        n = int((offers.get(vid) or {}).get("count") or 0)
        lines.append(f"・{v.get('name') or vid}（{v.get('channel') or '—'}・渡した回数 {n}）")
    lines += [
        "定型は了承なしで送る方針です（11/17 ボス）。",
        f"{who_at}はこのスレに社ごとに1行「社名・何が気になるか・どうすれば送れるか」"
        "（2回目の送信・誤字・窓口違い等。「安全確認を通らなかった」だけは不可）。",
        f"「送って」と答えた社は翌日の束の先頭へ戻します（答えが無ければ{OFFER_HOLD_DAYS}日後に再依頼）。",
        f"<{LANE_CFG[lane]['url']}|UIを開く>",
        f"次: {who}が理由を書く／無ければ送信",
        f"担当メモ: 516 は再依頼を止めた。送る・止めるは{who}が決める",
        f"橋渡し: 方針を変える理由の行だけボスへ。送ったら{who}が --mark",
    ]
    return "\n".join(lines)


def run_lane(
    lane: str,
    *,
    dry: bool,
    force_refill: bool,
    skip_sync: bool,
    skip_refill: bool,
    state: dict[str, Any],
    inbox_hits: list[Path],
    archive_inbox: bool,
) -> dict[str, Any]:
    cfg = LANE_CFG[lane]
    lst = lane_state(state, lane)
    assess = ASSESSORS[lane]
    q = assess()
    bridge_ok = bridge_available()
    label = cfg["label"]
    role = str(cfg.get("role") or "")

    print(
        f"📎 {lane} stall assess: queue_ready={q['queue_ready']} "
        f"daily={q['daily_limit']} needs_refill={q['needs_refill']} "
        f"followup={q['followup']} contacted_today={q['contacted_today']} "
        f"bridge={'ok' if bridge_ok else 'NG'}"
        f"{' skip_refill' if skip_refill else ''}"
    )

    suspects = lane_duplicate_suspects(lane)
    if suspects:
        more = " …" if len(suspects) > 10 else ""
        print(
            f"📎 {lane} 重複の疑い {len(suspects)}件（同じドメインに接触済み・"
            f"バッチ／送信再開に入れない）: {', '.join(suspects[:10])}{more}"
        )

    thr = stale_marks_threshold_days(state)
    # 日報メールの --mark 取込（朝）より後に出た送信は台帳に未反映なので、停滞に数えない（2026-12-22）
    import_cutoff = mark_import_cutoff() if lane != "s4" else None
    stale_reason = stale_marks_reason(
        q, threshold_days=thr, lane=lane, import_cutoff=import_cutoff
    )
    is_stale = bool(stale_reason)
    import_pending = stale_marks_import_pending(
        q, threshold_days=thr, lane=lane, import_cutoff=import_cutoff
    )
    if import_pending:
        print(f"# {lane} 停滞判定を保留（🟡）: {import_pending}")
    weekly_due = lane == "s2" and s2_weekly_rollover_due(lst.get("last_refill_at"))
    # S2: 送り手（番頭さん・2026-12-13〜）は週次バッチの箱からしか送らない（送信再開 MD は「通知のみ」扱い）。
    # 箱が空になって mark が止まったら、送信再開ではなく追加バッチを出す（送られずに戻った社も入れる）。
    s2_stale_refill = False
    if lane == "s2" and is_stale and not q["needs_refill"] and not force_refill:
        last_refill = parse_iso(lst.get("last_refill_at"))
        s2_stale_refill = not last_refill or (
            datetime.now(timezone.utc) - last_refill
        ) >= timedelta(hours=S2_STALE_REFILL_COOLDOWN_HOURS)
    s2_spent = ""
    if lane == "s2" and not weekly_due:
        s2_spent = s2_batch_spent(lst, int(q.get("daily_limit") or 0))
        if s2_spent:
            print(f"# s2 束を使い切り → 追加バッチ: {s2_spent}")
    needs_refill = bool(
        force_refill
        or q["needs_refill"]
        or weekly_due
        or s2_stale_refill
        or s2_spent
        or (archive_inbox and inbox_hits)
    )
    # キューは足りるが mark 停滞 → 本日送信再開キック（S4/S9。S2 は上の追加バッチ）
    needs_send_resume = bool(
        is_stale and not q["needs_refill"] and not force_refill and lane != "s2"
    )
    refill_result: dict[str, Any] | None = None
    archived: list[str] = []

    # 保留の出口・追加分（S2）を今日渡した日は、追加バッチ（-r）を翌日に回す（PR #1129 再点検）。
    # -r は「渡したが印がまだ無い社」を先頭に戻すので、朝の社が --mark 前のまま戻り、上限も満額で付く。
    # 週替わりのバッチ・強制は出すが、今日の追加分の社は外す（下の s2_today_release）
    s2_today_release = today_release_ids(lst) if lane == "s2" else set()
    if (
        lane == "s2"
        and needs_refill
        and s2_today_release
        and not force_refill
        and not weekly_due
    ):
        print(f"# s2 追加バッチは翌日へ: 今日は保留の出口・追加分を渡し済み（{len(s2_today_release)}社）")
        needs_refill = False
        s2_stale_refill = False

    # 保留の出口（2026-12-18 決まり2）: 「送って」と答えた社は 14 日を待たず、次の束の先頭へ。
    # ほかの理由で束を出す時はその先頭に乗せる。印だけで束を出すのは1日1回・今日まだ束を渡していない日だけ
    # （PR #1129 点検: 当日2本目の束で上限超え・二重送信になる）
    released = released_pending_ids(lane, lst) if not skip_refill else []
    release_only = False
    if released and not force_refill:
        rides_along = needs_refill or (lane != "s2" and needs_send_resume)
        if not rides_along and release_force_allowed(lst):
            release_only = True
            if lane != "s2":
                needs_send_resume = True
        elif not rides_along:
            print(f"# {lane} 保留の出口: 今日は束を渡し済み・出し済みのため翌日に回す（{len(released)}社）")

    # S9 は週次バッチが無く、本日分の受け渡しファイルは止まりの判定の後にしか出ていなかった。
    # 送り手は本日分のファイルを待つので、止まり判定（平日2日）まで誰も送れない日が続いた（2026-12-28・29）。
    # 平日は朝の実行で、その日の受け渡しがまだ無ければ本日分を渡す（2026-12-30）
    s9_daily = ""
    if lane == "s9" and not needs_send_resume and not release_only and not released and not skip_refill and not force_refill:
        s9_daily = s9_daily_handoff_due(lst, q)
        if s9_daily:
            print(f"# s9 本日分の受け渡し: {s9_daily}")
            needs_send_resume = True

    # 保留の判定はバッチ・送信再開を書く前にする（同じ実行で「送れ」と「保留」を出さない）。
    # 新しく保留になった社は #consult に 1 回だけ出す
    excluded = no_reoffer_ids(lst) - set(released)
    # 重複の疑いの社は送る相手ではないので、保留の相談にも出さない
    held_pending = pending_vendors(lane, held_ids(lst) - set(suspects))
    consulted = lst.get("held_consulted")
    if not isinstance(consulted, dict):
        consulted = {}
        lst["held_consulted"] = consulted
    new_held = [
        v for v in held_pending if str(v.get("id") or "") not in consulted
    ]
    writer = held_reason_writer(lane) if held_pending else lane_sender(lane)
    if new_held and not skip_refill:
        cr = post_slack(
            channel="consult",
            text=build_held_consult(lane, new_held, lst, writer=writer),
            dry_run=dry,
        )
        if cr.get("ok") and not dry:
            for v in new_held:
                consulted[str(v.get("id") or "")] = now_iso()
    # 期限切れ（OFFER_HOLD_DAYS 超）の社は consult 記録も消す
    for vid in list(consulted):
        if vid not in excluded:
            consulted.pop(vid, None)

    if skip_refill:
        refill_result = {
            "ok": True,
            "skipped": True,
            "reason": "skip_refill · Mac補給待ち" if needs_refill else "skip_refill",
        }
        if needs_refill or needs_send_resume:
            print(f"# {lane} refill/resume skipped: GHA/skip_refill（Mac補給待ち）")
    elif needs_refill:
        last_refill = parse_iso(lst.get("last_refill_at"))
        cooldown_ok = True
        if (
            last_refill
            and not force_refill
            and (datetime.now(timezone.utc) - last_refill)
            < timedelta(hours=REFILL_COOLDOWN_HOURS)
        ):
            cooldown_ok = False
            refill_result = {
                "ok": True,
                "skipped": True,
                "reason": f"cooldown {REFILL_COOLDOWN_HOURS}h",
            }
            print(f"# {lane} refill skipped: cooldown")

        if cooldown_ok:
            if not bridge_ok:
                refill_result = {
                    "ok": False,
                    "skipped": True,
                    "reason": "Mac未接続・outbox不可",
                }
            else:
                if lane == "s2":
                    # 除外は保留中（2回渡して mark なし）だけ。送られずに戻った社は先頭に戻す
                    # 今日の保留の出口・追加分で渡した社は、印の前でも束に入れない（二重送信防止）
                    refill_result = write_s2_refill(
                        dry_run=dry,
                        exclude=excluded | s2_today_release,
                        batch_id=s2_next_batch_id(lst),
                        prefer=returning_ids(lst) - s2_today_release,
                        first=[i for i in released if i not in s2_today_release],
                    )
                elif lane == "s9":
                    refill_result = write_s9_refill(
                        dry_run=dry, exclude=excluded, first=released
                    )
                else:
                    refill_result = REFILLERS[lane](
                        dry_run=dry, exclude=excluded, first=released
                    )
                if s2_stale_refill:
                    refill_result["mode"] = "stale_refill"
                elif s2_spent:
                    refill_result["mode"] = "spent_refill"
                if refill_result.get("ok") and not dry:
                    lst["last_refill_at"] = now_iso()
                    record_offers(
                        lst,
                        list(refill_result.get("vendor_ids") or []),
                        via="batch" if lane == "s2" else "refill",
                    )
                    if lane == "s2":
                        state["last_refill_at"] = lst["last_refill_at"]
                        lst["last_batch_id"] = refill_result.get("batch_id")
                        # 束を使い切った日を知るため、渡した社数を残す（s2_batch_spent）
                        lst["last_batch_size"] = len(refill_result.get("vendor_ids") or [])
                    clear_released(
                        lst,
                        refill_result.get("vendor_ids") or refill_result.get("given_ids") or [],
                    )
                if archive_inbox and inbox_hits:
                    archived = archive_inbox_files(inbox_hits, dry_run=dry)
    elif release_only and lane == "s2":
        if not bridge_ok:
            refill_result = {"ok": False, "skipped": True, "reason": "Mac未接続・保留の出口を出せない"}
        else:
            refill_result = write_s2_release_addon(
                dry_run=dry,
                first=released,
                exclude=excluded,
                lst=lst,
                sent_today=int(q.get("contacted_today") or 0),
            )
            if refill_result.get("ok") and not dry:
                lst["last_release_at"] = now_iso()
                lst["release_given"] = {
                    "day": now_jst().date().isoformat(),
                    "ids": list(refill_result.get("vendor_ids") or []),
                }
                lst["release_forced_day"] = now_jst().date().isoformat()
                record_offers(lst, list(refill_result.get("vendor_ids") or []), via="release")
                clear_released(lst, refill_result.get("vendor_ids") or [])
    elif needs_send_resume:
        last_resume = parse_iso(lst.get("last_send_resume_at"))
        cooldown_ok = True
        if (
            last_resume
            and (datetime.now(timezone.utc) - last_resume)
            < timedelta(hours=SEND_RESUME_COOLDOWN_HOURS)
        ):
            cooldown_ok = False
            refill_result = {
                "ok": True,
                "skipped": True,
                "reason": f"send_resume cooldown {SEND_RESUME_COOLDOWN_HOURS}h",
                "mode": "send_resume",
            }
            print(f"# {lane} send_resume skipped: cooldown")
        elif not bridge_ok:
            refill_result = {
                "ok": False,
                "skipped": True,
                "reason": "Mac未接続・送信再開キック不可",
                "mode": "send_resume",
            }
        else:
            print(f"# {lane} send_resume: {stale_reason or s9_daily or 'released'}")
            refill_result = write_send_resume(
                lane,
                dry_run=dry,
                exclude=excluded,
                first=released,
                sent_today=int(q.get("contacted_today") or 0),
            )
            if refill_result.get("ok") and not dry:
                lst["last_send_resume_at"] = now_iso()
                if release_only:
                    lst["release_forced_day"] = now_jst().date().isoformat()
                record_offers(
                    lst, list(refill_result.get("vendor_ids") or []), via="send_resume"
                )
                clear_released(lst, refill_result.get("vendor_ids") or [])
    else:
        refill_result = {"ok": True, "skipped": True, "reason": "queue_ok"}

    sync_ok: bool | None = None
    if not skip_sync:
        if not ledger_ok(lane):
            print(f"# {lane} YAML missing: {cfg['list_path']}", file=sys.stderr)
            sync_ok = False
        else:
            sr = run_sync(cfg["sync"], dry_run=dry)
            sync_ok = bool(sr.get("ok"))
            if sync_ok and not dry:
                lst["last_sync_at"] = now_iso()
                if lane == "s2":
                    state["last_sync_at"] = lst["last_sync_at"]

    ops_needed, ops_reason = should_ops_alert(
        q=q,
        lst=lst,
        bridge_ok=bridge_ok,
        skip_refill=skip_refill,
        threshold_days=thr,
        lane=lane,
        import_cutoff=import_cutoff,
    )
    health, health_reason = health_rating(
        lane, q, bridge_ok=bridge_ok or skip_refill, import_cutoff=import_cutoff
    )
    if import_pending and health == "green":
        health, health_reason = "yellow", import_pending
    if refill_result and not refill_result.get("ok") and not refill_result.get("skipped"):
        # 補給の書き込み失敗は自動では直らないので 🔴（通知は下のクールダウンに従う）
        health = "red"
        health_reason = str(refill_result.get("error") or "補給に失敗しました")
        last_ops = parse_iso(lst.get("last_ops_alert_at"))
        if not (
            last_ops
            and (datetime.now(timezone.utc) - last_ops)
            < timedelta(hours=OPS_ALERT_COOLDOWN_HOURS)
        ):
            ops_needed = True
            ops_reason = ops_reason or health_reason

    # stall_status は ops クールダウンと独立（クールダウン中に ok と誤表示しない）
    stall_status = "ok"
    if not bridge_ok and not skip_refill:
        stall_status = "bridge_down"
    elif q["needs_refill"]:
        stall_status = "needs_refill"
    elif is_stale:
        stall_status = "stale_marks"

    meta = {
        "at": now_iso(),
        "day": now_jst().strftime("%Y-%m-%d"),
        "lane": lane,
        "stall_status": stall_status,
        "health": health,
        "health_reason": health_reason,
        "phase": q.get("phase"),
        "daily_limit": q["daily_limit"],
        "queue_ready": q["queue_ready"],
        "pending_discovered": q["pending_discovered"],
        "followup": q["followup"],
        "contacted_today": q["contacted_today"],
        "last_contacted": q["last_contacted"],
        "mark_import_pending": import_pending or None,
        "mark_import_cutoff": import_cutoff.isoformat() if import_cutoff else None,
        "stale_marks_business_days": thr
        if thr is not None
        else (HEALTH_RULES.get(lane) or {}).get("yellow_gap"),
        "last_refill_at": lst.get("last_refill_at"),
        "last_sync_at": lst.get("last_sync_at"),
        "bridge_ok": bridge_ok,
        "duplicate_suspects": len(suspects),
        "by_status": q["by_status"],
        "kurashift_url": cfg["url"],
        "extra": q.get("extra") or {},
        "refill": {
            "skipped": bool((refill_result or {}).get("skipped")),
            "ok": bool((refill_result or {}).get("ok")),
            "batch_id": (refill_result or {}).get("batch_id"),
            "reason": (refill_result or {}).get("reason")
            or (refill_result or {}).get("error"),
        },
    }
    push_sync_meta(cfg["meta_key"], meta, dry_run=dry)

    return {
        "lane": lane,
        "label": label,
        "role": role,
        "q": q,
        "meta": meta,
        "refill": refill_result,
        "sync_ok": sync_ok,
        "ops_needed": ops_needed,
        "ops_reason": ops_reason,
        "stall_status": stall_status,
        "health": health,
        "health_reason": health_reason,
        "archived": archived,
        "url": cfg["url"],
        "lst": lst,
        "held_pending": [
            {"id": v.get("id"), "name": v.get("name")} for v in held_pending
        ],
        "held_writer": writer,
        "released_pending": list(released),
    }


_STALL_STATUS_JA = {
    "ok": "正常",
    "needs_refill": "キュー補給待ち",
    "bridge_down": "Mac未接続",
    "stale_marks": "送信停滞（markなし）",
}


def _stall_status_ja(status: str) -> str:
    return _STALL_STATUS_JA.get(status, status or "—")


def _week_period_label(state: dict[str, Any]) -> str:
    """週次レポートの期間表示（最終週次〜今日、無ければ直近7日）。"""
    today = now_jst().date()
    raw = (
        state.get("last_weekly_report_at")
        or state.get("last_daily_report_at")
        or ""
    )
    start: date | None = None
    if raw:
        try:
            start = date.fromisoformat(str(raw)[:10]) + timedelta(days=1)
        except ValueError:
            start = None
    if start is None or start > today:
        start = today - timedelta(days=6)
    return f"{start.isoformat()} 〜 {today.isoformat()}"


def all_lanes_healthy(results: list[dict[str, Any]]) -> bool:
    """全レーンが 🟢（後方互換）。"""
    if not results:
        return False
    return all(r.get("health", "green") == "green" for r in results)


def should_post_weekly_report(
    state: dict[str, Any],
    results: list[dict[str, Any]],
    *,
    force: bool = False,
) -> tuple[bool, str]:
    """週次 #report。見守り期間中は色に関わらず、期間後は 🟡🔴 があるときだけ。月曜 or 最終から7日以上。

    以前は全レーン正常のときだけ出していたため、止まって見える週ほど報告が消えていた。
    """
    if force:
        return True, "force"
    today = now_jst().date()
    # 見守り期間が過ぎたら、全部 🟢 の週は何も出さない（🟡🔴 があるときだけ週次まとめ）
    if not green_signal_active(state, today=today, dry=True) and all(
        r.get("health", "green") == "green" for r in results
    ):
        return False, "all_green_quiet"
    last_raw = (
        state.get("last_weekly_report_at")
        or state.get("last_daily_report_at")
        or ""
    )
    last_d: date | None = None
    if last_raw:
        try:
            last_d = date.fromisoformat(str(last_raw)[:10])
        except ValueError:
            last_d = None
    if last_d == today:
        return False, "already_sent_today"
    if last_d is None:
        return True, "first"
    if (today - last_d).days >= 7:
        return True, "elapsed_7d"
    # 月曜（weekday 0）かつ最終が前週以前
    if today.weekday() == 0 and last_d < today:
        return True, "monday"
    return False, f"wait（last={last_d.isoformat()} weekday={today.weekday()}）"


def build_support_weekly_report(
    results: list[dict[str, Any]], *, state: dict[str, Any] | None = None
) -> str:
    """Grokサポート見守り・週次まとめ。先頭に全体の色、レーンごとに色と一言。"""
    st = state or {}
    period = _week_period_label(st)
    overall = sig.worst(r.get("health", "none") for r in results)
    lines = [
        "[516 業者開拓フォロー] *Grokサポート見守り｜業者開拓*",
        sig.head_line(overall),
        f"期間: {period}",
        "",
    ]
    for r in results:
        q = r["q"]
        by = q.get("by_status") or {}
        health = str(r.get("health") or "none")
        why = str(r.get("health_reason") or "").strip()
        head = f"{sig.icon(health)} {format_lane_heading(r)}  {sig.LABEL_JA.get(health, '')}"
        lines.append(head)
        if why:
            lines.append(f"・{why}")
        lines.extend(
            [
                f"・直近7日の送信 {q.get('contacted_7d', 0)}件／"
                f"最終 {_short_date(q.get('last_contacted'))}／要フォロー {q.get('followup', 0)}",
                f"・未送{by.get('pending', 0)}／探索{by.get('discovered', 0)}／"
                f"済{by.get('contacted', 0)}／返信{by.get('replied', 0)}",
                f"・<{r['url']}|UIを開く>",
                "",
            ]
        )
    lines.append("次: 🔴 だけ #ops に出ます。🟡 はこのまとめで見てください。")
    return "\n".join(lines).rstrip()


def build_multi_report(results: list[dict[str, Any]], *, state: dict[str, Any] | None = None) -> str:
    """後方互換エイリアス → 週次サポート報告。"""
    return build_support_weekly_report(results, state=state)


def _short_date(d: Any) -> str:
    t = str(d or "")
    try:
        x = date.fromisoformat(t[:10])
        return f"{x.month}/{x.day}"
    except ValueError:
        return t or "—"


def build_ops_alert(r: dict[str, Any]) -> str:
    """#ops 要確認（iPhone: 先頭1行で係とレーン、本文4〜5行）。"""
    lane = r.get("lane") or "?"
    q = r.get("q") or {}
    stall = str(r.get("stall_status") or "")
    refill = r.get("refill") or {}
    if stall == "needs_refill" or q.get("needs_refill"):
        what = "送信できる候補が足りません"
        remedy = f"Macで `--apply --lane {lane} --force-refill`"
    elif stall == "stale_marks":
        what = f"送信が止まっています（最終 {_short_date(q.get('last_contacted'))}）"
        held = r.get("held_pending") or []
        sent_kick = bool(refill.get("ok") and not refill.get("skipped"))
        who = lane_sender_mention(str(lane))
        if refill.get("mode") == "stale_refill" and sent_kick:
            remedy = f"追加バッチ {refill.get('batch_id')} を投入済。{who}が送信＋`--mark`"
        elif refill.get("mode") == "send_resume" and sent_kick:
            remedy = f"次の社で再開キック済。{who}が本日分を送信＋`--mark`"
        elif held:
            # 保留は人の判断待ちにしない。送り手が社ごとの理由を書き、無ければ送る（11/18）
            names = "・".join(str(v.get("name") or v.get("id")) for v in held[:3])
            writer = r.get("held_writer")
            who_held = sender_mention(writer) if writer else who
            remedy = f"保留（{names}）→ {who_held}が #consult スレに社ごとの理由1行。無ければ送信"
        else:
            remedy = f"{who}が本日分を送信＋`--mark`"
    elif stall == "bridge_down":
        what = "Mac／Drive につながっていません"
        remedy = "復旧後に `--apply --lane all`"
    else:
        what = str(r.get("ops_reason") or "要確認")
        remedy = f"`--apply --lane {lane}`"
    label = str(r.get("label") or lane).strip()
    return "\n".join(
        [
            f"【ops】516 業者開拓フォロー｜{label}",
            sig.head_line("red", "要対応"),
            what,
            f"キュー {q.get('pending_discovered')}（送信可能 {q.get('queue_ready')}）",
            f"次: {remedy}",
            f"<{r.get('url')}|UIを開く>",
        ]
    )


def parse_lanes(raw: str) -> list[str]:
    s = (raw or "all").strip().lower()
    if s in ("all", "*", "s2,s4,s9"):
        return ["s2", "s4", "s9"]
    parts = [p.strip() for p in s.split(",") if p.strip()]
    out: list[str] = []
    for p in parts:
        if p not in LANE_CFG:
            raise SystemExit(f"unknown lane: {p} (s2|s4|s9|all)")
        if p not in out:
            out.append(p)
    return out or ["s2"]


def report_post_enabled() -> bool:
    return (os.environ.get("JARVIS_VENDOR_STALL_REPORT_POST") or "").strip() == "1"


def run(*, args: argparse.Namespace) -> int:
    state = load_state()
    if state.get("disabled") and not args.force_refill:
        print("📎 vendor_outreach_stall: disabled（state.disabled=true）")
        return 0
    if os.environ.get("JARVIS_VENDOR_OUTREACH_STALL_DISABLE") == "1" and not args.force_refill:
        print("📎 vendor_outreach_stall: disabled（env）")
        return 0

    dry = bool(args.dry_run) and not args.apply
    if not args.apply and not args.dry_run:
        dry = True

    lanes = parse_lanes(args.lane)
    skip_refill = bool(args.skip_refill) or (
        (os.environ.get("JARVIS_VENDOR_OUTREACH_STALL_SKIP_REFILL") or "").strip()
        in ("1", "true", "yes", "on")
    )
    # GHA 見守りでは Drive outbox を書かない（inbox も触らない）
    inbox_hits = (
        []
        if skip_refill
        else (find_inbox_refill_requests() if "s2" in lanes else [])
    )
    results: list[dict[str, Any]] = []
    shared_alerts: dict[str, str] | None = None
    if not skip_refill and bridge_available():
        try:
            seed_offers_from_outbox(state, dry_run=dry)
        except Exception as e:
            print(f"# offers seed soft-fail: {e}", file=sys.stderr)

    for i, lane in enumerate(lanes):
        if not ledger_ok(lane) and lane != "s2":
            print(f"# skip {lane}: YAML missing", file=sys.stderr)
            continue
        if lane == "s2" and not ledger_ok("s2"):
            print(f"❌ S2 YAML なし: {S2_LIST}", file=sys.stderr)
            if len(lanes) == 1:
                return 1
            continue
        r = run_lane(
            lane,
            dry=dry,
            force_refill=bool(args.force_refill) and not skip_refill,
            skip_sync=bool(args.skip_sync),
            skip_refill=skip_refill,
            state=state,
            inbox_hits=inbox_hits,
            archive_inbox=(lane == "s2" and i == 0 and not skip_refill),
        )
        results.append(r)

        if r["ops_needed"] and (args.apply or args.dry_run or args.ops_alert):
            if shared_alerts is None:
                shared_alerts = fetch_shared_ops_alerts()
            if shared_ops_alert_recent(lane, shared_alerts):
                print(f"# {lane} ops alert skipped: 共有クールダウン {OPS_ALERT_COOLDOWN_HOURS}h")
                r["ops_needed"] = False
                continue
            ops_text = build_ops_alert(r)
            pr = post_slack(channel="ops", text=ops_text, dry_run=dry)
            if pr.get("ok") and not dry:
                r["lst"]["last_ops_alert_at"] = now_iso()
                remember_shared_ops_alert(lane, r["lst"]["last_ops_alert_at"], dry_run=dry)
                shared_alerts[lane] = r["lst"]["last_ops_alert_at"]
                if lane == "s2":
                    state["last_ops_alert_at"] = r["lst"]["last_ops_alert_at"]

    # evening／daily-report: 見回りは毎日。#report は週次ゲート（healthy のみ）
    # 2026-12-02: 500室の報告はペド隊長の定時まとめに一本化。#report 投稿は env=1 のときだけ
    do_weekly_slot = bool(args.daily_report or args.evening)
    if do_weekly_slot and not report_post_enabled():
        print("# #report 投稿は停止中（JARVIS_VENDOR_STALL_REPORT_POST=1 で再開）")
        do_weekly_slot = False
    if do_weekly_slot and results and green_signal_active(state, dry=dry):
        today_s = now_jst().date().isoformat()
        if state.get("last_green_signal_day") != today_s or args.force_report:
            pr = post_slack(
                channel="report",
                text=build_green_signal(results, until=str(state.get("green_signal_until") or "")),
                dry_run=dry,
            )
            if pr.get("ok") and not dry:
                state["last_green_signal_day"] = today_s
    if do_weekly_slot and results:
        ok_post, reason = should_post_weekly_report(
            state, results, force=bool(args.force_report)
        )
        if not ok_post:
            print(f"# weekly report skipped: {reason}")
        else:
            text = build_support_weekly_report(results, state=state)
            pr = post_slack(channel="report", text=text, dry_run=dry)
            if pr.get("ok") and not dry:
                state["last_weekly_report_at"] = now_iso()
                # 互換: 旧キーも更新
                state["last_daily_report_at"] = state["last_weekly_report_at"]

    state["last_result"] = {
        "lanes": {
            r["lane"]: {
                "stall_status": r["stall_status"],
                "needs_refill": r["q"]["needs_refill"],
                "queue_ready": r["q"]["queue_ready"],
                "ops_needed": r["ops_needed"],
                "ops_reason": r["ops_reason"],
            }
            for r in results
        }
    }
    if not dry:
        save_state(state)
    else:
        print("# dry-run: state not saved")

    statuses = ",".join(f"{r['lane']}={r['stall_status']}" for r in results) or "none"
    print(f"📎 vendor_outreach_stall done: {statuses}")
    if args.json:
        print(
            json.dumps(
                {"results": [{"lane": r["lane"], "meta": r["meta"]} for r in results]},
                ensure_ascii=False,
                indent=2,
            )
        )
    return 0


def run_release(*, args: argparse.Namespace) -> int:
    """--release-hold: 答えた社を保留から外して state に印を付ける（outbox・Slack は書かない）。

    次の通常実行（Mac 朝・夕方）で、S2 は追加バッチ、S4・S9 は送信再開の先頭に入る。
    """
    by = str(args.release_by or "").strip()
    if not by:
        print("❌ --release-by（答えた人）が必要です", file=sys.stderr)
        return 2
    ids = [x.strip() for x in str(args.release_hold).split(",") if x.strip()]
    lane_arg = str(args.lane or "all").strip().lower()
    dry = not args.apply
    state = load_state()
    by_lane: dict[str, list[str]] = {}
    for vid in ids:
        by_lane.setdefault(lane_arg if lane_arg in LANE_CFG else lane_for_vendor_id(vid), []).append(vid)
    bad: dict[str, str] = {}
    for lane, got in by_lane.items():
        bad.update(release_rejections(lane, lane_state(state, lane), got))
    if bad:
        for vid, why in bad.items():
            print(f"❌ {vid}: {why}", file=sys.stderr)
        print("❌ 受け付けない id があるので、何も戻していません（直して入れ直してください）", file=sys.stderr)
        return 2
    done: dict[str, list[str]] = {}
    for lane, got in by_lane.items():
        done[lane] = release_holds(lane_state(state, lane), got, by=by)
    for lane, got in done.items():
        print(f"📎 {lane} 保留の出口: {len(got)}社を次の束の先頭へ（答えた人: {by}）: {', '.join(got)}")
    if dry:
        print("# dry-run: state not saved（--apply で保存）")
    else:
        save_state(state)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dry-run", action="store_true", help="書込・投稿なし（既定）")
    ap.add_argument("--apply", action="store_true", help="outbox / sync / Slack を実行")
    ap.add_argument(
        "--lane",
        default="all",
        help="s2 | s4 | s9 | all（カンマ可）。既定 all",
    )
    ap.add_argument("--force-refill", action="store_true", help="キューに余裕があっても再投入")
    ap.add_argument(
        "--skip-refill",
        action="store_true",
        help="outbox 補給をしない（GHA見守り用。env JARVIS_VENDOR_OUTREACH_STALL_SKIP_REFILL=1 でも可）",
    )
    ap.add_argument(
        "--daily-report",
        action="store_true",
        help="夕方枠の別名。見回り後、healthy なら週次 #report を検討",
    )
    ap.add_argument(
        "--evening",
        action="store_true",
        help="夕方枠（見回り＋週次 #report ゲート。異常は #ops）",
    )
    ap.add_argument(
        "--force-report",
        action="store_true",
        help="週次ゲートを無視して #report を投稿（デバッグ）",
    )
    ap.add_argument("--ops-alert", action="store_true", help="条件時に #ops")
    ap.add_argument("--skip-sync", action="store_true", help="vendor_sync をしない")
    ap.add_argument("--json", action="store_true", help="詳細 JSON を stdout")
    ap.add_argument(
        "--release-hold",
        default="",
        help="保留の出口: 「送って」と答えた社の vendor id（カンマ区切り）。翌日の束の先頭へ戻す",
    )
    ap.add_argument(
        "--release-by",
        default="",
        help="--release-hold で「送って」と答えた人（番頭さん／オーナー 等・必須）",
    )
    args = ap.parse_args()
    if args.release_hold:
        return run_release(args=args)
    return run(args=args)


if __name__ == "__main__":
    raise SystemExit(main())
