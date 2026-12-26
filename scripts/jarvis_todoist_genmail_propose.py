#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""GenMail（admin）要対応 → Todoist 候補提案（了承後 create）.

何をする物か:
  GenMail で「要対応」と判定したメールを書いた入口 MD を読み、Todoist の候補を番号つきで出す。
  AI は呼ばない（レーンは題と要約の言葉だけで推定）。無言の自動起票はしない。
  Todoist に作るのは、本人が番号で了承した分（--apply --select）だけ。
  312 ダイジェスト（jarvis_todoist_312_digest.py）が --json で呼ぶ。

入力:
  引数なし（既定）       入口 MD を読んで提案する。Todoist には触らない
  --inbox パス           入口 MD を差し替える
  --json                 提案を JSON で出す
  --apply --select 1,3   保存した提案のその番号を起票する（all で全部）
  --apply --select 1 --dry-run  起票せずに題だけ見る
  入口 MD の既定は config/todoist_projects.yaml の genmail_propose.inbox_path
  （相対ならリポ基準。無ければ .jarvis_state/genmail_action_needed.md）。
  見本は .jarvis_state/genmail_action_needed.example.md。形式（1件1ブロック）:

    ## 件名または短いタイトル
    lane: ai_raimo
    summary: 1行要約
    account: admin

  lane・summary・account は省ける。題が「example」「例:」で始まるブロックは読まない。

出力:
  stdout に番号つきの提案と起票の結果。
  .jarvis_state/todoist_genmail_propose.json（リポ基準・git 対象外）に最後の提案と起票済みの印（直近200件）。
  起票済みの件は、題と要約が同じなら次の提案に出ない。
  終了コード: 0=成功／1=入口 MD が無い・提案が無い・--select が無いか合わない・起票の失敗が1件でもある。

注意:
  - --apply の番号は、最後に出した提案の番号。312 ダイジェストが動くと提案は作り直される。
    入口 MD を書き足した後は、直前に提案を出し直してから選ぶ。
  - レーン properties は物件と管理会社のラベルが要るため、起票の時は ai_raimo に入れる（--dry-run の表示は properties のまま）。

設定（秘密の値はコード・ログに出さない。雛形は config/personal.example.env）:
  環境変数 → .env.jarvis_private の順に読む。どれも任意
    JARVIS_PYTHON_MAC              子スクリプトを動かす Python。無ければホーム直下 selenium_env/venv/bin/python、
                                   それも無ければ起動した Python
    MEETING_MINUTES_FAMILY_TERMS   レーン kazoku とみなす家族の呼び名（| 区切り。714 と共用）
                                   無ければ「家族」の語だけで見分ける
  config/todoist_projects.yaml（読むのに PyYAML が要る。読めない時は一般の語と既定の入口で動く）
    genmail_propose                inbox_path・gmail_account（接続アカウントの呼び名）・gmail_account_note（表示の補足）
    property_labels・pm_labels     レーン properties とみなす物件・管理会社の名前（ラベル名。末尾の棟番号 I・II は外して当てる）
  Todoist のトークンはこのスクリプトでは読まない。子の jarvis_todoist_api.py が環境変数から読む。

画面:
  ブラウザ・Selenium は使わない（selenium_env は Python の置き場の名前だけ）。画面なし・ロック中でも動く。

実行例:
  cd <リポ> && set -a && source .env.jarvis_private && set +a
  ~/selenium_env/venv/bin/python scripts/jarvis_todoist_genmail_propose.py
  ~/selenium_env/venv/bin/python scripts/jarvis_todoist_genmail_propose.py --apply --select 1

テスト: scripts/tests/test_jarvis_todoist_genmail_propose.py（子プロセス・ネットワークなし）
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
STATE_PATH = REPO / ".jarvis_state" / "todoist_genmail_propose.json"
INBOX_DEFAULT = REPO / ".jarvis_state" / "genmail_action_needed.md"
EXAMPLE_PATH = REPO / ".jarvis_state" / "genmail_action_needed.example.md"
YAML_PATH = REPO / "config" / "todoist_projects.yaml"
DEFAULT_PY = Path.home() / "selenium_env" / "venv" / "bin" / "python"
JST = timezone(timedelta(hours=9))

FAMILY_TERMS_ENV = "MEETING_MINUTES_FAMILY_TERMS"

# 上から順に当てる。人・取引先・物件の名前はここに書かず、設定から足す（_extra_terms）
LANE_HINTS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"幹事|飲み会|懇親会|新年会|BBQ|遊愛会", re.I), "kanji"),
    (re.compile(r"家族", re.I), "kazoku"),
    (re.compile(r"戸建|土地値|楽待|健美家|物件調査|千三つ", re.I), "kodate"),
    (re.compile(r"修繕|退去|原状|空室|管理会社", re.I), "properties"),
    (re.compile(r"神大家|WeStudy|グルコン|815|オプチャ", re.I), "kamiooya"),
    (
        re.compile(r"Todoist|ダッシュボード|KURASHIFT|アプリ|FRIDAY|GenCode|Mesh", re.I),
        "apps",
    ),
    (re.compile(r"Raimo|チャプロ|Cursor|Grok|AI|Jarvis|Genspark|GenMail|課金|カード", re.I), "ai_raimo"),
]


def _setting(key: str) -> str:
    """環境変数 → .env.jarvis_private の順に読む（jarvis_personal_config と同じ読み方）。値は出さない。"""
    try:
        from jarvis_personal_config import personal_value  # noqa: PLC0415

        return (personal_value(key) or "").strip()
    except Exception:  # noqa: BLE001 — 読めない時は環境変数だけ
        return (os.environ.get(key) or "").strip()


def _py() -> str:
    """子スクリプトの Python。設定 JARVIS_PYTHON_MAC → ホーム直下の既定 → 起動した Python の順。"""
    v = _setting("JARVIS_PYTHON_MAC")
    py = Path(v).expanduser() if v else DEFAULT_PY
    return str(py) if py.is_file() else sys.executable


def _py_label() -> str:
    """案内に出す Python。ホームの下なら ~ で書く。"""
    py = _py()
    home = str(Path.home())
    return "~" + py[len(home):] if py.startswith(home + os.sep) else py


def _extra_terms(lane: str) -> list[str]:
    """設定にある名前（小文字）。家族の呼び名は環境変数、物件・管理会社は YAML のラベル名。文字どおりに当てる。"""
    terms: list[str] = []
    if lane == "kazoku":
        terms = re.split(r"[|,、\n]", _setting(FAMILY_TERMS_ENV))
    elif lane == "properties":
        data = _yaml_doc()
        props = [re.sub(r"[IVX]+$", "", str(k)) for k in data.get("property_labels") or {}]
        terms = props + [str(k) for k in data.get("pm_labels") or {}]
    return [t.strip().lower() for t in terms if t.strip()]


def _now_iso() -> str:
    return datetime.now(JST).isoformat(timespec="seconds")


def _yaml_doc() -> dict[str, Any]:
    """config/todoist_projects.yaml。読めない時は空。"""
    try:
        import yaml  # type: ignore

        return yaml.safe_load(YAML_PATH.read_text(encoding="utf-8")) or {}
    except Exception:
        return {}


def _yaml_setting(key: str) -> str:
    """genmail_propose の値。無い時は空。"""
    return str((_yaml_doc().get("genmail_propose") or {}).get(key) or "").strip()


def _inbox_path() -> Path:
    rel = _yaml_setting("inbox_path")
    return REPO / Path(rel).expanduser() if rel else INBOX_DEFAULT


def _account() -> str:
    return _yaml_setting("gmail_account") or "admin"


def _load_state() -> dict[str, Any]:
    if not STATE_PATH.is_file():
        return {"proposals": [], "created_fingerprints": [], "last_propose_at": None}
    try:
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {"proposals": [], "created_fingerprints": [], "last_propose_at": None}


def _save_state(state: dict[str, Any]) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(
        json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def _guess_lane(title: str, summary: str) -> str:
    blob = f"{title}\n{summary}"
    for pat, lane in LANE_HINTS:
        if pat.search(blob) or any(t in blob.lower() for t in _extra_terms(lane)):
            return lane
    return "ai_raimo"


def _parse_inbox(text: str) -> list[dict[str, Any]]:
    """## 見出しブロックを候補に。"""
    text = (text or "").strip()
    if not text or text.startswith("# GenMail") and "まだ項目がありません" in text:
        # example-only
        pass
    parts = re.split(r"(?m)^##\s+", text)
    items: list[dict[str, Any]] = []
    for part in parts[1:]:
        lines = part.strip().splitlines()
        if not lines:
            continue
        title = lines[0].strip()
        if title.lower().startswith("example") or "例:" in title[:10]:
            continue
        meta: dict[str, str] = {}
        body_lines: list[str] = []
        for ln in lines[1:]:
            m = re.match(r"^([a-zA-Z_]+)\s*:\s*(.+)$", ln.strip())
            if m:
                meta[m.group(1).strip().lower()] = m.group(2).strip()
            elif ln.strip():
                body_lines.append(ln.strip())
        summary = meta.get("summary") or (" ".join(body_lines)[:200] if body_lines else title)
        lane = meta.get("lane") or _guess_lane(title, summary)
        account = meta.get("account") or _account()
        fp = hashlib.sha1(f"{title}|{summary}".encode("utf-8")).hexdigest()[:16]
        items.append(
            {
                "title": title[:200],
                "summary": summary[:500],
                "lane": lane,
                "account": account,
                "fingerprint": fp,
            }
        )
    return items


def _print_block(cands: list[dict[str, Any]]) -> None:
    print("📎 GenMail要対応（提案）")
    note = _yaml_setting("gmail_account_note")
    print(f"- 接続Gmail: {_account()}" + (f"（{note}）" if note else ""))
    print("- 無言起票なし。了承後: --apply --select N")
    if not cands:
        print("- 候補なし（入口 MD に ## 見出しで追記してください）")
        print(f"- 入口: {_inbox_path()}")
        return
    for c in cands:
        print(f"#{c['n']} [{c['lane']}] {c['title']}")
        if c.get("summary") and c["summary"] != c["title"]:
            print(f"    {c['summary']}")
    print(
        f"  了承後: {_py_label()} scripts/jarvis_todoist_genmail_propose.py"
        " --apply --select 1"
    )


def cmd_propose(args: argparse.Namespace) -> int:
    path = Path(args.inbox) if args.inbox else _inbox_path()
    if not path.is_file():
        EXAMPLE_PATH.parent.mkdir(parents=True, exist_ok=True)
        if not EXAMPLE_PATH.is_file():
            EXAMPLE_PATH.write_text(
                "# GenMail 要対応（例）\n\n"
                "## 例: 件名をここに\n"
                "lane: ai_raimo\n"
                "summary: 1行要約\n"
                "account: admin\n",
                encoding="utf-8",
            )
        print(
            f"入口ファイルがありません: {path}\n"
            f"GenMail の要対応を ## 見出しで追記するか、例をコピー:\n"
            f"  cp {EXAMPLE_PATH} {path}",
            file=sys.stderr,
        )
        return 1

    text = path.read_text(encoding="utf-8")
    raw = _parse_inbox(text)
    state = _load_state()
    done = set(state.get("created_fingerprints") or [])
    cands = []
    n = 0
    for item in raw:
        if item["fingerprint"] in done:
            continue
        n += 1
        item["n"] = n
        item["label"] = "quick"
        cands.append(item)

    state["proposals"] = cands
    state["last_propose_at"] = _now_iso()
    state["inbox_path"] = str(path)
    _save_state(state)

    if args.json:
        print(json.dumps({"proposals": cands, "inbox": str(path)}, ensure_ascii=False, indent=2))
    else:
        _print_block(cands)
    return 0


def _create_task(c: dict[str, Any], *, dry_run: bool) -> dict[str, Any]:
    lane = str(c.get("lane") or "ai_raimo")
    title = str(c.get("title") or "").strip()
    note = (
        f"出典: GenMail要対応（{c.get('account') or 'admin'}）\n"
        f"サマリ: {c.get('summary') or ''}"
    )
    comment = (
        f"サマリ: {c.get('summary') or title}\n"
        f"アウトプット:\n"
        f"- [GenMail入口](file://{_inbox_path()})"
    )
    if dry_run:
        return {"ok": True, "dry": True, "lane": lane, "title": title}
    cmd = [
        _py(),
        str(REPO / "scripts" / "jarvis_todoist_api.py"),
        "create-task",
        "--lane",
        lane,
        "--title",
        title,
        "--note",
        note[:1500],
        "--label",
        "quick",
        "--comment",
        comment[:1900],
        "--json",
    ]
    # properties レーンは物件+PM必須 → GenMailでは避ける（ヒントが properties でも ai_raimo に落とす）
    if lane == "properties":
        # タイトルに物件が無いと失敗するため、運用レーンへ
        cmd[cmd.index("--lane") + 1] = "ai_raimo"
        lane = "ai_raimo"
    proc = subprocess.run(cmd, capture_output=True, text=True, cwd=str(REPO))
    if proc.returncode != 0:
        return {
            "ok": False,
            "error": (proc.stderr or proc.stdout or "").strip()[:500],
            "lane": lane,
            "title": title,
        }
    try:
        data = json.loads(proc.stdout.strip().splitlines()[-1])
    except Exception:
        data = {"ok": True, "raw": proc.stdout.strip()[:300]}
    data["lane"] = lane
    data["title"] = title
    data["fingerprint"] = c.get("fingerprint")
    return data


def cmd_apply(args: argparse.Namespace) -> int:
    state = _load_state()
    cands: list[dict[str, Any]] = list(state.get("proposals") or [])
    if not cands:
        raise SystemExit("提案がありません。先に propose（引数なし）を実行してください。")

    select = (args.select or "").strip().lower()
    if not select:
        raise SystemExit("--select 1,2 または --select all が必要です")

    chosen: list[dict[str, Any]] = []
    if select in ("all", "*"):
        chosen = list(cands)
    else:
        nums = set()
        for part in re.split(r"[,\s]+", select):
            if part.isdigit():
                nums.add(int(part))
        for c in cands:
            if int(c.get("n") or 0) in nums:
                chosen.append(c)
        if not chosen:
            raise SystemExit(f"番号に一致する候補がありません: {select}")

    dry = bool(args.dry_run)
    results = []
    fps = list(state.get("created_fingerprints") or [])
    for c in chosen:
        r = _create_task(c, dry_run=dry)
        results.append(r)
        if r.get("ok") and not dry and c.get("fingerprint"):
            fps.append(str(c["fingerprint"]))

    state["created_fingerprints"] = fps[-200:]
    state["last_apply_at"] = _now_iso()
    state["last_apply_results"] = results
    _save_state(state)

    print("📎 Todoist起票（GenMail）" + (" DRY-RUN" if dry else ""))
    for r in results:
        if r.get("ok"):
            if dry:
                print(f"- [dry] [{r.get('lane')}] {r.get('title')}")
            else:
                print(f"- created id={r.get('id')} lane={r.get('lane')} {r.get('title')}")
        else:
            print(f"- FAIL: {r.get('error')} / {r.get('title')}", file=sys.stderr)
    return 0 if all(x.get("ok") for x in results) else 1


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="GenMail要対応 → Todoist 提案")
    p.add_argument("--inbox", default=None, help="入口 MD パス")
    p.add_argument("--json", action="store_true")
    p.add_argument("--apply", action="store_true")
    p.add_argument("--select", default=None)
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args(argv)
    if args.apply:
        return cmd_apply(args)
    return cmd_propose(args)


if __name__ == "__main__":
    raise SystemExit(main())
