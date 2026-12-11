#!/usr/bin/env python3
"""111 パートナー連絡整理・夜：LINE 本文の欠けを #ops に1行で知らせる。

夜枠（scripts/jarvis_partner_night_pipeline.py）の CHRLINE 取込の後に呼ばれる。LLM 不使用。

数えるもの（どちらも CHRLINE 側がすでに記録している）:
  1. 今夜の「本文が読めなかった」件数 … .chrline_sync_decode_stats.jsonl の最新行（placeholder / seen）
  2. 「打ち切り」件数 … .chrline_sync_retry_queue.json の status=exhausted
     （公式エクスポート取込〔トーク履歴を送信〕がその発言より後にあったフォルダの分は補完済みとして数えない）

出す・出さない:
  - 欠けが0件の晩は出さない（ログに「出さなかった（欠け0件）」）
  - 前回通知より件数が増えた時だけ出す。同じ欠けが続く時は remind_after_days ごとに1回
  - 通知後にそのフォルダへ公式エクスポートを取り込んだら、同じ欠けは再通知しない
  - 記録が読めない・今夜の行が無い時は「判定できない」として出さず、ログに残す（0件と扱わない）

通知には相手名・トーク名・本文を出さない（種類と件数だけ）。
設定は config/line_body_gap_notice.yaml の1か所。

例:
  python scripts/jarvis_line_body_gap_notice.py --dry-run
  python scripts/jarvis_line_body_gap_notice.py --push
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

REPO = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = REPO / "config" / "line_body_gap_notice.yaml"
JST = ZoneInfo("Asia/Tokyo")
HEAD = "【111 パートナー連絡整理・夜：LINE本文の欠け】"
KIND_ORDER = ("1対1", "グループ", "複数人", "その他")


def _now() -> datetime:
    return datetime.now(JST)


def load_config(path: Path = DEFAULT_CONFIG) -> dict:
    cfg = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    auth_env = (os.environ.get("LINE_UNOFFICIAL_AUTH_DIR") or "").strip()
    auth = Path(auth_env or str(cfg.get("line_auth_dir") or "")).expanduser()
    cfg["_decode_stats_path"] = auth / str(cfg.get("decode_stats_file") or ".chrline_sync_decode_stats.jsonl")
    cfg["_retry_queue_path"] = auth / str(cfg.get("retry_queue_file") or ".chrline_sync_retry_queue.json")
    cfg["_export_reminder_path"] = Path(str(cfg.get("export_reminder_file") or "")).expanduser()
    cfg["_export_routes_path"] = Path(str(cfg.get("export_routes_file") or "")).expanduser()
    cfg["_state_path"] = Path(str(cfg.get("state_file") or "")).expanduser()
    return cfg


def kind_of(mid: str) -> str:
    """LINE の mid の先頭1字でトーク種別を返す（u=1対1・c=グループ・r=複数人トーク）。"""
    head = (mid or "")[:1].lower()
    return {"u": "1対1", "c": "グループ", "r": "複数人"}.get(head, "その他")


def folder_key(name: str) -> str:
    """フォルダ名の揺れ（P900_架空 と 900_架空）をそろえる。"""
    return re.sub(r"^P(?=\d)", "", (name or "").strip())


def _parse_dt(raw) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=JST)
    return dt.astimezone(JST)


def latest_decode_entry(path: Path, *, now: datetime, max_age_hours: float) -> dict | None:
    """最新の1行を返す。古すぎる・読めない時は None。"""
    last = None
    with path.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                last = line
    if not last:
        return None
    entry = json.loads(last)
    ts = _parse_dt(entry.get("ts"))
    if ts is None or (now - ts) > timedelta(hours=max_age_hours):
        return None
    return entry


def tonight_unreadable(entry: dict) -> tuple[dict[str, dict[str, int]], set[tuple[str, bool]]]:
    """種別ごとの {seen, placeholder} と、欠けがあった (フォルダ, グループか)。"""
    out: dict[str, dict[str, int]] = {}
    folders: set[tuple[str, bool]] = set()
    for s in entry.get("stats") or []:
        ph = int(s.get("placeholder") or 0)
        seen = int(s.get("seen") or 0)
        k = kind_of(str(s.get("target_mid") or ""))
        b = out.setdefault(k, {"seen": 0, "placeholder": 0})
        b["seen"] += seen
        b["placeholder"] += ph
        if ph > 0:
            folders.add((folder_key(Path(str(s.get("yoritoori_md") or "")).parent.name), k != "1対1"))
    return {k: v for k, v in out.items() if v["placeholder"] > 0}, folders


def export_import_times(path: Path, routes_path: Path | None = None) -> dict[tuple[str, bool], datetime]:
    """(フォルダ正規化名, グループか) ごとの公式エクスポート最終取込時刻。

    同じフォルダにグループと1対1が同居するので、種別まで分ける（グループの取込で1対1を補完済みにしない）。
    routes（line_export_routes.yaml）に無い経路は種別が分からないので数えない。
    """
    if not path.is_file():
        return {}
    group_by_id: dict[str, bool] = {}
    if routes_path is not None and routes_path.is_file():
        rd = yaml.safe_load(routes_path.read_text(encoding="utf-8")) or {}
        for r in rd.get("routes") or []:
            if isinstance(r, dict) and r.get("id"):
                group_by_id[str(r["id"])] = bool(r.get("group")) or bool(str(r.get("group_label") or "").strip())
    data = json.loads(path.read_text(encoding="utf-8"))
    out: dict[tuple[str, bool], datetime] = {}
    for rid, route in (data.get("routes") or {}).items():
        if not isinstance(route, dict) or rid not in group_by_id:
            continue
        dt = _parse_dt(route.get("last_import_at"))
        key = (folder_key(str(route.get("folder") or "")), group_by_id[rid])
        if dt and key[0] and (key not in out or dt > out[key]):
            out[key] = dt
    return out


def exhausted_unresolved(
    items: dict[str, dict], imports: dict[tuple[str, bool], datetime]
) -> tuple[dict[str, int], set[tuple[str, bool]], int]:
    """打ち切りのうち、まだ公式エクスポートで補われていない分を種別ごとに数える。"""
    counts: dict[str, int] = {}
    folders: set[str] = set()
    resolved = 0
    for it in items.values():
        if it.get("status") != "exhausted":
            continue
        folder = folder_key(Path(str(it.get("route_path") or "")).parent.name)
        try:
            msg_at = datetime.fromtimestamp(int(it.get("ts")) / 1000, JST)
        except (TypeError, ValueError):
            msg_at = None
        k = kind_of(str(it.get("target_mid") or ""))
        key = (folder, k != "1対1")
        imp = imports.get(key)
        if imp is not None and msg_at is not None and imp > msg_at:
            resolved += 1
            continue
        counts[k] = counts.get(k, 0) + 1
        folders.add(key)
    return counts, folders, resolved


def _kinds_sorted(d: dict) -> list[str]:
    return sorted(d, key=lambda k: KIND_ORDER.index(k) if k in KIND_ORDER else 99)


def build_line(
    unreadable: dict[str, dict[str, int]], exhausted: dict[str, int], next_action: str
) -> str | None:
    """欠けがあれば #ops 用の1行（62_ の報告の型）。0件なら None。"""
    parts: list[str] = []
    if unreadable:
        parts.append(
            "本文読めず "
            + "・".join(
                f"{k} {unreadable[k]['placeholder']}/{unreadable[k]['seen']}件"
                for k in _kinds_sorted(unreadable)
            )
        )
    if exhausted:
        parts.append(
            "打ち切り " + "・".join(f"{k} {exhausted[k]}件" for k in _kinds_sorted(exhausted))
        )
    if not parts:
        return None
    return f"{HEAD}🟡途中（{'／'.join(parts)}）｜件:—｜次:{next_action}"


def signature(unreadable: dict[str, dict[str, int]], exhausted: dict[str, int]) -> dict[str, int]:
    sig = {f"unreadable:{k}": v["placeholder"] for k, v in unreadable.items()}
    sig.update({f"exhausted:{k}": n for k, n in exhausted.items()})
    return sig


def decide(
    sig: dict[str, int],
    folders: set[tuple[str, bool]],
    state: dict,
    imports: dict[tuple[str, bool], datetime],
    *,
    now: datetime,
    remind_after_days: int,
) -> tuple[bool, str]:
    """(出すか, 理由)。"""
    if not sig:
        return False, "欠け0件"
    last = state.get("last_posted") or {}
    last_sig = last.get("signature") or {}
    grew = [k for k, n in sig.items() if n > int(last_sig.get(k, 0))]
    if grew:
        return True, "前回通知より増えた: " + ",".join(sorted(grew))
    posted_at = _parse_dt(last.get("at"))
    if posted_at is None:
        return True, "通知記録なし"
    if folders and all(
        imports.get(f) is not None and imports[f] > posted_at for f in folders
    ):
        return False, "通知後にトーク履歴の取込あり（補完済みとして扱う）"
    if now - posted_at >= timedelta(days=remind_after_days):
        return True, f"同じ欠けが{remind_after_days}日以上続いている（再通知）"
    return False, f"同じ欠けを {posted_at.strftime('%m/%d')} に通知済み"


def _load_state(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _save_state(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _post_ops(text: str) -> int:
    script = REPO / "scripts" / "jarvis_slack_webhook_post.py"
    proc = subprocess.run(
        [sys.executable, str(script), "--channel", "ops", "--agent", "111", "--text", text,
         "--signal", "off", "--no-fb-footer"],
        cwd=str(REPO), text=True, capture_output=True, check=False,
    )
    sys.stdout.write(proc.stdout or "")
    sys.stderr.write(proc.stderr or "")
    return int(proc.returncode)


def run(cfg: dict, *, push: bool, now: datetime | None = None, post=_post_ops) -> dict:
    """判定して必要なら投稿。結果（ログ用・件数と理由だけ）を返す。"""
    now = now or _now()
    result: dict = {"at": now.isoformat(timespec="seconds"), "posted": False}
    try:
        entry = latest_decode_entry(
            cfg["_decode_stats_path"], now=now, max_age_hours=float(cfg.get("max_stats_age_hours") or 6)
        )
        queue = json.loads(cfg["_retry_queue_path"].read_text(encoding="utf-8")).get("items") or {}
        imports = export_import_times(cfg["_export_reminder_path"], cfg["_export_routes_path"])
    except (OSError, ValueError, json.JSONDecodeError, KeyError) as e:
        result.update(decision="判定できない", reason=f"記録を読めない（{type(e).__name__}）")
        return result
    if entry is None:
        result.update(decision="判定できない", reason="今夜の本文取得率の記録が無い")
        return result

    unreadable, f1 = tonight_unreadable(entry)
    exhausted, f2, resolved = exhausted_unresolved(queue, imports)
    sig = signature(unreadable, exhausted)
    state_path: Path = cfg["_state_path"]
    state = _load_state(state_path)
    ok, reason = decide(
        sig, f1 | f2, state, imports, now=now,
        remind_after_days=int(cfg.get("remind_after_days") or 7),
    )
    text = build_line(unreadable, exhausted, str(cfg.get("next_action") or "").strip() or "トーク履歴を送信")
    result.update(signature=sig, exhausted_resolved_by_export=resolved, reason=reason, text=text)

    if not ok:
        result["decision"] = "出さなかった"
        if not sig and state.get("last_posted"):
            # 欠けが消えたら次に出た時に必ず知らせる
            state["last_posted"] = None
            _save_state(state_path, state)
        return result
    if not push:
        result["decision"] = "出す（dry・投稿しない）"
        return result
    code = post(text)
    if code != 0:
        result.update(decision="投稿失敗", post_exit=code)
        return result
    # 件数は過去最大を覚える（窓のずれで 3→2→3 と揺れても再通知しない）
    prev = (state.get("last_posted") or {}).get("signature") or {}
    merged = {k: max(int(v), int(prev.get(k, 0))) for k, v in sig.items()}
    state["last_posted"] = {"at": now.isoformat(timespec="seconds"), "signature": merged}
    _save_state(state_path, state)
    result.update(decision="出した", posted=True)
    return result


def format_log(result: dict) -> str:
    sig = result.get("signature")
    detail = f" signature={json.dumps(sig, ensure_ascii=False)}" if sig else ""
    res = result.get("exhausted_resolved_by_export")
    if res:
        detail += f" 補完済み打ち切り={res}"
    return f"📎 LINE本文の欠け通知: {result.get('decision')}（{result.get('reason')}）{detail}"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    ap.add_argument("--push", action="store_true", help="#ops へ投稿する（無いと判定だけ）")
    ap.add_argument("--dry-run", action="store_true", help="投稿しない（--push より優先）")
    args = ap.parse_args()
    result = run(load_config(args.config), push=args.push and not args.dry_run)
    print(format_log(result))
    if result.get("text") and result.get("decision") != "出した":
        print(f"# 文面（参考）: {result['text']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
