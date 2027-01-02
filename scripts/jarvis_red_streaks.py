#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""続いている赤（KPI タブ）— Slack の 🔴 を信号ごとにまとめ、何日続いたかを Supabase へ（AI なし）。

2026-12-18 松野さん決定: 赤はまずラス隊長（300 品質・タスク）が一次対応し、続く物だけ松野さんが判断する。
松野さんは即時の通知ではなく、Jarvis ダッシュボードの KPI タブ（/kpi → /kpi/red）で気付く。

  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  python3 scripts/jarvis_red_streaks.py collect --dry-run          # 集めて件数だけ表示（保存しない）
  python3 scripts/jarvis_red_streaks.py collect --push             # Supabase へ保存（GHA が1日3回）
  python3 scripts/jarvis_red_streaks.py list                       # 今赤の信号を表示（ID・日数・段階）
  python3 scripts/jarvis_red_streaks.py set --id <ID> --stage owner --next 2026-12-22 --by ラス隊長 --note "..."
  python3 scripts/jarvis_red_streaks.py line --days 6 --by 大佐   # 上げる線の日数を変える（既定 6日・12/19 4者協議）

データの元（2026-12-18 に調べた結果）:
  赤の判定は各スクリプトの中で決まり、履歴として残るのは Slack の投稿だけ
  （.jarvis_state/*.json と sync_meta は最新の1回分だけ・Mac の手元）。
  そこで #ops・#consult・#report・#ai-hub の投稿を読み、次の3つの形から「信号の1回分」を拾う:
    A. 「判定: 🔴／🟡／🟢」の行がある投稿（jarvis_slack_webhook_post.py が付ける）。鍵は1行目の見出し。
    B. 報告の型 `【番号 名前：何をする人か】🔴止まった｜件｜次`（62_ の 11）。鍵は番号と名前。1投稿に何行あってもよい。
    C. 隊長の報告の中の `・🔴618 資産記録: …` の行。鍵は番号と名前。
  大佐の総まとめ（夜の総まとめ・必ず見るもの）は他の赤の写しなので拾わない。
  A の中身の1行（カードの「値」）は、色ごとの数の集計行（🟢22 🟡3 🔴1 ⚪16）と別の番号の社員の箇条を使わない
  （314 週次の赤が「社員1体の🔴」に見えていた・2026-12-23 アイテム589）。

同じ信号の鍵: 見出しから札（【ops】【相談】など）・日付・件数・「失敗／停止」を外した物。
  例: #ops と #consult の「516 業者開拓フォロー｜S2地場紹介」は1つ。番号の無い見出しは ALIASES で番号を付ける。

続き方: 日ごとに見て、赤の日が来たら続きが始まる。🟢の投稿が来たら終わる（🟡は終わらない）。
  最後の赤から GAP_DAYS 日たっても赤が無ければ「解消（赤が来ない）」として閉じる（週1の物も続くよう 8日）。
  投稿の読み直しで赤が1件も残らなくなった信号は、その回で閉じる（赤の日・回数は 0 に・2026-12-25 アイテム589）。
  Grok Bot の定型報告は #consult の相談（🔴）を「<名前>｜ボスへの相談」の別の信号にする。#report の週次の 🟢 は
  ボスの判断が済んだ印ではないので、相談の赤を閉じない（2027-01-01 アイテム589）。
  正常に戻っても Slack に 🟢 を出さない信号（SOURCE_META。今は 516 の S2・S9）は、元の見張りの状態（sync_meta）も見る。
  緑・停滞なし・値が新しい・最後の赤より後の日に送信がある、が全部そろった時だけ 🟢 の観測を1件足して閉じる（2026-12-26 アイテム589）。

保存先（jarvis-dashboard PJ・migrations/20261218_red_streaks.sql）:
  red_signal_events  … 1投稿×1信号＝1行（色・中身の1行・元の投稿へのリンク・スレッドの返信）
  red_signals        … 信号ごとの今の続き（収集が毎回上書き）
  red_signal_stage   … 段階と次に見る日（人＝ラス隊長・大佐が set で書く。収集は触らない）
                       画面（lib/redStreaks.ts）は、最後の赤より後の日に書いた resolved を「解消」として閉じる（2026-12-23 アイテム589）
  red_signal_stage_log … 段階の変更の履歴
  metrics            … metric=red_streak_open（日ごとの「今赤」「線越え」の数・先週比用）
  sync_meta          … red_streak_settings（線の日数）・red_streak_meta（最後の収集）

公開リポの GHA ログに中身を出さない（件数だけ）。取引先名が入る中身は Supabase にだけ置く。
停止: JARVIS_RED_STREAKS_DISABLE=1
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

REPO = Path(__file__).resolve().parents[1]
JST = timezone(timedelta(hours=9))
TEAM_JSON = REPO / "apps" / "jarvis-dashboard" / "data" / "agentTeam.json"
FACES_JSON = REPO / "apps" / "jarvis-dashboard" / "data" / "slackCaptainFaces.json"
SLACK_WS = "https://aiwsnetwork.slack.com"
CHANNELS = {"ops": "C0C88A6CWQH", "consult": "C0C7R0UF3MM", "report": "C0C866FNU3C", "hub": "C0CA3M5SNNS"}
START = date(2026, 12, 4)  # 松野さんが「12/4 以降」と決めた起点
FETCH_DAYS = 35  # 毎回 Slack を読み直す日数（それより古い分は表にある）
GAP_DAYS = 8
DEFAULT_LINE_DAYS = 6  # 2026-12-19 4者協議: ラス隊長が手を打ってから3日＝赤が出てから6日目
STAGES = {
    "rasu": "ラス隊長が対応中",
    "owner": "松野さんの判断待ち",
    "yellow": "黄に下げた",
    "resolved": "解消",
}

# 番号の無い見出し → 番号付きの鍵（同じ信号を1つにまとめる）
ALIASES: dict[str, str] = {
    "メール要対応（パートナー・人のメール）": "116 メール要対応",
    "メール 今週の片付け（週次）": "116 メール要対応・週次の片付け",
    "Mac（自動化の土台）": "000 Mac（自動化の土台）の停止",
    "Mac の作業フォルダが古いまま": "000 Mac の作業フォルダが古いまま",
    "315 連携健全性": "315 連携健全性・点検",
    "315 連携健全性・点検（Mac）": "315 連携健全性・点検",
    "315 連携健全性・点検（GHA）": "315 連携健全性・点検",
    "315 連携健全性点検": "315 連携健全性・点検",
    "Nody 週1レビュー": "Nody 週1レビュー（確認待ち）",
    "Todoist の片付けを反映しました": "313 Todoist の片付け",
    "今週の件を選ぶ準備ができました": "313 今週のタスクを選ぶ",
    # 復旧の 🟢（jarvis_vpoint_tsite_scheduled.recovered_text）で失敗の赤を閉じる（2026-12-28 アイテム589）
    "Vポイント Tサイト履歴の定期取得が失敗から戻りました": "Vポイント Tサイト履歴の定期取得に失敗しました",
}

SIG_LINE = re.compile(r"判定[:：]\s*(🔴|🟡|🟢|⚪|:red_circle:|:large_yellow_circle:|:large_green_circle:|:white_circle:)\s*(.*)")
EMOJI_COLOR = {
    "🔴": "red", ":red_circle:": "red",
    "🟡": "yellow", ":large_yellow_circle:": "yellow",
    "🟢": "green", ":large_green_circle:": "green", "✅": "green", ":white_check_mark:": "green",
    "⚪": "white", ":white_circle:": "white",
}
# B. 報告の型。番号・名前・（：何をする人か）・】の後ろの状態
REPORT_HEAD = re.compile(
    r"^(?:<@[^>]+>\s*)*【(\d{3})\s+([^：:】｜|]+?)[：:][^】]*】\s*"
    r"(:red_circle:|🔴|:large_yellow_circle:|🟡|:large_green_circle:|🟢|:white_check_mark:|✅|:white_circle:|⚪|:pray:|🙏)?\s*(.*)$"
)
# C. 隊長の報告の中の箇条: ・🔴618 資産記録: …
SUB_LINE = re.compile(r"^[・•]\s*(:red_circle:|🔴)\s*(\d{3})\s+([^:：(（]+?)\s*[:：]\s*(.*)$")
# 大佐の総まとめ・写しの投稿は拾わない
SKIP_HEAD = re.compile(r"大佐｜(夜の総まとめ|必ず見るもの)|ブリーフィング代行|週次KPI報告|再掲｜")
TAG = re.compile(r"^(?:【(?:ops|consult|相談|報告|停止|復旧|日次|失敗|要手当て|要判断|Grok定型報告)】\s*)+")
LEAD_EMOJI = re.compile(r"^(?:\s*(?::[a-z0-9_+\-]+:|[🔴🟡🟢⚪✅📎📌]))+\s*")


# ---------------------------------------------------------------- 鍵と色

def norm_head(head: str) -> str:
    """見出し → 信号の鍵（札・日付・件数・失敗/停止 を外す）"""
    h = LEAD_EMOJI.sub("", head.strip())
    h = TAG.sub("", h)
    h = h.replace("*", "").strip()
    h = re.sub(r"\s*\d{4}-\d{2}-\d{2}", "", h)
    h = re.sub(r"\s*\d{1,2}/\d{1,2}(?:\s*[（(][月火水木金土日][)）])?(?:\s*\d{1,2}:\d{2})?(?:〜\d{1,2}/\d{1,2})?", "", h)
    h = re.sub(r"｜[^｜]*\d+件$", "", h)
    h = re.sub(r"\s*\d+\s*件", "件", h)  # 「競合ファイル 113 件」と「… 100 件」は同じ（2026-12-23 アイテム589）
    h = re.sub(r"（[^）]*(?:\d|からの週)[^）]*）$", "", h)  # 末尾の（12/7(月) からの週…）
    h = re.sub(r"\s+(失敗|停止)$", "", h)
    h = re.sub(r"（確認待ち）$", "", h) if h.startswith("Nody") else h
    h = re.sub(r"\s+", " ", h).strip(" ｜|")
    if re.match(r"^\d{3} ", h):
        h = re.sub(r"係$", "", h)  # 「715 家族会議週次係」と「715 家族会議週次」は同じ
    h = ALIASES.get(h, h)
    return cap_key(h)


KEY_HEAD_MAX = 80   # これより長い見出しは、中身（「…が失敗: 〜」の後ろ）まで入った1行とみなす
KEY_MAX = 200       # red_signal_events.signal_key の check（1〜200字）と同じ


# 見出しの後ろに「: 失敗の詳細（rc1・件数・ok(1)…）」が付いても、鍵は見出しだけにする（長さに関係なく）。
# 詳細が短い日（失敗が1つだけ）に別カードになっていた（2026-12-23 アイテム589・夜のOneDrive写し）
# 「…が失敗から戻った」の 🟢 も同じ見出しで始まるので、同じ鍵になり赤を閉じる。
# Supabase予備（private の supabase_mac_backup.py）は 🟢「…失敗から戻った: 全部 ok」が別の鍵になり、
# 赤の無い鍵として collect で捨てられ、戻った後も赤が残っていた（2027-01-02 アイテム589）
HEAD_ONLY = ("夜のOneDrive写しが失敗", "Supabase予備の取り込みが失敗")


def cap_key(h: str) -> str:
    """長い1行の見出しを、日ごとに変わらない鍵にする。
    例「夜のOneDrive写しが失敗: orca-bots=失敗(rc1:…) …」→「夜のOneDrive写しが失敗」。
    200字を超える鍵は DB の check で投稿全体の upsert を落とす（2026-12-23 red-streaks.yml が失敗・アイテム589）。"""
    for hd in HEAD_ONLY:
        if h.startswith(hd):
            return hd
    if len(h) > KEY_HEAD_MAX:
        m = re.match(r"^(.+?)\s*[:：]\s", h + " ")
        if m and m.group(1).strip():
            h = m.group(1).strip()
    return h if len(h) <= KEY_MAX else h[: KEY_MAX - 1] + "…"


TALLY_MARK = re.compile(r"(?:🔴|🟡|🟢|⚪|:red_circle:|:large_yellow_circle:|:large_green_circle:|:white_circle:)\s*\d+")


def is_tally(line: str) -> bool:
    """色ごとの数を並べた集計の行（🟢22 🟡3 🔴1 ⚪16）。1つの信号の色ではない。"""
    return len(TALLY_MARK.findall(line or "")) >= 2


OTHER_ITEM = re.compile(r"^\s*[・•]\s*(?::[a-z0-9_+\-]+:|[🔴🟡🟢⚪✅])?\s*(\d{3})\s")
OTHER_GROK = re.compile(r"^\s*[・•]\s*(?::[a-z0-9_+\-]+:|[🔴🟡🟢⚪✅])\s*Grok\s")


def other_agent_item(line: str, own_no: str | None) -> bool:
    """別の番号の社員の箇条か（週次まとめの中の各社員の行）。"""
    m = OTHER_ITEM.match(line or "")
    if m:
        return m.group(1) != own_no
    # 週次稼働には番号の無い Grok Bot の行（「・🔴 Grok app_dev …: 今週は動いた跡なし」）も並ぶ。
    # 番号のある社員の投稿の中では別の信号（314 週次の赤の理由に見えていた・2026-12-26 アイテム589）
    return bool(own_no) and bool(OTHER_GROK.match(line or ""))


def color_of(token: str | None) -> str | None:
    return EMOJI_COLOR.get(token or "")


def first_line(text: str) -> str:
    return (text or "").strip().split("\n", 1)[0]


def short(s: str, n: int = 140) -> str:
    s = re.sub(r"<(https?://[^|>]+)\|([^>]+)>", r"\2", s or "")
    s = re.sub(r"<@[A-Z0-9]+>", "", s)
    s = re.sub(r"\s+", " ", s).strip(" ・-")
    return s if len(s) <= n else s[: n - 1] + "…"


@dataclass
class Obs:
    key: str
    color: str  # red / yellow / green / white
    line: str
    form: str  # A / B / C


def parse_message(text: str) -> list[Obs]:
    """1投稿 → 信号の観測（鍵ごとに1つ）"""
    text = text or ""
    head = first_line(text)
    if SKIP_HEAD.search(head):
        return []
    out: dict[str, Obs] = {}
    lines = text.split("\n")
    # A. 判定の行
    for i, ln in enumerate(lines[:4]):
        m = SIG_LINE.search(ln)
        if not m:
            continue
        rest = m.group(2).strip()
        detail = ""
        # 「稼働: 機能した社員 17/42（🟢22 🟡3 🔴1 ⚪16）」のような色ごとの数の行と、
        # 別の社員の箇条（「・🔴 715 家族会議週次係: …」）は、この信号の中身にしない
        # （314 週次の赤の理由が社員1体の🔴に見えていた・2026-12-23 アイテム589）
        own_no = agent_no(norm_head(head))
        later = [x for x in lines[i + 1:] if x.strip() and not SIG_LINE.search(x)
                 and not is_tally(x) and not other_agent_item(x, own_no)]
        red_lines = [x for x in later if re.search(r"🔴|:red_circle:", x)]
        if "—" in rest:
            detail = rest.split("—", 1)[1]
        elif red_lines and color_of(m.group(1)) == "red":
            detail = red_lines[0]
        else:
            # 🟢・⚪ の行（「WeStudy週次: OK」など）は中身にしない
            # リンクだけの行・「715＝…係（説明）」の行も飛ばし、原因の行があればそれを先に
            ok = [x for x in later
                  if not re.match(r"^\s*(🟢|⚪|:large_green_circle:|:white_circle:)", x)
                  and not re.fullmatch(r"\s*<https?://[^>]+>\s*", x)
                  and not re.match(r"^\s*\d{3}＝", x)]
            cause = [x for x in ok if re.match(r"^\s*[-・]?\s*(原因|エラー)\s*[:：]", x)]
            # 赤で🔴の行が無い時は、件数の行（「コミット108件／要確認16件」）より指摘の箇条（・…）を先に
            bullets = [x for x in ok if re.match(r"^\s*[・•]", x)] if color_of(m.group(1)) == "red" else []
            detail = (cause or bullets or ok or [""])[0]
        hb = REPORT_HEAD.match(head)
        key = cap_key(f"{hb.group(1)} {hb.group(2).strip()}") if hb else norm_head(head)
        if GROK_HEAD.match(head) and GROK_TO_CONSULT.search(text):
            key = cap_key(key + CONSULT_SUFFIX)
        col = color_of(m.group(1)) or "white"
        # 自動で入った判定（「判定: 🔴 要対応」だけ）が見出しの先頭の色と食い違う時は、見出しの色を使う。
        # 投稿部品が #consult の既定で 🔴 を足していた（313「🟢 Todoist の片付けを反映しました」・2026-12-24 アイテム589）
        ml = LEAD_ICON.match(head)
        lead = color_of(ml.group(1)) if ml else None
        if lead and lead != col and rest in AUTO_LABELS:
            col = lead
        if key:
            out[key] = Obs(key, col, short(detail or rest), "A")
        break
    # B・C. 報告の型（何行あってもよい）
    for ln in lines:
        ln = ln.strip()
        mb = REPORT_HEAD.match(ln)
        if mb:
            key = norm_head(f"{mb.group(1)} {mb.group(2).strip()}")
            col = color_of(mb.group(3))
            rest = mb.group(4) or ""
            if col is None:
                if re.match(r"^(0件|済)", rest):
                    col = "green"
                elif re.match(r"^(止まった)", rest):
                    col = "red"
                elif re.match(r"^(途中|頼む)", rest) or mb.group(3) in (":pray:", "🙏"):
                    col = "yellow"
            if col and key not in out:
                out[key] = Obs(key, col, short(rest), "B")
            continue
        mc = SUB_LINE.match(ln)
        if mc:
            key = norm_head(f"{mc.group(2)} {mc.group(3).strip()}")
            if key not in out:
                out[key] = Obs(key, "red", short(mc.group(4)), "C")
    return list(out.values())


LEAD_ICON = re.compile(r"^\s*(🔴|🟡|🟢|:red_circle:|:large_yellow_circle:|:large_green_circle:)")
AUTO_LABELS = ("要対応", "遅れ気味", "回っています")  # jarvis_slack_signal.LABEL_JA（自動で足した判定の文言）

# Grok Bot の定型報告は、#report の週次・月次（🟢）と #consult の相談・判断依頼・要ボス判断（🔴 要対応）が
# 同じ見出し（「リソース経営部長」など）で来る。1つの信号にすると、ボスの判断が済んでいなくても
# 次の週次の 🟢 で赤が閉じ、同じ日の数秒後の 🟢 では出た日に消えていた（2027-01-01 アイテム589）。
# #consult の分は「｜ボスへの相談」を付けた別の信号にし、🟢 の報告では閉じない（8日赤が来ないか、人の「解消」で閉じる）。
GROK_HEAD = re.compile(r"^\s*【Grok定型報告】")
GROK_TO_CONSULT = re.compile(r"^\s*[・•]\s*ch\s*[:：]\s*#consult\b", re.M)
CONSULT_SUFFIX = "｜ボスへの相談"  # 画面 lib/redStreaks.ts の CONSULT_SUFFIX と同じ（既定の段階を「松野さんの判断待ち」にする）
GROK_KIND = re.compile(r"^種別\s*[:：]")


def split_consult(key: str, channel: str | None, line: str | None) -> str:
    """保存済みの観測（鍵・チャンネル・中身の1行）を今の鍵にそろえる。#consult の Grok 定型報告だけ分ける。"""
    if channel != "consult" or key.endswith(CONSULT_SUFFIX) or agent_no(key) or not GROK_KIND.match(line or ""):
        return key
    return cap_key(key + CONSULT_SUFFIX)


COUNT_IN_KEY = re.compile(r"\s*\d+\s+件")


def rekey(key: str) -> str:
    """保存済みの古い鍵を今の鍵にそろえる。件数を空白つきで書いた見出し（「競合ファイル 113 件」）は
    件数ごとに別の信号になり、0件に戻った🟢でも閉じなかった（2026-12-23 アイテム589）。"""
    nk = cap_key(COUNT_IN_KEY.sub("件", key)) if COUNT_IN_KEY.search(key) else key
    return cap_key(nk) if nk.startswith(HEAD_ONLY) else nk


def merged_rows(known: set[str], live: set[str], today: date) -> list[dict[str, Any]]:
    """鍵をそろえて別の信号にまとまった古い行を閉じる（消さない）。値の欄に、まとめた先の ID を書く。"""
    rows = []
    for k in sorted(known - live):
        nk = rekey(k)
        if nk != k and nk in live:
            rows.append({"signal_key": k, "id": signal_id(k), "is_open": False, "over_line": False, "closed_on": today.isoformat(),
                         "closed_why": "quiet", "latest_line": f"→ {signal_id(nk)} にまとめた（件数違いの同じ信号）",
                         "updated_at": datetime.now(timezone.utc).isoformat()})
    return rows


def cleared_rows(open_keys: set[str], live: set[str], events: Iterable[Event], today: date) -> list[dict[str, Any]]:
    """読み直しで赤が1件も残らなくなった、開いたままの行を閉じる（消さない）。
    build_signal_rows は赤のある信号の行しか作らないので、誤った赤だけで開いた行は書き直されず残っていた
    （313 の2件・2026-12-25 アイテム589）。観測が1件も無い信号は、根拠が無いので触らない。"""
    seen = {e.key for e in events}
    rows = []
    for k in sorted(open_keys):
        nk = rekey(k)
        if nk in live or nk not in seen:
            continue
        split = cap_key(nk + CONSULT_SUFFIX)
        why = (f"→ {signal_id(split)} に分けた（#consult の相談は週次の🟢では閉じない）" if split in live
               else "投稿を読み直したら赤ではなかったので閉じた")
        rows.append({"signal_key": k, "id": signal_id(k), "is_open": False, "over_line": False,
                     "closed_on": today.isoformat(), "closed_why": "quiet",
                     "first_red_on": None, "last_red_on": None, "run_days": 0, "red_days": 0, "red_posts": 0, "runs_total": 0,
                     "latest_line": why,
                     "updated_at": datetime.now(timezone.utc).isoformat()})
    return rows


# 正常に戻っても Slack に 🟢 を出さない信号 → 元の見張りが今の状態を書く sync_meta の鍵。
# 516 は緑の日は何も投稿しない決まりなので、直っても最後の赤から8日カードが残っていた（2026-12-26 アイテム589）。
SOURCE_META: dict[str, str] = {
    "516 業者開拓フォロー｜S2地場紹介": "vendor_outreach_stall",
    "516 業者開拓フォロー｜S9管理会社": "vendor_outreach_stall_s9",
}
SOURCE_MAX_AGE_HOURS = 36  # これより古い状態は「見張りが止まっている」かもしれないので、緑でも閉じない


def recovery_event(key: str, value: Any, last_red: date, now: datetime) -> Event | None:
    """元の見張りの状態から 🟢 の観測を作る。条件が1つでも欠けたら None（赤のまま）。"""
    try:
        v = json.loads(value) if isinstance(value, str) else value
        at = datetime.fromisoformat(str(v["at"]))
        sent = date.fromisoformat(str(v["last_contacted"])[:10])
        if at.tzinfo is None:
            return None
    except (KeyError, TypeError, ValueError):
        return None
    if v.get("health") != "green" or v.get("stall_status") != "ok":
        return None
    if not timedelta(0) <= now - at <= timedelta(hours=SOURCE_MAX_AGE_HOURS):
        return None
    day = at.astimezone(JST).date()
    if not last_red < sent <= day:  # 赤の後に実際に送れた日があること（赤と同じ日の送信では閉じない）
        return None
    return Event(key, f"{at.timestamp():.6f}", day, "green",
                 f"元の見張りが正常（最終の送信 {sent.month}/{sent.day}）。Slack の投稿ではなく sync_meta から", poster="516 の見張り")


def source_recoveries(events: list[Event], now: datetime) -> list[Event]:
    """今赤の信号のうち、元の見張りが正常に戻っている物の 🟢 の観測。"""
    last_red: dict[str, date] = {}
    for key in SOURCE_META:
        rs = runs_of([e for e in events if e.key == key], now.astimezone(JST).date())
        if rs and rs[-1].closed_on is None:
            last_red[key] = rs[-1].last
    if not last_red:
        return []
    rows = rest("GET", f"sync_meta?key=in.({','.join(SOURCE_META[k] for k in last_red)})&select=key,value") or []
    vals = {r["key"]: r["value"] for r in rows}
    found = (recovery_event(k, vals.get(SOURCE_META[k]), d, now) for k, d in last_red.items())
    return [e for e in found if e]


# 成功も失敗も自分で Slack に出す信号。314 週次の「失敗 2/3 回」は週内の失敗の数の写しで、新しい失敗ではない。
# 自分の 🟢 が最新なのに、その写しで翌土曜に新しい赤が始まっていた（715・2026-12-26 アイテム589）。
# 失敗を自分で投稿しない社員をここに足すと、本当の失敗を隠すので足さない。
SELF_REPORTING = {"715 家族会議週次"}
TALLY_COPY = re.compile(r"^失敗 \d+/\d+ 回")


def settle_copies(events: list[Event]) -> int:
    """🟢 の後に来た「失敗 n/m 回」の写しを ⚪ に変える（最新の本人の投稿が 🟢 の時だけ）。変えた数を返す。"""
    last: dict[str, str] = {}
    n = 0
    for e in sorted(events, key=lambda e: float(e.ts)):
        if e.key not in SELF_REPORTING:
            continue
        if TALLY_COPY.match(e.line):
            if e.color == "red" and last.get(e.key) == "green":
                e.color, n = "white", n + 1
            continue
        last[e.key] = e.color
    return n


def event_row(e: Event) -> dict[str, Any]:
    return {
        "signal_key": e.key, "signal_id": signal_id(e.key), "ts": e.ts, "day": e.day.isoformat(), "color": e.color,
        "line": e.line[:300], "channel": e.channel, "permalink": e.permalink, "poster": e.poster[:60],
        "replies": e.replies, "posted_at": datetime.fromtimestamp(float(e.ts), timezone.utc).isoformat(),
    }


def signal_id(key: str) -> str:
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]


def agent_no(key: str) -> str | None:
    m = re.match(r"^(\d{3})\s", key)
    return m.group(1) if m else None


# ---------------------------------------------------------------- 続き方

@dataclass
class Run:
    first: date
    last: date
    red_days: int = 0
    red_posts: int = 0
    closed_on: date | None = None
    closed_why: str | None = None  # green / quiet


@dataclass
class Event:
    key: str
    ts: str
    day: date
    color: str
    line: str = ""
    channel: str = ""
    permalink: str = ""
    poster: str = ""
    replies: list[dict[str, Any]] = field(default_factory=list)


def runs_of(events: Iterable[Event], as_of: date, gap_days: int = GAP_DAYS) -> list[Run]:
    """日ごとに見て、赤の続き（Run）を古い順に返す。as_of より後の投稿は見ない。"""
    by_day: dict[date, list[Event]] = {}
    for e in sorted(events, key=lambda e: e.ts):
        if e.day <= as_of:
            by_day.setdefault(e.day, []).append(e)
    runs: list[Run] = []
    cur: Run | None = None
    for d in sorted(by_day):
        evs = by_day[d]
        if cur and (d - cur.last).days > gap_days:
            cur.closed_on, cur.closed_why = cur.last + timedelta(days=gap_days), "quiet"
            cur = None
        reds = [e for e in evs if e.color == "red"]
        if reds:
            if cur is None:
                cur = Run(first=d, last=d)
                runs.append(cur)
            cur.last = d
            cur.red_days += 1
            cur.red_posts += len(reds)
        if cur and evs[-1].color == "green":
            cur.closed_on, cur.closed_why = d, "green"
            cur = None
    if cur and (as_of - cur.last).days > gap_days:
        cur.closed_on, cur.closed_why = cur.last + timedelta(days=gap_days), "quiet"
    return runs


def span_days(r: Run) -> int:
    return (r.last - r.first).days + 1


def snapshot(events_by_key: dict[str, list[Event]], as_of: date, line_days: int) -> tuple[int, int]:
    """as_of の日の「今赤」と「線越え」の数"""
    open_n = over = 0
    for evs in events_by_key.values():
        rs = runs_of(evs, as_of)
        if rs and rs[-1].closed_on is None:
            open_n += 1
            if (as_of - rs[-1].first).days + 1 >= line_days:
                over += 1
    return open_n, over


# ---------------------------------------------------------------- 社員・隊長

def load_team() -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
    """社員（番号→役割の名前・室）と室の隊長。室の番号（100・600…）は室の名前を役割として持つ。"""
    agents: dict[str, dict[str, Any]] = {}
    try:
        team = json.loads(TEAM_JSON.read_text(encoding="utf-8"))
        for d in team.get("departments") or []:
            agents[str(d.get("id"))] = {"name": d.get("name"), "department_id": d.get("id")}
        for a in team.get("agents") or []:
            agents[str(a.get("id"))] = a
    except (OSError, ValueError):
        pass
    captains: dict[str, str] = {}
    try:
        faces = json.loads(FACES_JSON.read_text(encoding="utf-8"))
        for room, cap in (faces.get("rooms") or {}).items():
            captains[room] = (faces.get("captains") or {}).get(cap, {}).get("username", "")
    except (OSError, ValueError):
        pass
    return agents, captains


def who_of(key: str, poster: str, agents: dict[str, dict[str, Any]], captains: dict[str, str]) -> tuple[str | None, str | None, str | None]:
    """(社員の役割の名前, 室, 担当の隊長)"""
    no = agent_no(key)
    if not no:
        return None, None, poster or None
    a = agents.get(no)
    room = str(a.get("department_id")) if a else (no[0] + "00")
    role = a.get("name") if a else None
    return role, room, captains.get(room) or poster or None


# ---------------------------------------------------------------- Slack

def slack_get(method: str, params: dict[str, str], token: str) -> dict[str, Any]:
    for attempt in range(4):
        req = urllib.request.Request(
            f"https://slack.com/api/{method}?" + urllib.parse.urlencode(params),
            headers={"Authorization": f"Bearer {token}"},
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                d = json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 429:
                time.sleep(int(e.headers.get("Retry-After", "3")) + 1)
                continue
            raise RuntimeError(f"Slack {method} HTTP {e.code}") from None
        if d.get("ok"):
            return d
        if d.get("error") == "ratelimited":
            time.sleep(3 + attempt * 2)
            continue
        raise RuntimeError(f"Slack {method}: {d.get('error')}")
    raise RuntimeError(f"Slack {method}: ratelimited")


def fetch_channel(cid: str, oldest: float, token: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    cursor = None
    while True:
        q = {"channel": cid, "oldest": f"{oldest:.0f}", "limit": "200"}
        if cursor:
            q["cursor"] = cursor
        d = slack_get("conversations.history", q, token)
        out.extend(d.get("messages") or [])
        cursor = (d.get("response_metadata") or {}).get("next_cursor")
        if not cursor:
            return out


def fetch_replies(cid: str, ts: str, token: str, names: dict[str, str]) -> list[dict[str, Any]]:
    from jarvis_slack_captain import is_jarvis_app

    d = slack_get("conversations.replies", {"channel": cid, "ts": ts, "limit": "50"}, token)
    reps = []
    for m in (d.get("messages") or [])[1:]:
        who = m.get("username") or (m.get("bot_profile") or {}).get("name") or names.get(m.get("user") or "", "") or "人"
        reps.append({"ts": m.get("ts"), "who": who, "text": short(m.get("text") or "", 200),
                     "jarvis_app": is_jarvis_app(m)})
    return reps


def application_thread_recoveries(events: Iterable[Event]) -> list[Event]:
    """申込同期の既知の復旧返信だけを緑の観測にする（新しい定時・DB定義は不要）。"""
    from kamiooya_application_runner import RECOVERY_TEXT, SYNC_HEAD

    recovered = []
    for event in events:
        if event.color != "red" or event.key != norm_head(SYNC_HEAD):
            continue
        for reply in event.replies:
            text = str(reply.get("text") or "").replace(":large_green_circle:", "🟢")
            ts = str(reply.get("ts") or "")
            if reply.get("jarvis_app") and text == RECOVERY_TEXT and ts and float(ts) > float(event.ts):
                recovered.append(Event(event.key, ts, ts_day(ts), "green", RECOVERY_TEXT,
                                       event.channel, permalink(CHANNELS[event.channel], ts), str(reply.get("who") or "")))
    return recovered


def poster_of(m: dict[str, Any], names: dict[str, str]) -> str:
    return m.get("username") or (m.get("bot_profile") or {}).get("name") or names.get(m.get("user") or "", "") or ""


def permalink(cid: str, ts: str) -> str:
    return f"{SLACK_WS}/archives/{cid}/p{ts.replace('.', '')}"


def ts_day(ts: str) -> date:
    return datetime.fromtimestamp(float(ts), JST).date()


def events_from_slack(msgs_by_ch: dict[str, list[dict[str, Any]]], names: dict[str, str]) -> list[tuple[Event, dict[str, Any]]]:
    out = []
    for ch, msgs in msgs_by_ch.items():
        cid = CHANNELS[ch]
        for m in msgs:
            if m.get("subtype") in ("channel_join", "tombstone"):
                continue
            ts = m.get("ts")
            if not ts:
                continue
            for o in parse_message(m.get("text") or ""):
                ev = Event(o.key, ts, ts_day(ts), o.color, o.line, ch, permalink(cid, ts), poster_of(m, names))
                out.append((ev, m))
    return out


# ---------------------------------------------------------------- Supabase

def load_env() -> None:
    for f in (Path.home() / "git-repos" / ".env.jarvis_private", REPO / ".env.jarvis_private"):
        if not f.is_file():
            continue
        for line in f.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.replace("export ", "").strip()
            if (k.startswith("JARVIS_SUPABASE_") or k == "SLACK_BOT_TOKEN") and k not in os.environ:
                os.environ[k] = v.strip().strip('"').strip("'")
        return


def rest(method: str, path: str, body: Any = None, *, prefer: str = "") -> Any:
    url = (os.environ.get("JARVIS_SUPABASE_URL") or "").strip().rstrip("/")
    key = (os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not url or not key:
        raise RuntimeError("JARVIS_SUPABASE_* 未設定")
    headers = {"apikey": key, "Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    if prefer:
        headers["Prefer"] = prefer
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(f"{url}/rest/v1/{path}", data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Supabase {path.split('?')[0]} HTTP {e.code}: {e.read().decode('utf-8', 'replace')[:160]}") from None
    return json.loads(raw) if raw.strip() else None


def upsert(table: str, rows: list[dict[str, Any]], conflict: str) -> None:
    for i in range(0, len(rows), 200):
        rest("POST", f"{table}?on_conflict={conflict}", rows[i:i + 200], prefer="resolution=merge-duplicates,return=minimal")


def read_line_days() -> int:
    try:
        rows = rest("GET", "sync_meta?key=eq.red_streak_settings&select=value") or []
        v = json.loads(rows[0]["value"]) if rows else {}
        n = int(v.get("line_days") or DEFAULT_LINE_DAYS)
        return n if 1 <= n <= 60 else DEFAULT_LINE_DAYS
    except (RuntimeError, ValueError, KeyError, TypeError):
        return DEFAULT_LINE_DAYS


def read_events(since: date) -> list[Event]:
    out: list[Event] = []
    for page in range(50):
        rows = rest(
            "GET",
            f"red_signal_events?day=gte.{since.isoformat()}&select=signal_key,ts,day,color,line,channel&order=ts.asc&offset={page * 1000}&limit=1000",
        ) or []
        out.extend(Event(split_consult(rekey(r["signal_key"]), r.get("channel"), r.get("line")), r["ts"],
                         date.fromisoformat(r["day"]), r["color"]) for r in rows)
        if len(rows) < 1000:
            break
    # 古い鍵の行と今の鍵の行が同じ投稿（ts）を2回数えないように
    seen: set[tuple[str, str]] = set()
    uniq = []
    for e in out:
        if (e.key, e.ts) not in seen:
            seen.add((e.key, e.ts))
            uniq.append(e)
    return uniq


# ---------------------------------------------------------------- collect

def build_signal_rows(events: list[Event], latest: dict[str, Event], today: date, line_days: int,
                      agents: dict[str, dict[str, Any]], captains: dict[str, str]) -> list[dict[str, Any]]:
    by_key: dict[str, list[Event]] = {}
    for e in events:
        by_key.setdefault(e.key, []).append(e)
    rows = []
    for key, evs in by_key.items():
        rs = runs_of(evs, today)
        if not rs:
            continue
        r = rs[-1]
        lr = latest.get(key)
        role, room, captain = who_of(key, lr.poster if lr else "", agents, captains)
        span = span_days(r)
        rows.append({
            "id": signal_id(key),
            "signal_key": key,
            "agent_no": agent_no(key),
            "role_name": role,
            "room": room,
            "captain": captain,
            "first_red_on": r.first.isoformat(),
            "last_red_on": r.last.isoformat(),
            "run_days": span,
            "red_days": r.red_days,
            "red_posts": r.red_posts,
            "is_open": r.closed_on is None,
            "closed_on": r.closed_on.isoformat() if r.closed_on else None,
            "closed_why": r.closed_why,
            "over_line": r.closed_on is None and (today - r.first).days + 1 >= line_days,
            "runs_total": len(rs),
            "latest_line": lr.line if lr else None,
            "latest_permalink": lr.permalink if lr else None,
            "latest_channel": lr.channel if lr else None,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        })
    return rows


def cmd_collect(args: argparse.Namespace) -> int:
    if os.environ.get("JARVIS_RED_STREAKS_DISABLE") == "1":
        print("停止中（JARVIS_RED_STREAKS_DISABLE=1）")
        return 0
    load_env()
    token = os.environ.get("SLACK_BOT_TOKEN", "").strip()
    if not token:
        print("SLACK_BOT_TOKEN 未設定", file=sys.stderr)
        return 1
    now = datetime.now(JST)
    today = now.date()
    since = max(START, today - timedelta(days=args.days))
    oldest = datetime.combine(since, datetime.min.time(), JST).timestamp()
    errors: list[str] = []
    msgs: dict[str, list[dict[str, Any]]] = {}
    for ch, cid in CHANNELS.items():
        try:
            msgs[ch] = fetch_channel(cid, oldest, token)
        except RuntimeError as e:
            errors.append(f"{ch}: {e}")
            msgs[ch] = []
    names = {}
    pairs = events_from_slack(msgs, names)
    settle_copies([ev for ev, _ in pairs])
    red_keys = {ev.key for ev, _ in pairs if ev.color == "red"}
    known: set[str] = set()
    open_keys: set[str] = set()
    if args.push:
        try:
            stored = rest("GET", "red_signals?select=signal_key,is_open&limit=2000") or []
            known = {r["signal_key"] for r in stored}
            open_keys = {r["signal_key"] for r in stored if r["is_open"]}
        except RuntimeError as e:
            errors.append(str(e))
    keep = red_keys | known
    pairs = [(ev, m) for ev, m in pairs if ev.key in keep]
    # スレッドで手を打った記録（赤の投稿で返信がある物だけ）
    n_threads = 0
    for ev, m in pairs:
        if ev.color == "red" and int(m.get("reply_count") or 0) > 0:
            try:
                ev.replies = fetch_replies(CHANNELS[ev.channel], ev.ts, token, names)
                n_threads += 1
            except RuntimeError as e:
                errors.append(f"replies: {e}")
    line_days = read_line_days() if args.push else DEFAULT_LINE_DAYS
    new_events = [ev for ev, _ in pairs]
    new_events.extend(application_thread_recoveries(new_events))
    print(f"# 読んだ投稿 {sum(len(v) for v in msgs.values())}・信号の観測 {len(new_events)}（赤 {sum(1 for e in new_events if e.color == 'red')}）"
          f"・信号 {len(keep)}・スレッド {n_threads}・線 {line_days}日")
    if errors:
        print(f"# 読めなかった元 {len(errors)}: " + " / ".join(e[:80] for e in errors))
    if not args.push:
        all_events = new_events
    else:
        upsert("red_signal_events", [event_row(e) for e in new_events], "signal_key,ts")
        all_events = read_events(START)
    try:
        recovered = source_recoveries(all_events, now)
    except RuntimeError as e:
        recovered = []
        errors.append(f"元の見張り: {e}")
    if recovered:
        if args.push:
            upsert("red_signal_events", [event_row(e) for e in recovered], "signal_key,ts")
        all_events = all_events + recovered
        print(f"# 元の見張りが正常に戻っていて閉じる信号 {len(recovered)}: " + " ".join(signal_id(e.key) for e in recovered))
    latest_red: dict[str, Event] = {}
    for e in sorted(new_events, key=lambda e: e.ts):
        if e.color == "red":
            latest_red[e.key] = e
    agents, captains = load_team()
    sig_rows = build_signal_rows(all_events, latest_red, today, line_days, agents, captains)
    # 収集の窓より古い信号は latest_* を上書きしない
    for r in sig_rows:
        if r["latest_line"] is None:
            for k in ("latest_line", "latest_permalink", "latest_channel"):
                r.pop(k)
    by_key: dict[str, list[Event]] = {}
    for e in all_events:
        by_key.setdefault(e.key, []).append(e)
    metric_rows = []
    d = START
    while d <= today:
        o, ov = snapshot(by_key, d, line_days)
        metric_rows.append({"metric": "red_streak_open", "entity": "all", "recorded_at": d.isoformat(), "value": o,
                            "unit": "件", "payload": {"over_line": ov, "line_days": line_days}})
        d += timedelta(days=1)
    n_open = sum(1 for r in sig_rows if r["is_open"])
    n_over = sum(1 for r in sig_rows if r["over_line"])
    print(f"# 今赤 {n_open}・線越え {n_over}・解消 {len(sig_rows) - n_open}")
    if args.push:
        # 一部の行に無い列があると PostgREST が弾くので、latest_* の有無で分けて書く
        full = [r for r in sig_rows if "latest_line" in r]
        part = [r for r in sig_rows if "latest_line" not in r]
        if full:
            upsert("red_signals", full, "signal_key")
        if part:
            upsert("red_signals", part, "signal_key")
        live = {r["signal_key"] for r in sig_rows}
        cleared = cleared_rows(open_keys, live, all_events, today)
        if cleared:
            upsert("red_signals", cleared, "signal_key")
            print(f"# 読み直しで赤が無くなり閉じた信号 {len(cleared)}")
        merged = merged_rows(known, live, today)
        if merged:
            upsert("red_signals", merged, "signal_key")
            print(f"# まとめて閉じた古い鍵 {len(merged)}")
        upsert("metrics", metric_rows, "metric,entity,recorded_at")
        meta = {"generated_at": datetime.now(timezone.utc).isoformat(), "since": since.isoformat(), "errors": errors[:5],
                "posts": sum(len(v) for v in msgs.values()), "signals": len(sig_rows), "open": n_open, "over_line": n_over}
        upsert("sync_meta", [{"key": "red_streak_meta", "value": json.dumps(meta, ensure_ascii=False),
                              "updated_at": datetime.now(timezone.utc).isoformat()}], "key")
        print("# 保存しました")
    return 2 if errors else 0


# ---------------------------------------------------------------- 人が書く: 段階・次に見る日・線

def cmd_list(args: argparse.Namespace) -> int:
    load_env()
    rows = rest("GET", "red_signals?is_open=eq.true&select=id,signal_key,role_name,captain,first_red_on,run_days,red_posts&order=run_days.desc") or []
    st = {r["signal_id"]: r for r in (rest("GET", "red_signal_stage?select=signal_id,stage,next_look_on") or [])}
    for r in rows:
        s = st.get(r["id"]) or {}
        print(f"{r['id']}  {r['run_days']:>2}日（{r['red_posts']}回）  {r['signal_key']}  "
              f"隊長:{r.get('captain') or '—'}  段階:{STAGES.get(s.get('stage') or '', '—')}  次:{s.get('next_look_on') or '—'}")
    return 0


def cmd_set(args: argparse.Namespace) -> int:
    load_env()
    if args.stage and args.stage not in STAGES:
        print(f"--stage は {', '.join(STAGES)} のどれか", file=sys.stderr)
        return 1
    if args.next:
        date.fromisoformat(args.next)
    sig = rest("GET", f"red_signals?id=eq.{urllib.parse.quote(args.id)}&select=id,signal_key") or []
    if not sig:
        print(f"信号 {args.id} が見つかりません（list で ID を見る）", file=sys.stderr)
        return 1
    prev = (rest("GET", f"red_signal_stage?signal_id=eq.{args.id}&select=stage,next_look_on") or [{}])
    prev = prev[0] if prev else {}
    now = datetime.now(timezone.utc).isoformat()
    row = {"signal_id": args.id, "signal_key": sig[0]["signal_key"],
           "stage": args.stage or prev.get("stage"), "next_look_on": args.next or prev.get("next_look_on"),
           "updated_by": args.by, "note": args.note, "updated_at": now}
    upsert("red_signal_stage", [row], "signal_id")
    rest("POST", "red_signal_stage_log", [{k: row[k] for k in ("signal_id", "signal_key", "stage", "next_look_on", "note")}
                                         | {"by_name": args.by, "created_at": now}], prefer="return=minimal")
    print(f"{sig[0]['signal_key']}: 段階 {STAGES.get(row['stage'] or '', '—')}・次に見る日 {row['next_look_on'] or '—'}（{args.by}）")
    return 0


def cmd_line(args: argparse.Namespace) -> int:
    load_env()
    if not 1 <= args.days <= 60:
        print("--days は 1〜60", file=sys.stderr)
        return 1
    v = {"line_days": args.days, "by": args.by, "at": datetime.now(timezone.utc).isoformat()}
    upsert("sync_meta", [{"key": "red_streak_settings", "value": json.dumps(v, ensure_ascii=False),
                          "updated_at": v["at"]}], "key")
    print(f"上げる線を {args.days}日にしました（次の収集から数え直し）")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("collect")
    c.add_argument("--push", action="store_true")
    c.add_argument("--dry-run", action="store_true")
    c.add_argument("--days", type=int, default=FETCH_DAYS)
    sub.add_parser("list")
    s = sub.add_parser("set")
    s.add_argument("--id", required=True)
    s.add_argument("--stage", choices=list(STAGES))
    s.add_argument("--next", help="次に見る日 YYYY-MM-DD")
    s.add_argument("--by", required=True, help="書いた人（ラス隊長・大佐など）")
    s.add_argument("--note", default=None)
    ln = sub.add_parser("line")
    ln.add_argument("--days", type=int, required=True)
    ln.add_argument("--by", required=True)
    args = p.parse_args(argv)
    if args.cmd == "collect":
        if args.dry_run:
            args.push = False
        return cmd_collect(args)
    return {"list": cmd_list, "set": cmd_set, "line": cmd_line}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
