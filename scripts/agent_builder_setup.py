#!/usr/bin/env python3
"""社員ビルダーの最初の設定を1回で済ませる（配布先で使う・2026-12-06）。AI は呼ばない。

配布用の入れ物（scripts/agent_builder_starter.py で作ったフォルダ）の中で動かす。やる事は4つだけ:

  1. config/profile.yaml を作る（呼び名・報告の出口。見本 config/profile.example.yaml を写して値を入れる。既にあれば触らない）
  2. 社員の登記簿 docs/AIエージェントチーム/agents_registry.yaml の呼び名を入れる
     --start sample … 見本チーム（架空の8体）を残して始める（画面に「デモ」と出る）
     --start empty  … 見本を消して、空のチームから始める（見本のフォルダは消さずに _見本チーム/ へ移す）
  3. 最初の社員フォルダを1つ作る（--first-agent を渡した時だけ。scripts/agent_scaffold.py と同じひな形・登記簿に「設計中」で足す）
  4. 画面のデータを作り直す（scripts/agent_builder_demo.py）

  python3 scripts/agent_builder_setup.py --owner オーナー                       # 見本のまま始める
  python3 scripts/agent_builder_setup.py --owner 山田 --start empty \\
      --first-agent 111 --first-name 問い合わせ仕分け係 --first-room 100_問い合わせ受付室   # 空から1体目を作る
  python3 scripts/agent_builder_setup.py --dry-run ...                           # 何をするかだけ見る

秘密の値（パスワード・鍵・メールアドレス）はここでは聞かない・書かない。鍵は .env に置き、profile には env の名前だけ。
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import agent_builder_demo as demo  # noqa: E402
import agent_profile  # noqa: E402
import agent_scaffold  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
HUB = REPO / "docs" / "AIエージェントチーム"
REG = HUB / "agents_registry.yaml"
PROFILE_EXAMPLE = REPO / "config" / "profile.example.yaml"
PROFILE_LOCAL = REPO / "config" / "profile.yaml"
SAMPLE_PARKED = HUB / "_見本チーム"
ROOM_RE = re.compile(r"^\d00_[^/\\]+$")


class SetupError(RuntimeError):
    pass


def write_profile(owner: str, chat: str, dry: bool) -> str:
    if PROFILE_LOCAL.exists():
        return f"そのまま: {PROFILE_LOCAL.relative_to(REPO)}（既にあるので触らない）"
    text = PROFILE_EXAMPLE.read_text(encoding="utf-8")
    text = re.sub(r'(\n  display_name: )""', lambda m: f'{m.group(1)}"{owner}"', text, count=1)
    text = re.sub(r"(\n  kind: )Slack(\s)", lambda m: f"{m.group(1)}{chat}{m.group(2)}", text, count=1)
    # 書いた値が読めるか確かめてから置く（推測で直さない）
    data = yaml.safe_load(text)
    if agent_profile.get(data, "owner.display_name") != owner:
        raise SetupError("profile の呼び名を入れられませんでした（見本の形が変わっている）")
    if not dry:
        PROFILE_LOCAL.write_text(text, encoding="utf-8")
    return f"作る: {PROFILE_LOCAL.relative_to(REPO)}（呼び名「{owner}」・報告の出口 {chat}）"


def _load_reg() -> dict:
    if not REG.is_file():
        raise SetupError(f"登記簿がありません: {REG}（配布用の入れ物の中で動かしてください）")
    return yaml.safe_load(REG.read_text(encoding="utf-8")) or {}


def _dump_reg(reg: dict, dry: bool) -> None:
    head = "# 社員の登記簿（id・名前・path・status の正本）。agent_builder_setup.py が書いた後は手で直してよい\n"
    if not dry:
        REG.write_text(head + yaml.safe_dump(reg, allow_unicode=True, sort_keys=False), encoding="utf-8")


def set_team(owner: str, start: str, dry: bool) -> list[str]:
    reg = _load_reg()
    out: list[str] = []
    reg["owner"] = {"display_name": owner}
    reg["hub"] = "docs/AIエージェントチーム"
    if not reg.get("sample"):
        # もう自分のチームになっている（2回目以降）。社員・室には触らない（消さない・見本に戻さない）
        _dump_reg(reg, dry)
        return [f"今のチームはそのまま（見本はもう外してある）。登記簿の呼び名だけ「{owner}」にする"]
    if start == "empty":
        reg.pop("sample", None)
        moved = []
        for row in (reg.get("agents") or {}).values():
            room = str(row.get("path", "")).split("/")[0]
            if room and room not in moved and (HUB / room).is_dir():
                moved.append(room)
        for d in (reg.get("departments") or {}).values():
            room = str(d.get("path") or "")
            if room and room not in moved and (HUB / room).is_dir():
                moved.append(room)
        if moved and not dry:
            SAMPLE_PARKED.mkdir(exist_ok=True)
            for room in moved:
                dst = SAMPLE_PARKED / room
                if dst.exists():
                    raise SetupError(f"{dst} が既にあります。触りません")
                shutil.move(str(HUB / room), str(dst))
        reg["agents"] = {}
        reg["departments"] = {}
        reg["advisors"] = []
        reg["specialists"] = []
        reg.pop("team_lead", None)
        out.append(f"見本チームを外す: 室 {len(moved)} 個を {SAMPLE_PARKED.relative_to(REPO)}/ へ移す（消さない）")
    else:
        reg["sample"] = True
        out.append("見本チーム（架空の8体）のまま始める（画面の頭に「デモ」と出る）")
    _dump_reg(reg, dry)
    out.append(f"登記簿の呼び名を「{owner}」にする: {REG.relative_to(REPO)}")
    return out


def first_agent(agent_id: str, name: str, room: str, dry: bool) -> list[str]:
    check_first_agent(agent_id, name, room)
    profile = agent_profile.load(local=True)
    folder, files = agent_scaffold.scaffold(
        agent_id=agent_id, name=name, room=room, flow_path=None, profile=profile, hub=HUB, write=not dry,
    )
    return _register_first(agent_id, name, room, folder, files, dry)


def check_first_agent(agent_id: str, name: str, room: str) -> None:
    """書く前に確かめる（途中まで書いて止まらないように）。既にいる番号・フォルダは作り直さない。"""
    if not re.fullmatch(r"\d{3}", agent_id):
        raise SetupError("--first-agent は3桁の数字（百の位＝室。例 111）")
    if not ROOM_RE.match(room):
        raise SetupError("--first-room は「100_室の名前」の形（百の位の数字＋_＋名前）")
    if room[0] != agent_id[0]:
        raise SetupError(f"番号 {agent_id} の百の位と室 {room} の番号が合いません")
    if "/" in name or "\\" in name or ".." in name:
        raise SetupError("名前にパスの記号は使えません")
    if agent_id in {str(k) for k in (_load_reg().get("agents") or {})} or list(HUB.glob(f"*/{agent_id}_*")):
        raise SetupError(f"番号 {agent_id} の社員は既にいます。作り直しません（別の番号にする）")


def _register_first(agent_id: str, name: str, room: str, folder: Path, files: dict, dry: bool) -> list[str]:
    reg = _load_reg()
    rid = room.split("_", 1)[0]
    reg.setdefault("departments", {})
    reg["departments"] = reg["departments"] or {}
    reg["departments"].setdefault(rid, {"name": room.split("_", 1)[1], "path": room, "lead": {"name": "隊長これから", "kind": "pending"}})
    reg["agents"] = reg.get("agents") or {}
    reg["agents"][agent_id] = {"name": name, "path": f"{room}/{agent_id}_{name}", "status": "設計中", "report": "report"}
    _dump_reg(reg, dry)
    return [
        f"最初の社員フォルダを作る: {folder.relative_to(REPO)}（{len(files)} ファイル・ひな形）",
        f"登記簿に {agent_id} {name} を「設計中」で足す",
        "工程（flow.json）はまだ無い。会話で起こす: 手順書の「6. 最初の社員の工程（flow.json）を起こす」",
    ]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--owner", required=True, help="画面と依頼文での本人の呼び名（例 オーナー・山田）。メールアドレスは書かない")
    ap.add_argument("--chat", default="Slack", choices=("Slack", "なし"), help="報告の出口（既定 Slack）")
    ap.add_argument("--start", default="sample", choices=("sample", "empty"), help="見本チームのまま／空から")
    ap.add_argument("--first-agent", help="最初の社員の番号（3桁）")
    ap.add_argument("--first-name", help="最初の社員の名前（例 問い合わせ仕分け係）")
    ap.add_argument("--first-room", help="最初の社員の室のフォルダ名（例 100_問い合わせ受付室）")
    ap.add_argument("--dry-run", action="store_true", help="何をするかだけ見せる（書かない）")
    args = ap.parse_args()
    owner = args.owner.strip()
    if not owner or "@" in owner or "/" in owner:
        print("止めました: --owner は呼び名だけ（メールアドレス・パスの記号は使えません）", file=sys.stderr)
        return 1
    if bool(args.first_agent) != bool(args.first_name) or bool(args.first_agent) != bool(args.first_room):
        print("止めました: --first-agent・--first-name・--first-room は3つ一緒に渡してください", file=sys.stderr)
        return 1
    if (HUB / "社員ビルダー").is_dir():
        # 配る元のリポ（本物の社員がいる）では動かさない。本物の登記簿を書き換えないためのガード
        print("止めました: ここは配る元のリポです。scripts/agent_builder_starter.py で作った入れ物の中で動かしてください", file=sys.stderr)
        return 1
    dry = args.dry_run
    steps: list[str] = []
    try:
        if args.first_agent:
            check_first_agent(args.first_agent, args.first_name.strip(), args.first_room.strip())
        steps.append(write_profile(owner, args.chat, dry))
        steps += set_team(owner, args.start, dry)
        if args.first_agent:
            steps += first_agent(args.first_agent, args.first_name.strip(), args.first_room.strip(), dry)
        if dry:
            steps.append(f"画面のデータを作り直す: {demo.OUT.relative_to(REPO)}")
        else:
            files = demo.build(HUB)
            for k, v in files.items():
                p = demo.OUT / k
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(v, encoding="utf-8")
            keep = set(files)
            for p in list(demo.OUT.rglob("*")):
                if p.is_file() and p.relative_to(demo.OUT).as_posix() not in keep:
                    p.unlink()
            team = json.loads(files["team.json"])
            steps.append(f"画面のデータを作り直した: {demo.OUT.relative_to(REPO)}（社員 {len(team['agents'])} 人）")
    except (SetupError, agent_scaffold.ScaffoldError, agent_profile.ProfileError, OSError) as e:
        print(f"止めました: {e}", file=sys.stderr)
        return 1
    print("（見るだけ・まだ書いていない）" if dry else "済みました:")
    for s in steps:
        print(f"  - {s}")
    if not dry:
        print("次: cd apps/agent-builder && npm install && npm run dev → http://localhost:3002/agent-team")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
