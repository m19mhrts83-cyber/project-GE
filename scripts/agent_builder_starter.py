#!/usr/bin/env python3
"""社員ビルダーを人に渡す「入れ物」（新しいリポの中身）を、空のフォルダに作る（2026-12-06）。AI は呼ばない。

このリポ（本物の社員・個人の運用がある）を丸ごと渡さず、社員ビルダーに要る物だけを写す:

  apps/agent-builder/   画面（Next.js）。/agent-team の一覧・社員ページ・流れの再生だけ（ログイン・DB なし）
  scripts/              生成器・ひな形・最初の設定（Python。pyyaml だけ）
  config/               profile の見本・flow.json の形
  docs/AIエージェントチーム/   社員の置き場。最初は架空の見本チーム（3室・8体）
  docs/社員ビルダー_はじめかた.md   手順書（このリポの docs/AIエージェントチーム/社員ビルダー/相手の環境に入れる手順.md の写し）

  python3 scripts/agent_builder_starter.py --out ~/Desktop/agent-builder   # 空のフォルダに作る（あれば止まる）

写す時に、本人の実名（このリポの運用者）を一般の言葉に置き換え、いけともさんの原文の型・本物の data/・判断ログは入れない。
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DASH = REPO / "apps" / "jarvis-dashboard"
BUILDER = REPO / "docs" / "AIエージェントチーム" / "社員ビルダー"
SAMPLE = BUILDER / "見本チーム"
GUIDE = BUILDER / "相手の環境に入れる手順.md"
WEB = "apps/agent-builder"

# 画面: このリポのダッシュボードから写す物（デモのページ＝社員ビルダーの部品だけ）
WEB_FILES = [
    "app/layout.demo.tsx",
    "app/page.demo.tsx",
    "app/not-found.demo.tsx",
    "app/agent-team/page.demo.tsx",
    "app/agent-team/[id]/page.demo.tsx",
    "app/agent-team/[id]/story/page.demo.tsx",
    "app/globals.css",
    "app/theme-jarvis.css",
    "app/agent-builder.css",
    "app/demo.css",
    "app/icon.svg",
    "demo/demoData.ts",
    "demo/status.ts",
    # 段階（6つ）と工程ごとの実装（6つ）の正の表。画面は lib/agentStages.ts、Python は scripts/agent_stages.py が読む
    "config/agent_stages.json",
    "lib/agentStages.ts",
    "lib/agentFlow.ts",
    "lib/agentFlowMap.ts",
    "lib/agentFlowStory.ts",
    "lib/agentOrg.ts",
    "lib/agentRoomLedger.ts",
    # 室の台帳・年代記の画面（入れ物では ledger.json が null なので出ない。部品だけ入れてビルドを通す）
    "components/agent-team/RoomLedgerPanel.tsx",
    "components/agent-team/ChroniclePanel.tsx",
    "tsconfig.json",
]
WEB_DIRS = ["components/agent-team/builder"]
SCRIPT_FILES = [
    "agent_builder_prompt.py",
    "agent_stages.py",
    "agent_builder_demo.py",
    "agent_builder_setup.py",
    "agent_profile.py",
    "agent_scaffold.py",
    "agent_flow_source_links.py",
]
CONFIG_FILES = ["profile.example.yaml", "agent_flow.schema.json"]
DEPS = ["next", "react", "react-dom", "mermaid"]
DEV_DEPS = ["typescript", "@types/node", "@types/react", "@types/react-dom"]

# 写す時の置き換え（このリポの運用者の呼び名・この家だけの呼び名）
SCRUB = (("松野さん", "本人"), ("松野", "本人"))

AGENT_TEAM_TYPES = '''/**
 * 組織図の部品（OrgMotion）が使う型だけ。配る入れ物では、本物の社員データ（agentTeam.json）を持たない。
 */
export type AgentTeamAgent = { id: string; name?: string; status: string };
export type AgentTeamDept = { id: string; name?: string; status?: string; moved_to?: string };
export type OrcaBotsPayload = { bots: { code: string; paused?: boolean }[] };
'''

NEXT_CONFIG = '''/**
 * 社員ビルダー（配る入れ物）。ページは *.demo.tsx だけ（元のリポのデモと同じ部品）。
 */
/** @type {import('next').NextConfig} */
module.exports = {
  reactStrictMode: true,
  pageExtensions: ["demo.tsx", "demo.ts"],
  poweredByHeader: false,
};
'''

NEXT_ENV = '/// <reference types="next" />\n/// <reference types="next/image-types/global" />\n'

VERCEL_JSON = {"$schema": "https://openapi.vercel.sh/vercel.json", "framework": "nextjs", "regions": ["hnd1"]}

GITIGNORE = """# 秘密・その PC だけの値（Git に入れない）
.env
.env.*
!.env.example
config/profile.yaml
# 生成物
node_modules/
.next/
__pycache__/
.DS_Store
"""

README = """# 社員ビルダー

AI 社員（エージェント）の仕事の流れを、図と再生で見せて、作るためのプロンプトを出す仕組み。

- 手順書: [docs/社員ビルダー_はじめかた.md](docs/社員ビルダー_はじめかた.md)（上から順にやれば動きます）
- 社員の置き場: `docs/AIエージェントチーム/`（最初は架空の見本チーム）
- 画面: `apps/agent-builder/`（`npm run dev` → http://localhost:3002/agent-team）

出どころ: プロンプトの構成（並びと進め方）は池田朋弘さん（Workstyle Evolution）のハンズオン
「自分専用AIエージェントチーム構築術」の配布プロンプトの型を参考。本文は自作で、原文は入れていません。
"""


class StarterError(RuntimeError):
    pass


def _scrub(text: str) -> str:
    for a, b in SCRUB:
        text = text.replace(a, b)
    return text


def _copy_text(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if src.suffix in (".svg", ".png", ".ico"):
        shutil.copyfile(src, dst)
        return
    dst.write_text(_scrub(src.read_text(encoding="utf-8")), encoding="utf-8")


def package_json() -> str:
    src = json.loads((DASH / "package.json").read_text(encoding="utf-8"))
    deps = {k: src["dependencies"][k] for k in DEPS}
    dev = {k: src["devDependencies"][k] for k in DEV_DEPS}
    out = {
        "name": "agent-builder",
        "private": True,
        "version": "0.1.0",
        "scripts": {"dev": "next dev --port 3002", "build": "next build", "start": "next start --port 3002"},
        "dependencies": deps,
        "devDependencies": dev,
    }
    return json.dumps(out, ensure_ascii=False, indent=2) + "\n"


def build(out: Path) -> list[str]:
    if out.exists() and any(out.iterdir()):
        raise StarterError(f"{out} は空ではありません。空のフォルダか、まだ無い場所を指定してください（上書きしない）")
    if not GUIDE.is_file():
        raise StarterError(f"手順書がありません: {GUIDE}")
    written: list[str] = []

    def put(rel: str, body: str) -> None:
        p = out / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")
        written.append(rel)

    for rel in WEB_FILES:
        _copy_text(DASH / rel, out / WEB / rel)
        written.append(f"{WEB}/{rel}")
    for d in WEB_DIRS:
        for src in sorted((DASH / d).rglob("*")):
            if src.is_file():
                rel = src.relative_to(DASH).as_posix()
                _copy_text(src, out / WEB / rel)
                written.append(f"{WEB}/{rel}")
    put(f"{WEB}/lib/agentTeam.ts", AGENT_TEAM_TYPES)
    put(f"{WEB}/next.config.js", NEXT_CONFIG)
    put(f"{WEB}/next-env.d.ts", NEXT_ENV)
    put(f"{WEB}/package.json", package_json())
    put(f"{WEB}/vercel.json", json.dumps(VERCEL_JSON, ensure_ascii=False, indent=2) + "\n")

    for name in SCRIPT_FILES:
        _copy_text(REPO / "scripts" / name, out / "scripts" / name)
        written.append(f"scripts/{name}")
    for name in CONFIG_FILES:
        _copy_text(REPO / "config" / name, out / "config" / name)
        written.append(f"config/{name}")

    # 社員の置き場: 見本チームをそのまま最初のチームにする（hub の行だけ配る先の場所に）
    hub = out / "docs" / "AIエージェントチーム"
    for src in sorted(SAMPLE.rglob("*")):
        if src.is_file():
            rel = src.relative_to(SAMPLE)
            _copy_text(src, hub / rel)
            written.append(f"docs/AIエージェントチーム/{rel.as_posix()}")
    reg = hub / "agents_registry.yaml"
    reg.write_text(
        re.sub(r"^hub: .*$", "hub: docs/AIエージェントチーム", reg.read_text(encoding="utf-8"), count=1, flags=re.M),
        encoding="utf-8",
    )
    put("docs/社員ビルダー_はじめかた.md", _scrub(GUIDE.read_text(encoding="utf-8")))
    put("README.md", README)
    put(".gitignore", GITIGNORE)
    put("requirements.txt", "pyyaml>=6\n")
    put(".env.example", "# 秘密の値はここ（.env）に書く。Git に入れない。社員ビルダーの画面だけなら何も要らない\n# SLACK_WEBHOOK_URL=\n")

    # 画面のデータ（見本チームから）。入れ物に写した生成器をそのまま動かす（配る先で作るのと同じ物になる）
    r = subprocess.run([sys.executable, str(out / "scripts" / "agent_builder_demo.py")], capture_output=True, text=True)
    if r.returncode != 0:
        raise StarterError(f"画面のデータを作れませんでした: {r.stderr.strip() or r.stdout.strip()}")
    written += [p.relative_to(out).as_posix() for p in sorted((out / WEB / "demo" / "data").rglob("*")) if p.is_file()]

    leaks = [w for w in written if "松野" in (out / w).read_text(encoding="utf-8", errors="ignore")] if written else []
    if leaks:
        raise StarterError(f"本人の名前が残っています: {leaks[:5]}")
    return written


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, required=True, help="作る場所（空のフォルダか、まだ無い場所）")
    args = ap.parse_args()
    out = args.out.expanduser().resolve()
    try:
        if out == REPO or REPO in out.parents:
            raise StarterError("このリポの中には作れません（別の場所を指定してください）")
        written = build(out)
    except (StarterError, OSError, KeyError) as e:
        print(f"止めました: {e}", file=sys.stderr)
        return 1
    print(f"作りました: {out}（{len(written)} ファイル）")
    print("次: 手順書 docs/社員ビルダー_はじめかた.md の「3. 自分の GitHub に置く」から")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
