#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""515 購入後クリエイティブ係 — 募集素材の点検（既定は dry-run＝読むだけ）。

  python3 scripts/jarvis_post_purchase_creative_trial_515.py run              # 募集の facts を読んで点検（書かない・送らない）
  python3 scripts/jarvis_post_purchase_creative_trial_515.py run --apply --post   # 点検結果を facts の新しい版に書き、知らせる
  python3 scripts/jarvis_post_purchase_creative_trial_515.py run --apply --adopt <採った案.json>   # 採った紹介文も書く
  python3 scripts/jarvis_post_purchase_creative_trial_515.py run --sample     # 架空の値で動かす（書かない・送らない）
  python3 scripts/jarvis_post_purchase_creative_trial_515.py status           # 直近の実行の要約
  （`trial` は `run` の別名。--facts-dir で facts のフォルダを直接指定できる）

起動: 空室の下書きができた後に手で呼ぶ。定時は作らない（Q2）。
守ること:
  削除しない・お金に触れない・ログインしない・図面と台帳を書き換えない・AI は呼ばない。
  書くのは --apply の時だけ。facts の新しい日付の版（同じ日は -2, -3…）を足し、元の版は残す（Q6）。
  送るのは --post の時だけ。直しがある時 #report、読めない・書けない時 #ops（Q7）。
  読む物: 空室→募集図面の道具（vacancy_flyer.py）の設定 notice_config.json の properties[].flyer_dir にある
  facts/facts_<号室>_<日付>.json（部屋ごとに一番新しい物。正本はこれだけ・Q1）。
  「要確認」の洗い出しと飾りの注意は vacancy_flyer の関数を再利用する（作り直さない）。
  設定が読めない・点検できる facts が0件は「問題なし」にせず failed（終了コード 1）。
採った案の json: {"room": "101", "property": "物件名（同じ号室が複数ある時）", "text": {"catch": "…", "bubble": ["…"]}}
記録: ~/.jarvis_state/515/（runs/・daily_log.jsonl・latest.json・outputs/<run_id>/撮影の指示）。リポの外。
  物件名・号室は記録の中だけに置き、画面の要約と Slack には件数だけ出す。
停止: JARVIS_CREATIVE_515_DISABLE=1
正本: docs/AIエージェントチーム/500_不動産パイプライン実行室/515_購入後クリエイティブ係/CLAUDE.md
工程番号は同フォルダ flow.json の n01〜n09 に合わせる。
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))

import vacancy_flyer as vf  # noqa: E402

JST = timezone(timedelta(hours=9))
DEFAULT_STATE = Path.home() / ".jarvis_state" / "515"
CONFIG_GLOB = "Library/CloudStorage/OneDrive-*/*/*/*/_道具_空室から募集図面_*/notice_config.json"

# 以下の2つは松野さんの決定（2026-12-26・Q3＝この7か所／Q4＝語の一覧だけで、最後は人が見る）
# 要る写真の場所: 名前 → 写真の説明文（caption・label）にあれば「撮れている」とみなす語
REQUIRED_CUTS = {
    "居室": ("居室", "洋室", "リビング", "LDK", "寝室", "部屋"),
    "キッチン": ("キッチン", "コンロ", "台所", "自炊"),
    "浴室": ("浴室", "風呂", "バス", "シャワー"),
    "トイレ": ("トイレ",),
    "洗面": ("洗面", "独立洗面"),
    "収納": ("収納", "クローゼット", "押入"),
    "玄関": ("玄関", "シューズ"),
}
# 不動産の表示に関する公正競争規約で、根拠なしに使えない語の代表（全部ではない。最終判断は人）
NG_WORDS = ("完全", "完璧", "絶対", "万全", "日本一", "業界一", "当社だけ", "抜群", "最高", "最高級",
            "極上", "特級", "特選", "厳選", "最安", "格安", "激安", "破格", "掘り出し", "完売", "新築同様")
RECORD_KEY = "_check_515"  # facts に足す点検の記録。「_」始まりは vacancy_flyer の「要確認」洗い出しの対象外
TEXT_KEYS = ("catch", "headline", "subcatch", "campaign", "discount", "bubble")
CAPTURE_TIPS = {
    "居室": "部屋の角から対角に、明るい時間帯。照明は全部つける",
    "キッチン": "コンロと流しが両方入る正面寄り。物を置かない",
    "浴室": "扉の外から浴槽と水栓が入る角度。水滴を拭く",
    "トイレ": "ふたを閉めて、扉の外から縦で",
    "洗面": "鏡に撮る人が映らない斜めから",
    "収納": "扉を開けて奥行きが分かるように",
    "玄関": "室内側から靴箱まで入れて、たたきを掃いてから",
}


def now_jst(override: str | None = None) -> datetime:
    return datetime.fromisoformat(override) if override else datetime.now(JST)


def load_json(path: Path) -> tuple[Any, str | None]:
    if not path.is_file():
        return None, "missing"
    try:
        return json.loads(path.read_text(encoding="utf-8")), None
    except (OSError, ValueError) as e:
        return None, f"unreadable:{type(e).__name__}"


def find_config(env: dict[str, str]) -> Path | None:
    if env.get("VACANCY_NOTICE_CONFIG"):
        return Path(os.path.expanduser(env["VACANCY_NOTICE_CONFIG"]))
    found = sorted(Path.home().glob(CONFIG_GLOB))
    return found[-1] if found else None


# ---------- n02 募集の事実と素材を読む ----------
def facts_dirs(config: Path) -> tuple[list[Path], int, int]:
    """(facts のフォルダ, まだ素材が無い物件数, フォルダが読めない物件数)。"""
    cfg, err = load_json(config)
    if err or not isinstance(cfg, dict):
        raise ValueError(f"設定が読めない:{err}")
    dirs: list[Path] = []
    none_yet = broken = 0
    for prop in cfg.get("properties") or []:
        fdir = vf.resolve_path(config.parent, prop.get("flyer_dir"))
        if fdir is None:
            none_yet += 1
        elif (fdir / "facts").is_dir():
            dirs.append(fdir / "facts")
        elif fdir.is_dir() or fdir.parent.is_dir():
            none_yet += 1  # 物件のフォルダはあるが、募集の下書きをまだ作っていない
        else:
            broken += 1
    return dirs, none_yet, broken


def latest_per_room(facts_dir: Path) -> list[Path]:
    best: dict[str, tuple[str, Path]] = {}
    for f in facts_dir.glob("facts_*_*.json"):
        v = vf.facts_version(f)
        if v and (v[0] not in best or v[1:] > best[v[0]][0]):
            best[v[0]] = (v[1:], f)
    return [p for _v, p in sorted(best.values(), key=lambda x: x[1].name)]


# ---------- n03 素材と表現の過不足 ----------
def photo_entries(facts: dict[str, Any]) -> list[dict[str, Any]]:
    fl = facts.get("flyer") or {}
    out = [{"slot": k, "label": v.get("caption"), "path": v.get("path")}
           for k, v in sorted((fl.get("photos") or {}).items()) if isinstance(v, dict)]
    out += [{"slot": f"札{i + 1}", "label": c.get("label"), "path": c.get("path")}
            for i, c in enumerate(fl.get("cards") or []) if isinstance(c, dict)]
    return out


def has_file(base: Path, path: str | None) -> bool:
    if path == vf.KEEP:
        return True
    p = vf.resolve_path(base, path)
    return bool(p and p.is_file())


def texts(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        value = list(value.values())
    return [t for v in value for t in texts(v)] if isinstance(value, list) else []


def check_material(facts: dict[str, Any], base: Path) -> dict[str, Any]:
    fl = facts.get("flyer") or {}
    photos = photo_entries(facts)
    ready = [p for p in photos if has_file(base, p["path"])]
    covered = " ".join(str(p["label"] or "") for p in ready)
    joined = "\n".join(t for k in TEXT_KEYS for t in texts(fl.get(k))).replace("\u000b", "")
    return {
        "unknown": vf.unknown_fields(facts),
        "missing_text": [k for k in ("catch", "headline", "subcatch") if vf.is_unknown(fl.get(k))],
        "empty_slots": [{"slot": p["slot"], "label": p["label"]} for p in photos if p not in ready],
        "missing_cuts": [name for name, words in REQUIRED_CUTS.items() if not any(w in covered for w in words)],
        "ng_words": [w for w in NG_WORDS if w in joined],
        "decor_warnings": vf.decor_warnings(facts),
    }


def has_issue(check: dict[str, Any]) -> bool:
    return any(check.values())


# ---------- n07 撮影の指示（型どおり・AI なし） ----------
def shooting_note(label: str, check: dict[str, Any]) -> str:
    lines = [f"# 撮影の指示（下書き・試運転） {label}", ""]
    lines += [f"- [ ] 図面の写真の枠 {s['slot']}: {s['label'] or '（説明なし）'}" for s in check["empty_slots"]]
    lines += [f"- [ ] {name}: {CAPTURE_TIPS[name]}" for name in check["missing_cuts"]]
    lines += ["", "共通: 横向き・水平を合わせる・人や表札や車のナンバーを写さない。"]
    return "\n".join(lines) + "\n"


def build_report(s: dict[str, Any]) -> str:
    """n09: 出すはずの文面（送らない）。物件名・号室・金額は入れない。"""
    return "\n".join([
        f"【515 募集素材の点検】{s['status']}",
        f"・点検した部屋 {s['rooms']}件｜直しあり {s['rooms_with_issues']}件｜素材がまだ無い物件 {s['no_material']}件",
        f"・写真の空き枠 {s['empty_slots']}｜撮れていない場所 {s['missing_cuts']}｜要確認の欄 {s['unknown']}",
        f"・文の欠け {s['missing_text']}｜気をつける語 {s['ng_words']}｜飾りの注意 {s['decor_warnings']}",
    ])


# ---------- n06 で採った案・n08 facts の新しい版 ----------
def load_adopted(path: Path, inputs: list[tuple[dict[str, Any], Path]]) -> tuple[int, dict[str, Any]]:
    """採った案の json を読み、(点検した部屋の何番目か, 差し替える文) を返す。1部屋に決まらなければ書かない。"""
    data, err = load_json(path)
    if err or not isinstance(data, dict):
        raise ValueError(f"採った案が読めない:{err or '形が違う'}")
    text = data.get("text")
    if not isinstance(text, dict) or not text:
        raise ValueError("採った案に text が無い")
    bad = [k for k, v in text.items() if k not in vf.CARRIED_TEXTS or not (
        (isinstance(v, str) and v.strip()) or (isinstance(v, list) and v and all(isinstance(x, str) for x in v)))]
    if bad:
        raise ValueError(f"採った案で差し替えられるのは {'・'.join(vf.CARRIED_TEXTS)} の文だけ")
    hits = []
    for i, (facts, _p) in enumerate(inputs):
        prop = facts.get("property") or {}
        if str(prop.get("room")) == str(data.get("room")) and data.get("property") in (None, prop.get("name")):
            hits.append(i)
    if len(hits) != 1:
        raise ValueError(f"採った案の部屋が1つに決まらない（当たり {len(hits)}件）")
    return hits[0], text


def next_version(path: Path, today: str) -> Path:
    room, date, rev = vf.facts_version(path)
    if today > date:
        return path.with_name(f"facts_{room}_{today}.json")
    return path.with_name(f"facts_{room}_{date}-{rev + 1}.json")


def plan_versions(inputs: list[tuple[dict[str, Any], Path]], adopted: tuple[int, dict[str, Any]] | None,
                  run_id: str, now: datetime) -> list[tuple[Path, dict[str, Any]]]:
    """書き足す版の一覧。採った案がある部屋と、点検結果が前の記録から変わった部屋だけ。"""
    out = []
    for i, (facts, path) in enumerate(inputs):
        if not vf.facts_version(path):
            continue
        new = copy.deepcopy(facts)
        text = adopted[1] if adopted and adopted[0] == i else {}
        if text:
            new.setdefault("flyer", {}).update(text)
        check = check_material(new, path.parent)
        old = facts.get(RECORD_KEY)
        if not text and ((old or {}).get("check") == check or (old is None and not has_issue(check))):
            continue
        new[RECORD_KEY] = {"run_id": run_id, "checked_at": now.isoformat(), "from": path.name,
                           "adopted": sorted(text), "check": check}
        out.append((next_version(path, now.strftime("%Y%m%d")), new))
    return out


def write_version(path: Path, data: dict[str, Any]) -> None:
    """新しいファイルだけを作る（既にあれば失敗）。書いた後に読み直して一致を確かめる。"""
    with path.open("x", encoding="utf-8") as f:
        f.write(json.dumps(data, ensure_ascii=False, indent=1) + "\n")
    if load_json(path)[0] != data:
        raise OSError("読み直しが一致しない")


# ---------- n09 知らせる ----------
def planned_posts(s: dict[str, Any]) -> list[tuple[str, str]]:
    posts = []
    problems = s["failures"] + s["degraded"]
    if problems:
        posts.append(("ops", "\n".join([f"【515 募集素材の点検】読めない・書けない所あり（{s['status']}）",
                                        *[f"・{x}" for x in problems]])))
    if s["rooms_with_issues"]:
        posts.append(("report", build_report(s)))
    return posts


def post_slack(channel: str, text: str) -> bool:
    """jarvis_slack_webhook_post.py で出す（Webhook の値はここで読まない・出さない）。"""
    cmd = [sys.executable, str(REPO / "scripts" / "jarvis_slack_webhook_post.py"),
           "--channel", channel, "--agent", "515", "--signal", "off", "--no-fb-footer", "--text", text]
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=90).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def sample_inputs() -> list[tuple[dict[str, Any], Path]]:
    """試験用のダミー物件（実在しない）。"""
    fixture = REPO / "scripts" / "tests" / "fixtures" / "vacancy_dummy_facts.json"
    return [(json.loads(fixture.read_text(encoding="utf-8")), fixture)]


def run_trial(now: datetime, env: dict[str, str], *, sample: bool = False, facts_dir: Path | None = None,
              config: Path | None = None, apply: bool = False, post: bool = False,
              adopt: Path | None = None, poster: Callable[[str, str], bool] = post_slack) -> dict[str, Any]:
    run_id = now.strftime("%Y%m%dT%H%M%S") + ("-sample" if sample else "")
    apply, post = apply and not sample, post and not sample  # 架空の値では書かない・送らない
    base = {"run_id": run_id, "mode": "apply" if apply else "dry-run", "post": post, "sample": sample,
            "started_at": now.isoformat(),
            "writes": ("facts の新しい版を足す（元の版は残す）" if apply else "facts は書かない")
                      + "／図面・台帳は書き換えない／" + ("Slack に知らせる" if post else "Slack に送らない")}
    steps: list[dict[str, Any]] = [{"step": "n01", "state": "executed", "trigger": "手動"}]
    if env.get("JARVIS_CREATIVE_515_DISABLE", "").strip() in ("1", "true", "yes"):
        return {**base, "status": "skipped_disabled", "summary": {"failures": []}, "steps": steps}

    failures: list[str] = []
    degraded: list[str] = []
    inputs: list[tuple[dict[str, Any], Path]] = []
    no_material = 0
    if sample:
        inputs = sample_inputs()
    else:
        dirs: list[Path] = []
        if facts_dir:
            dirs = [facts_dir]
        else:
            cfg = config or find_config(env)
            if not cfg or not cfg.is_file():
                failures.append("募集の設定 notice_config.json が無い")
            else:
                try:
                    dirs, no_material, broken = facts_dirs(cfg)
                    if broken:
                        degraded.append(f"フォルダが読めない物件 {broken}件")
                except ValueError as e:
                    failures.append(str(e))
        unreadable = 0
        for d in dirs:
            for f in latest_per_room(d):
                facts, err = load_json(f)
                if err or not isinstance(facts, dict):
                    unreadable += 1
                else:
                    inputs.append((facts, f))
        if unreadable:
            degraded.append(f"読めない facts {unreadable}件")
        if not inputs and not failures:
            failures.append("点検できる facts が0件")
    steps.append({"step": "n02", "state": "executed", "rooms": len(inputs), "no_material": no_material})

    items = []
    for facts, path in inputs:
        prop = facts.get("property") or {}
        items.append({"name": prop.get("name"), "room": prop.get("room"), "facts": path.name,
                      "check": check_material(facts, path.parent)})
    issues = [it for it in items if has_issue(it["check"])]
    total = {k: sum(len(it["check"][k]) for it in items)
             for k in ("unknown", "missing_text", "empty_slots", "missing_cuts", "ng_words", "decor_warnings")}
    shoot = [it for it in issues if it["check"]["empty_slots"] or it["check"]["missing_cuts"]]
    adopted = None
    if adopt:
        try:
            adopted = load_adopted(adopt, inputs)
        except ValueError as e:
            failures.append(str(e))
    # 失敗がある回（設定が読めない・採った案が使えない）は何も書かない
    versions = [] if failures else plan_versions(inputs, adopted, run_id, now)
    written: list[str] = []
    if apply:
        unwritten = 0
        for path, data in versions:
            try:
                write_version(path, data)
                written.append(str(path))
            except OSError:
                unwritten += 1
        if unwritten:
            degraded.append(f"facts の版を書けない部屋 {unwritten}件")
    status = "failed" if failures else ("partial" if degraded else "ok")
    summary = {"status": status, "rooms": len(items), "rooms_with_issues": len(issues),
               "no_material": no_material, **total, "shooting_notes": len(shoot),
               "planned_versions": len(versions), "written": len(written),
               "adopted": len(adopted[1]) if adopted else 0,
               "adopted_ng_words": [w for _p, d in versions if d[RECORD_KEY]["adopted"]
                                    for w in d[RECORD_KEY]["check"]["ng_words"]],
               "sent": 0, "send_failed": 0, "failures": failures, "degraded": degraded}
    posts = planned_posts(summary)
    if post:
        for channel, text in posts:
            ok = poster(channel, text)
            summary["sent" if ok else "send_failed"] += 1
        if summary["send_failed"]:
            status = summary["status"] = "failed" if failures else "partial"
    steps += [
        {"step": "n03", "state": "executed" if items else "skipped", "checked": len(items), **total},
        {"step": "n04", "state": "executed", "note": "この run の json に記録"},
        {"step": "n05", "state": "not_run", "reason": "人が見る", "review_count": len(issues)},
        {"step": "n06", "state": "executed" if adopted else "not_run",
         "reason": "紹介文の直し案は松野さんが頼んだ時だけ定額枠の AI が作る（このスクリプトは AI を呼ばない）"},
        {"step": "n07", "state": "executed" if items else "skipped", "notes": len(shoot)},
        {"step": "n08", "state": "executed" if apply and versions else "not_run",
         "reason": "" if apply else "--apply が無いので書かない", "planned": [p.name for p, _d in versions],
         "written": written},
        {"step": "n09", "state": "executed" if post and posts else "not_run",
         "reason": "" if post else "--post が無いので送らない",
         "would_post": [c for c, _t in posts], "text": "\n\n".join(t for _c, t in posts),
         "sent": summary["sent"], "send_failed": summary["send_failed"]},
    ]
    return {**base, "status": status, "summary": summary, "steps": steps, "items": issues}


def save_run(result: dict[str, Any], state_dir: Path) -> Path:
    (state_dir / "runs").mkdir(parents=True, exist_ok=True)
    out_dir = state_dir / "outputs" / result["run_id"]
    n = 0
    for it in result.get("items") or []:
        c = it["check"]
        if c["empty_slots"] or c["missing_cuts"]:
            n += 1
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / f"shooting_{n:02d}.md").write_text(
                shooting_note(f"{it['name']} {it['room']}号室", c), encoding="utf-8")
    if n:
        result["output_dir"] = str(out_dir)
    p = state_dir / "runs" / f"{result['run_id']}.json"
    body = json.dumps(result, ensure_ascii=False, indent=2)
    p.write_text(body, encoding="utf-8")
    if not result.get("sample") and result["status"] != "skipped_disabled":
        (state_dir / "latest.json").write_text(body, encoding="utf-8")
    with (state_dir / "daily_log.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps({"run_id": result["run_id"], "status": result["status"],
                            "sample": result.get("sample", False), "summary": result.get("summary")},
                           ensure_ascii=False) + "\n")
    return p


def format_summary(r: dict[str, Any]) -> str:
    head = f"【515 購入後クリエイティブ係（{r.get('mode', 'dry-run')}）】{r['status']}｜run {r['run_id']}"
    if r["status"] == "skipped_disabled":
        return head + "｜停止スイッチで何もしなかった"
    s = r["summary"]
    lines = [head, *build_report(s).split("\n")[1:]]
    lines.append(f"・撮影の指示 {s['shooting_notes']}件｜失敗 {len(s['failures'])}件｜"
                 f"送信{s.get('sent', 0)}・反映{s.get('written', 0)}（書き足す版の予定 {s.get('planned_versions', 0)}件）")
    if s.get("send_failed"):
        lines.append(f"・Slack に出せなかった {s['send_failed']}件")
    if s.get("adopted_ng_words"):
        lines.append(f"・採った文に気をつける語 {len(s['adopted_ng_words'])}件（人が見る）")
    lines += [f"  - {x}" for x in s["failures"] + s["degraded"]]
    if r.get("output_dir"):
        lines.append(f"・出力: {r['output_dir'].replace(str(Path.home()), '~')}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="515 募集素材の点検（既定は dry-run）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("run", aliases=["trial"], help="点検を1回（既定は書かない・送らない）")
    t.add_argument("--apply", action="store_true", help="点検結果と採った案を facts の新しい版に書く")
    t.add_argument("--post", action="store_true", help="直しがあれば #report、読めなければ #ops に出す")
    t.add_argument("--adopt", type=Path, help="採った紹介文の json")
    t.add_argument("--sample", action="store_true", help="架空の値で動かす")
    t.add_argument("--facts-dir", type=Path, help="facts のフォルダを直接指定")
    t.add_argument("--config", type=Path, help="notice_config.json（既定は VACANCY_NOTICE_CONFIG か OneDrive）")
    t.add_argument("--now", help="現在時刻を差し替える（ISO。テスト用）")
    t.add_argument("--json", action="store_true")
    s = sub.add_parser("status", help="直近の実行の要約")
    for p in (t, s):
        p.add_argument("--state-dir", type=Path,
                       default=Path(os.environ.get("CREATIVE515_STATE_DIR", DEFAULT_STATE)))
    a = ap.parse_args(argv)

    if a.cmd == "status":
        d, err = load_json(a.state_dir / "latest.json")
        if d is None:
            print(f"実行の記録なし（{err}）")
            return 1
        print(format_summary(d))
        return 0

    a.state_dir.mkdir(parents=True, exist_ok=True)
    result = run_trial(now_jst(a.now), dict(os.environ), sample=a.sample,
                       facts_dir=a.facts_dir, config=a.config, apply=a.apply, post=a.post, adopt=a.adopt)
    path = save_run(result, a.state_dir)
    print(json.dumps(result, ensure_ascii=False, indent=2) if a.json else format_summary(result))
    print(f"記録: {path}", file=sys.stderr)
    summary = result.get("summary") or {}
    return 1 if result["status"] == "failed" or summary.get("send_failed") else 0


if __name__ == "__main__":
    sys.exit(main())
