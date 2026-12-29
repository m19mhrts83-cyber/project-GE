#!/usr/bin/env python3
"""KPI タブ（/kpi・アイテム366）用に、Mac にしか無い数字を Supabase へ写す（読むだけ・AI を呼ばない）。

  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  python3 scripts/jarvis_kpi_mac_push.py          # 表示だけ
  python3 scripts/jarvis_kpi_mac_push.py --push   # sync_meta.kpi_mac_sources と metrics へ写す（朝の Mac 更新で毎日）

集めるもの:
  - LINE の本文取得率 … CHRLINE 点検の結果（line_unofficial_poc/.line_auth/.chrline_line_health_last.json の textual_rate_pct）
  - 大きなプロジェクトの進捗 … config/kpi_projects.json の入口アイテムと、関係するアイテム（Orca の全ボットのアイテム）
    残り・済み・最後に動いた日・ここ14日で済んだ数（完了の見込みは画面で計算）
  - 話者判定の迷い … jarvis_speakly_label.py の state.json（録音ごとの件数と日付だけ。録音ID・人名・発言は写さない）
取れない物は error に理由を書き、値は入れない（0 と偽らない）。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

JST = timezone(timedelta(hours=9))
REPO = Path(__file__).resolve().parents[1]
LINE_HEALTH_PATH = REPO / "line_unofficial_poc" / ".line_auth" / ".chrline_line_health_last.json"
PROJECTS_PATH = REPO / "config" / "kpi_projects.json"
SYNC_KEY = "kpi_mac_sources"
# 判断待ちの合算（Orca の Needs you＋デスクの確認待ち）の中央値。Orca だけの kpi_wait_median_days とは物差しが違うので別名で残す
WAIT_ALL_METRIC = "kpi_wait_median_all_days"
OPEN = {"needs_you", "in_progress", "waiting", "planned"}
DONE = {"done"}


def now_iso() -> str:
    return datetime.now(JST).isoformat(timespec="seconds")


def line_health(path: Path = LINE_HEALTH_PATH) -> dict[str, Any]:
    if not path.is_file():
        return {"error": "CHRLINE 点検の結果ファイルが無い"}
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return {"error": f"読めない: {type(e).__name__}"}
    rate = d.get("textual_rate_pct")
    seen, textual = d.get("decode_seen"), d.get("decode_textual")
    # 率と補足の分母をそろえる: 補足に出す「見た N件のうち M件」から割る。
    # 点検ファイルの textual_rate_pct は decode_rate_base（直近の少数件）で割った別の値で、補足と食い違っていた（2026-12-12）。
    if isinstance(seen, (int, float)) and isinstance(textual, (int, float)) and seen > 0:
        rate = round(100 * textual / seen, 1)
    if not isinstance(rate, (int, float)):
        return {"error": "textual_rate_pct が無い", "generated_at": d.get("generated_at")}
    return {
        "textual_rate_pct": float(rate),
        "decode_seen": d.get("decode_seen"),
        "decode_textual": d.get("decode_textual"),
        "rate_base_in_file": d.get("decode_rate_base"),
        # やり取りに残っている「本文なし」の印の数。0 なら欠けは無く、率を良し悪しに使わない（画面側で判定）
        "missing_blocks": d.get("total_placeholder_blocks"),
        "generated_at": d.get("generated_at"),
    }


def _speaker_counts(stats: Any) -> tuple[int, int] | None:
    """録音1本の（話者を付けた区間, うち迷い）。件数の無い古い記録は、残っている割合（0.1%刻み）から戻す。"""
    if not isinstance(stats, dict):
        return None
    j, u = stats.get("judged"), stats.get("unsure")
    if isinstance(j, int) and isinstance(u, int):
        return j, u
    n, none, up = stats.get("rows"), stats.get("none_pct"), stats.get("unsure_pct")
    if not all(isinstance(v, (int, float)) for v in (n, none, up)):
        return None
    return n - round(n * none / 100), round(n * up / 100)


def speaker_unsure(state_path: Path | None = None, src: Path | None = None, now_ts: float | None = None) -> dict[str, Any]:
    """声紋の話者判定（アイテム364）の迷い。録音の古い順に日付と件数だけ。読めない時は error（0 と偽らない）。"""
    import jarvis_speakly_label as sl

    p = state_path or sl.state_dir() / "state.json"
    if not p.is_file():
        return {"error": "話者判定の記録（state.json）が無い"}
    try:
        state = json.loads(p.read_text(encoding="utf-8"))
        recs = state["recordings"]
        rows, bad = [], 0
        for v in recs.values():
            if v.get("status") != "done":
                bad += 1
                continue
            c = _speaker_counts(v.get("stats"))
            if c is None or c[0] <= 0:
                continue
            # 出力名は <録音の日>_<時刻>_…。無ければ処理した日時
            name = Path(str(v.get("out") or "")).name
            key = name[:15] if re.match(r"\d{4}-\d\d-\d\d_\d{4}", name) else str(v.get("at") or "")
            rows.append((key, {"day": key[:10], "judged": c[0], "unsure": c[1]}))
    except (OSError, ValueError, KeyError, AttributeError, TypeError) as e:
        return {"error": f"読めない: {type(e).__name__}"}
    rows.sort(key=lambda r: r[0])
    out: dict[str, Any] = {"recordings": [r for _, r in rows][-40:], "total": len(rows), "not_done": bad}
    try:  # 36時間たっても話者判定に拾われていない録音（毎晩の処理が止まっている印）。数えられない時は入れない
        ts = now_ts if now_ts is not None else datetime.now(JST).timestamp()
        out["late"] = sum(
            1 for rid, o, t in sl.recordings(src or sl.speakly_dir())
            if sl.needs_work(rid, o, t, state) == "todo" and ts - max(o.stat().st_mtime, t.stat().st_mtime) > 36 * 3600
        )
    except OSError:
        pass
    return out


def _orca(args: list[str]) -> dict[str, Any]:
    out = subprocess.run(["orca", *args, "--json"], capture_output=True, text=True, timeout=60)
    d = json.loads(out.stdout or "{}")
    if not d.get("ok"):
        raise RuntimeError(str((d.get("error") or {}).get("message") or out.stderr)[:160])
    return d.get("result") or {}


def all_items(max_pages: int = 10) -> list[dict[str, Any]]:
    """全ボットのアイテム（閉じた物も）。同じ uid は1つにまとめる。"""
    bots = [b.get("name") for b in (_orca(["bot", "list"]).get("bots") or []) if b.get("name")]
    seen: dict[str, dict[str, Any]] = {}
    for name in bots:
        cursor = None
        for _ in range(max_pages):
            args = ["bot", "item", "list", "--bot", name, "--everyone", "--all", "--limit", "100"]
            if cursor:
                args += ["--cursor", cursor]
            r = _orca(args)
            for it in r.get("items") or []:
                seen[str(it.get("uid") or f"{name}:{it.get('number')}")] = it
            cursor = r.get("nextCursor")
            if not cursor:
                break
    return list(seen.values())


def _text(it: dict[str, Any]) -> str:
    return " ".join(str(it.get(k) or "") for k in ("title", "description", "doneMeans"))


def _ms_iso(ms: Any) -> str | None:
    if not isinstance(ms, (int, float)):
        return None
    return datetime.fromtimestamp(ms / 1000, JST).isoformat(timespec="seconds")


def owner_wait(items: list[dict[str, Any]], now: datetime) -> dict[str, Any]:
    """松野さんの判断待ち＝Orca アイテムの Needs you。待っている日数（最後に動いた日から）の一覧。
    タイトル・本文は持たない（日数だけ）。デスクの確認待ちは画面側が Supabase から数える（アイテム457）。"""
    days = []
    for it in items:
        if it.get("status") != "needs_you":
            continue
        ms = it.get("lastActivityAt") or it.get("updatedAt") or it.get("createdAt")
        if isinstance(ms, (int, float)) and ms > 0:
            days.append(round(max(0.0, (now.timestamp() * 1000 - ms) / 86_400_000), 1))
    days.sort()
    return {"orca_days": days, "orca_n": len(days)}


# apps/jarvis-dashboard/lib/deskWorthy.ts の deskWorthy と同じ判定（直すときは両方直す）
PAY_FAIL_RE = re.compile(
    r"(未済|ご利用いただけませんでした|決済(が)?(失敗|エラー|できませんでした)|お支払い(のご確認|エラー|が確認できません)|"
    r"引き?落とし(が)?(でき|され)ませんでした|振替不能|残高不足)"
)
FWD_SUBJECT_RE = re.compile(r"^\s*(fwd?|転送)\s*[:：]", re.I)


def desk_worthy(r: dict[str, Any]) -> bool:
    """人が判断するカードにするか（画面の判断待ちの日数・デスクの確認待ちと同じ数え方）。"""
    from jarvis_mail_human import FREE_MAIL_RE, _addr, looks_human_mail

    pl = r.get("payload") if isinstance(r.get("payload"), dict) else {}
    if str(r.get("lane") or "") == "partner":
        return True
    if pl.get("slack_ma_posted_at") or pl.get("loopware_hesitated_at") or pl.get("loopware_miss"):
        return True
    subject = str(r.get("subject") or "")
    if PAY_FAIL_RE.search(subject):
        return True
    if str(r.get("kind") or "mail") == "skim":
        return False
    if FWD_SUBJECT_RE.search(subject) and FREE_MAIL_RE.search(_addr(str(r.get("from_email") or ""))):
        return True
    return looks_human_mail(str(r.get("from_email") or ""), subject, str(r.get("original_body") or ""))


def parse_ts(v: Any) -> datetime | None:
    """Supabase の日時を読む。Python 3.9 の fromisoformat は小数秒が6桁でないと失敗する
    （例 .68633・末尾0が省かれた行）。黙って落とすと合算の件数が画面より少なくなるので6桁にそろえる。"""
    s = str(v or "").strip().replace("Z", "+00:00")
    s = re.sub(r"\.(\d+)", lambda g: "." + g.group(1)[:6].ljust(6, "0"), s, count=1)
    try:
        return datetime.fromisoformat(s)
    except ValueError:
        return None


def desk_wait_days(rows: list[dict[str, Any]], now: datetime) -> list[float]:
    """デスクの確認待ち（triage_items status=pending・lane partner/general）の待ち日数。業者返信の行は除く（画面と同じ）。
    取込の経路が違う同じメール（双子）は1件に数え、先に届いた方の日数を使う（lib/kpiExtra.ts deskWaitRows と同じ）。"""
    from jarvis_mail_twin import same_mail_twin

    days = []
    kept: list[dict[str, Any]] = []
    rows = sorted(rows, key=lambda r: str(r.get("created_at") or ""))
    for r in rows:
        pl = r.get("payload") if isinstance(r.get("payload"), dict) else {}
        if str(r.get("id") or "").startswith("re-vendor-") or pl.get("re_vendor_reply") or not desk_worthy(r):
            continue
        if any(same_mail_twin(k, r) for k in kept):
            continue
        kept.append(r)
        t = parse_ts(r.get("created_at"))
        if t is None:
            continue
        days.append(round(max(0.0, (now - t).total_seconds() / 86_400), 1))
    return sorted(days)


def median(xs: list[float]) -> float | None:
    """画面（lib/kpiExtra.ts median）と同じ。偶数個は真ん中2つの平均を小数1桁に丸める。"""
    if not xs:
        return None
    s = sorted(xs)
    m = len(s) // 2
    return s[m] if len(s) % 2 else round((s[m - 1] + s[m]) / 2, 1)


def combined_wait(orca_days: list[float], desk_days: list[float]) -> dict[str, Any]:
    all_ = list(orca_days) + list(desk_days)
    mid = median(all_)
    return {"value": round(mid, 1) if mid is not None else 0, "n": len(all_), "over3": sum(1 for d in all_ if d > 3),
            "orca_n": len(orca_days), "desk_n": len(desk_days)}


def read_desk_pending(sb: Any) -> list[dict[str, Any]]:
    """1回の上限（1000行）で切れないようページ送りで全部読む。"""
    rows: list[dict[str, Any]] = []
    for page in range(20):
        res = (
            sb.table("triage_items")
            .select("id,lane,kind,subject,from_email,original_body,payload,created_at,received_at,gmail_message_id")
            .eq("status", "pending")
            .in_("lane", ["partner", "general"])
            .order("id")
            .range(page * 1000, page * 1000 + 999)
            .execute()
        )
        data = res.data or []
        rows.extend(data)
        if len(data) < 1000:
            break
    return rows


def project_progress(p: dict[str, Any], items: list[dict[str, Any]], now: datetime) -> dict[str, Any]:
    anchor_no = p.get("anchor_item")
    words = [w for w in (p.get("match") or []) if w]
    anchor = next((it for it in items if it.get("number") == anchor_no), None)
    related = [
        it for it in items
        if it is not anchor and it.get("status") != "canceled" and any(w in _text(it) for w in words)
    ]
    members = ([anchor] if anchor else []) + related
    done = [it for it in related if it.get("status") in DONE]
    open_ = [it for it in related if it.get("status") in OPEN]
    cut = (now - timedelta(days=14)).timestamp() * 1000
    done14 = [it for it in done if isinstance(it.get("closedAt"), (int, float)) and it["closedAt"] >= cut]
    last = max((it.get("lastActivityAt") or 0 for it in members), default=0)
    return {
        "id": p.get("id"),
        "name": p.get("name"),
        "anchor_item": anchor_no,
        "anchor_found": anchor is not None,
        "anchor_status": anchor.get("status") if anchor else None,
        "anchor_title": anchor.get("title") if anchor else None,
        "remaining": len(open_),
        "done": len(done),
        "done_14d": len(done14),
        "last_moved_at": _ms_iso(last) if last else None,
        "item_numbers": sorted({it.get("number") for it in members if isinstance(it.get("number"), int)}),
        "open_titles": [f"{it.get('number')} {str(it.get('title') or '')[:60]}" for it in open_[:10]],
    }


def collect(now: datetime) -> dict[str, Any]:
    rep: dict[str, Any] = {"generated_at": now.isoformat(timespec="seconds"), "line": line_health(),
                           "speaker": speaker_unsure(), "projects": []}
    try:
        cfg = json.loads(PROJECTS_PATH.read_text(encoding="utf-8"))
        items = all_items()
        rep["projects"] = [project_progress(p, items, now) for p in cfg.get("projects") or []]
        rep["orca_items_seen"] = len(items)
        rep["wait"] = owner_wait(items, now)
    except Exception as e:  # Orca が動いていない等
        rep["projects_error"] = f"{type(e).__name__}: {e}"[:200]
    return rep


def push(rep: dict[str, Any]) -> bool:
    url = (os.environ.get("JARVIS_SUPABASE_URL") or "").strip()
    key = (os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not url or not key:
        print("# supabase skip: JARVIS_SUPABASE_* 未設定", file=sys.stderr)
        return False
    try:
        from supabase import create_client

        sb = create_client(url, key)
        sb.table("sync_meta").upsert(
            {"key": SYNC_KEY, "value": json.dumps(rep, ensure_ascii=False), "updated_at": rep["generated_at"]},
            on_conflict="key",
        ).execute()
        line = rep.get("line") or {}
        if isinstance(line.get("textual_rate_pct"), float):
            sb.table("metrics").upsert(
                {"metric": "kpi_line_textual_rate", "entity": "chrline", "value": line["textual_rate_pct"],
                 "unit": "pct", "recorded_at": rep["generated_at"][:10],
                 "payload": {"observed_at": line.get("generated_at"), "seen": line.get("decode_seen"),
                             "textual": line.get("decode_textual"), "missing": line.get("missing_blocks")}},
                on_conflict="metric,entity,recorded_at",
            ).execute()
        wait = rep.get("wait")
        if isinstance(wait, dict):
            ds = wait.get("orca_days") or []
            mid = (sorted(ds)[len(ds) // 2] if len(ds) % 2 else (sorted(ds)[len(ds) // 2 - 1] + sorted(ds)[len(ds) // 2]) / 2) if ds else 0
            sb.table("metrics").upsert(
                {"metric": "kpi_wait_median_days", "entity": "owner_orca", "value": round(mid, 1), "unit": "日",
                 "recorded_at": rep["generated_at"][:10],
                 "payload": {"n": len(ds), "over3": sum(1 for d in ds if d > 3), "observed_at": rep["generated_at"]}},
                on_conflict="metric,entity,recorded_at",
            ).execute()
            # 合算（Orca＋デスク）の中央値。デスクが読めない日は書かない（物差しが違う値を残さない）
            try:
                desk = desk_wait_days(read_desk_pending(sb), datetime.fromisoformat(rep["generated_at"]))
            except Exception as e:
                print(f"# 合算の判断待ち skip: {type(e).__name__}: {e}"[:200], file=sys.stderr)
            else:
                cw = combined_wait(ds, desk)
                sb.table("metrics").upsert(
                    {"metric": WAIT_ALL_METRIC, "entity": "owner_all", "value": cw["value"], "unit": "日",
                     "recorded_at": rep["generated_at"][:10],
                     "payload": {**{k: v for k, v in cw.items() if k != "value"}, "observed_at": rep["generated_at"]}},
                    on_conflict="metric,entity,recorded_at",
                ).execute()
        return True
    except Exception as e:
        print(f"# supabase skip: {type(e).__name__}: {e}"[:200], file=sys.stderr)
        return False


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--push", action="store_true")
    args = ap.parse_args(argv)
    rep = collect(datetime.now(JST))
    print(json.dumps(rep, ensure_ascii=False, indent=1))
    if args.push:
        print(f"# push: {'ok' if push(rep) else '失敗'}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
