#!/usr/bin/env python3
"""★Journal＋直近の Cursor チャットから「いまの関心」を抽出し、その他メールの要確認を軽く更新する。

何をする物か:
  日誌とチャットを読み、いま考えているテーマを最大 6 件にまとめる。未読メールのうち関心に合う物を最大 3 件だけ
  要確認（priority=high）へ上げ、ホームの「いまの関心」を更新する。メールの送信・削除はしない。
  負荷方針: 1日1回想定（朝の Mac 更新に相乗り）。常時監視なし。AI は 1 回／実行。
  AI は Mac の定額 AI（jarvis_flat_ai.py。GenCode → Codex → Cursor → Claude）。使えない時はキーワードの規則で抽出する。

入力:
  - 日誌: 直近 3 日の <vault>/01_Journaling/★Journal/YYYY-MM/YYYY-MM-DD.md（無ければ ★Journal 直下）
  - Cursor の会話ログ: 直近 48 時間に更新された *.jsonl の、本人の発言だけ（subagents は除く）
  - Supabase の triage_items（未処理で、パートナー以外のメール。最大 80 件）
  日誌・発言・メールの件名と要約（120 字まで）は AI へ渡る。渡したくない時は --no-llm。

出力:
  - .jarvis_state/intent_digest.json（どの引数でも上書きする。--check の時だけ書かない）
  - --push の時だけ: triage_items の昇格、sync_meta の intent_digest、その他メールの要約の作り直し
    （jarvis_other_mail_digest.py）、.jarvis_state/intent_sync.json
  - 標準出力に結果の JSON、標準エラーに経過。テーマやメールの件名を含むので公開の場所に貼らない。

使い方（リポの checkout で。supabase の入った Python を使う）:
  cd ~/git-repos && set -a && source .env.jarvis_private && set +a
  ~/selenium_env/venv/bin/python scripts/jarvis_intent_from_journal_chat.py --check           # 設定と置き場の確認
  ~/selenium_env/venv/bin/python scripts/jarvis_intent_from_journal_chat.py --dry-run         # Supabase へ書かない
  ~/selenium_env/venv/bin/python scripts/jarvis_intent_from_journal_chat.py --dry-run --no-llm
  ~/selenium_env/venv/bin/python scripts/jarvis_intent_from_journal_chat.py --push            # 本番の反映
  ~/selenium_env/venv/bin/python scripts/jarvis_intent_from_journal_chat.py --pull-journal --push  # 朝の更新と同じ

  --check         設定と置き場だけを見る（通信・AI・書き込みなし。値は出さない）
  --dry-run       Supabase へ書かない（読みはする）。--push と両方付けたら --dry-run が勝つ
  --push          昇格と sync_meta の反映
  --pull-journal  先に日誌を Drive から Mac へ取り込む（--dry-run を付けても取り込む）
  --no-llm        AI を使わず規則だけで抽出
  --skip-promote  抽出のみ（昇格しない）
  --push も --dry-run も無い時は Supabase を読まず、抽出と intent_digest.json だけ。

設定（値はリポに書かない。名前の一覧は config/personal.example.env）:
  次の 2 つは環境変数だけを見る（子の処理も環境変数で見るため、上のように source してから動かす）:
  JARVIS_SUPABASE_URL・JARVIS_SUPABASE_SERVICE_ROLE_KEY
      --push では必須。無ければ何もせず終了コード 2 で止まる。--dry-run ではメールの照合を飛ばして続ける
  次は任意で、環境変数 → .env.jarvis_private の順に読む（jarvis_personal_config.py）:
  JARVIS_INTENT_PARTNER_KEYWORDS  規則で「パートナー・管理運用」と見分ける取引先の名前（| 区切り）。
      無ければ一般の語だけで見分ける。AI で抽出できた時は使わない
  JARVIS_OBSIDIAN_VAULT           Obsidian の vault（既定 $HOME/Documents/500_Obsidian_r1）。
      --pull-journal の取込先は jarvis_obsidian_ogd_pull.py の既定の場所のまま（この設定では変わらない）
  JARVIS_INTENT_TRANSCRIPT_DIRS   会話ログのフォルダ（: 区切り）。既定は $HOME/.cursor/projects の下の、
      $HOME/Downloads と $HOME/git-repos の agent-transcripts
  JARVIS_STATE_DIR                状態の置き場（既定 リポ直下の .jarvis_state）
  JARVIS_PYTHON_MAC               日誌の取込を動かす Python（既定 $HOME/selenium_env/venv/bin/python、無ければ今の Python）

画面（ブラウザ）:
  使わない。launchd・SSH からも動く（selenium_env は共用の Python 環境の名前で、Selenium は使わず、
  --headless の指定も要らない）。

終了コード:
  0 最後まで動いた（AI・日誌の取込・要約の作り直しの失敗は標準エラーに出して続ける）／
  1 Supabase の失敗などの例外・--check で不足あり／2 --push に必要な設定が無い・引数の誤り

呼び出し元: 朝の Mac 更新（jarvis_morning_mac_refresh.py が --pull-journal --push で呼ぶ）
テスト: scripts/tests/test_jarvis_intent_from_journal_chat.py（ネット・AI・画面・本物の設定なし）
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
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
from jarvis_personal_config import personal_value  # noqa: E402

JST = ZoneInfo("Asia/Tokyo")
REPO = Path(__file__).resolve().parents[1]
JOURNAL_REL = Path("01_Journaling") / "★Journal"
OGD_PULL = REPO / "scripts" / "jarvis_obsidian_ogd_pull.py"
SUPABASE_ENVS = ("JARVIS_SUPABASE_URL", "JARVIS_SUPABASE_SERVICE_ROLE_KEY")
PARTNER_KEYWORDS_ENV = "JARVIS_INTENT_PARTNER_KEYWORDS"

JOURNAL_DAYS = 3
TRANSCRIPT_HOURS = 48
CHAT_CHAR_BUDGET = 15_000
JOURNAL_CHAR_BUDGET = 12_000
PROMOTE_MAX = 3

# 規則フォールバック用（テーマ id → キーワード）。取引先の名前は公開リポに書かず、設定から partner_ops に足す
RULE_THEMES: list[tuple[str, str, list[str]]] = [
    ("card_mig", "カード切替・年会費", ["カード", "Olive", "PP", "年会費", "CCNet", "Vpass", "切替"]),
    ("re_purchase", "不動産購入・物件紹介", ["物件紹介", "戸建", "買付", "利回り", "クラシフト", "KURASHIFT"]),
    ("partner_ops", "パートナー・管理運用", ["退去", "修繕", "空室", "パートナー"]),
    ("ai_tooling", "AI・Cursor・Jarvis", ["Jarvis", "Cursor", "AI", "プロンプト", "ダッシュボード"]),
    ("finance_cash", "家計・振分・引落", ["引落", "振分", "Olive", "給与", "Zaim", "契約者貸付"]),
]


def _setting(name: str) -> str:
    try:
        return personal_value(name).strip()
    except ValueError:  # 設定ファイルの引用符が崩れている時は環境変数だけ見る
        return (os.environ.get(name) or "").strip()


def _path_setting(name: str, default: Path) -> Path:
    raw = _setting(name)
    return Path(raw).expanduser() if raw else default


def journal_dir() -> Path:
    return _path_setting("JARVIS_OBSIDIAN_VAULT", Path.home() / "Documents" / "500_Obsidian_r1") / JOURNAL_REL


def _cursor_project_slug(folder: Path) -> str:
    """Cursor が会話ログのフォルダ名に使う形（先頭の / を除き、英数字以外を - にする）。"""
    return re.sub(r"[^A-Za-z0-9]+", "-", str(folder)).strip("-")


def transcript_roots() -> list[Path]:
    raw = _setting("JARVIS_INTENT_TRANSCRIPT_DIRS")
    if raw:
        return [Path(p.strip()).expanduser() for p in raw.split(os.pathsep) if p.strip()]
    home = Path.home()
    return [
        home / ".cursor" / "projects" / _cursor_project_slug(home / name) / "agent-transcripts"
        for name in ("Downloads", "git-repos")
    ]


def state_dir() -> Path:
    return _path_setting("JARVIS_STATE_DIR", REPO / ".jarvis_state")


def child_python() -> str:
    """日誌の取込を動かす Python。JARVIS_PYTHON_MAC → ホーム直下の既定 → 今の Python の順。"""
    py = _path_setting("JARVIS_PYTHON_MAC", Path.home() / "selenium_env" / "venv" / "bin" / "python")
    return str(py) if py.is_file() else sys.executable


def partner_keywords() -> list[str]:
    return [w.strip() for w in _setting(PARTNER_KEYWORDS_ENV).split("|") if w.strip()]


def rule_themes() -> list[tuple[str, str, list[str]]]:
    extra = partner_keywords()
    return [
        (tid, label, [*extra, *kws] if tid == "partner_ops" else kws)
        for tid, label, kws in RULE_THEMES
    ]


def missing_supabase_envs() -> list[str]:
    return [name for name in SUPABASE_ENVS if not (os.environ.get(name) or "").strip()]


def missing_supabase_message(missing: list[str]) -> str:
    return (
        f"設定が足りません: {'・'.join(missing)}（.env.jarvis_private に書き、"
        "set -a && source .env.jarvis_private && set +a をしてから動かしてください）"
    )


def check() -> int:
    """設定と置き場だけを見る（通信・書き込みなし。値は出さない）。"""
    ok = True
    missing = missing_supabase_envs()
    if missing:
        ok = False
        print(f"NG Supabase: {missing_supabase_message(missing)}")
    else:
        print("OK Supabase: 設定あり（つながるかは実行時に分かる）")
    if journal_dir().is_dir():
        print("OK 日誌: フォルダあり")
    else:
        ok = False
        print("NG 日誌: フォルダが無い（JARVIS_OBSIDIAN_VAULT で vault を指定できる）")
    roots = transcript_roots()
    found = sum(root.is_dir() for root in roots)
    if found:
        print(f"OK 会話ログ: {found}/{len(roots)} フォルダあり")
    else:
        ok = False
        print("NG 会話ログ: フォルダが無い（JARVIS_INTENT_TRANSCRIPT_DIRS で指定できる）")
    words = len(partner_keywords())
    print(f"OK 取引先の語: {words} 件" if words else f"-- 取引先の語: 未設定（任意。{PARTNER_KEYWORDS_ENV}）")
    return 0 if ok else 1


def now_iso() -> str:
    return datetime.now(JST).strftime("%Y-%m-%dT%H:%M:%S%z")


def today_jst() -> datetime:
    return datetime.now(JST)


def load_state() -> dict[str, Any]:
    path = state_dir() / "intent_sync.json"
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def save_state(state: dict[str, Any]) -> None:
    write_json(state_dir() / "intent_sync.json", state)


def sb_client() -> Any:
    missing = missing_supabase_envs()
    if missing:
        raise SystemExit(missing_supabase_message(missing))
    from supabase import create_client

    url, key = (os.environ[name].strip() for name in SUPABASE_ENVS)
    return create_client(url, key)


def maybe_pull_journal() -> int:
    if not OGD_PULL.is_file():
        print("# ogd_pull missing", file=sys.stderr)
        return -1
    r = subprocess.run(
        [
            child_python(),
            str(OGD_PULL),
            "--prefix",
            JOURNAL_REL.as_posix(),
        ],
        cwd=str(REPO),
        capture_output=True,
        text=True,
        timeout=180,
    )
    if r.stdout:
        print(r.stdout, end="", file=sys.stderr)
    if r.stderr:
        print(r.stderr, end="", file=sys.stderr)
    return r.returncode


def read_recent_journals(days: int = JOURNAL_DAYS) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    base = journal_dir()
    if not base.is_dir():
        print(f"# 日誌のフォルダが無い: {base}（JARVIS_OBSIDIAN_VAULT で指定できる）", file=sys.stderr)
        return out
    for i in range(days):
        d = (today_jst() - timedelta(days=i)).strftime("%Y-%m-%d")
        # monthly folders: ★Journal/YYYY-MM/YYYY-MM-DD.md (flat fallback)
        path = base / d[:7] / f"{d}.md"
        if not path.is_file():
            path = base / f"{d}.md"
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        out.append({"date": d, "path": str(path), "text": text[:4000]})
    return out


def _extract_user_text(obj: dict[str, Any]) -> str:
    if obj.get("role") != "user":
        return ""
    msg = obj.get("message") or {}
    content = msg.get("content") if isinstance(msg, dict) else None
    chunks: list[str] = []
    if isinstance(content, list):
        for part in content:
            if isinstance(part, dict) and part.get("type") == "text":
                t = str(part.get("text") or "")
                # strip timestamp / user_query wrappers lightly
                t = re.sub(r"<timestamp>[\s\S]*?</timestamp>\s*", "", t)
                t = re.sub(r"</?user_query>", "", t)
                chunks.append(t.strip())
    elif isinstance(content, str):
        chunks.append(content.strip())
    return "\n".join(c for c in chunks if c)


def read_recent_user_chats(
    hours: int = TRANSCRIPT_HOURS, budget: int = CHAT_CHAR_BUDGET
) -> tuple[str, list[str]]:
    """Returns (blob, list of transcript paths used)."""
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
    files: list[Path] = []
    for root in transcript_roots():
        if not root.is_dir():
            continue
        for p in root.rglob("*.jsonl"):
            if "subagents" in p.parts:
                continue
            try:
                mtime = datetime.fromtimestamp(p.stat().st_mtime, tz=timezone.utc)
            except OSError:
                continue
            if mtime >= cutoff:
                files.append(p)
    files.sort(key=lambda p: p.stat().st_mtime, reverse=True)

    parts: list[str] = []
    used: list[str] = []
    total = 0
    for path in files[:40]:
        used.append(str(path))
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        # prefer last user turns
        user_bits: list[str] = []
        for line in lines[-80:]:
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            ut = _extract_user_text(obj)
            if ut:
                user_bits.append(ut[:800])
        if not user_bits:
            continue
        block = f"[chat {path.stem[:8]}]\n" + "\n---\n".join(user_bits[-6:])
        if total + len(block) > budget:
            remain = budget - total
            if remain > 200:
                parts.append(block[:remain])
            break
        parts.append(block)
        total += len(block)
    return "\n\n".join(parts), used


def journal_blob(journals: list[dict[str, str]]) -> str:
    parts = []
    total = 0
    for j in journals:
        block = f"[journal {j['date']}]\n{j['text']}"
        if total + len(block) > JOURNAL_CHAR_BUDGET:
            parts.append(block[: max(0, JOURNAL_CHAR_BUDGET - total)])
            break
        parts.append(block)
        total += len(block)
    return "\n\n".join(parts)


def fetch_pending_other(sb: Any) -> list[dict[str, Any]]:
    import time

    last_err: Exception | None = None
    for attempt in range(3):
        try:
            r = (
                sb.table("triage_items")
                .select(
                    "id,lane,kind,status,partner,subject,summary,priority,from_email,"
                    "original_body,payload"
                )
                .eq("status", "pending")
                .neq("lane", "partner")
                .neq("kind", "activity")
                .order("received_at", desc=True)
                .limit(80)
                .execute()
            )
            return list(r.data or [])
        except Exception as e:
            last_err = e
            msg = str(e)
            # Mac 時計ずれで JWT iat が未来扱いになることがある
            if "future" in msg.lower() or "PGRST303" in msg:
                time.sleep(1.5 * (attempt + 1))
                continue
            raise
    print(f"# fetch_pending_other failed: {last_err}", file=sys.stderr)
    return []


def rule_extract_themes(blob: str) -> list[dict[str, Any]]:
    themes: list[dict[str, Any]] = []
    low = blob.lower()
    for tid, label, kws in rule_themes():
        hits = [k for k in kws if k.lower() in low or k in blob]
        if len(hits) >= 2 or (len(hits) == 1 and hits[0] in ("CCNet", "クラシフト", "KURASHIFT")):
            themes.append(
                {
                    "id": tid,
                    "label": label,
                    "why": f"キーワード: {', '.join(hits[:5])}",
                    "keywords": hits[:8],
                }
            )
    return themes[:6]


def gemini_extract(journal: str, chat: str, catalog: list[dict[str, Any]]) -> dict[str, Any] | None:
    # 2026-11-13: 従量課金の Gemini API はやめ、Mac の定額AI（GenCode → Codex → Cursor → Claude）で作る。
    prompt = f"""あなたは秘書 Jarvis です。ユーザーの日誌と直近チャットから「いま考えていること」を抽出し、
未読メール一覧のうち要確認に上げるべきものを選んでください。

【Journal】
{journal[:JOURNAL_CHAR_BUDGET]}

【Chat user turns】
{chat[:CHAT_CHAR_BUDGET]}

【pending triage 候補】
{json.dumps(catalog, ensure_ascii=False)}

次の JSON のみ（Markdown不可）:
{{
  "themes": [
    {{"id": "snake_id", "label": "短い題", "why": "なぜ今関心か", "keywords": ["語1","語2"]}}
  ],
  "promote_candidates": [
    {{"triage_id": "入力にあるid", "reason": "なぜ昇格か"}}
  ],
  "digest_notes": ["ホーム向け1行メモ"]
}}

ルール:
- themes は最大6。promote_candidates は最大{PROMOTE_MAX}。無理に埋めない。
- triage_id は入力の id のみ。捏造禁止。
- 大きな方針転換ではなく、詰まっている手続き・次の一手に近いものを優先。
"""

    import jarvis_flat_ai as flat  # noqa: PLC0415

    try:
        obj, res = flat.generate_json(prompt)
    except Exception as e:
        print(f"# intent flat_ai: {e}", file=sys.stderr)
        return None
    if isinstance(obj, dict):
        obj["_via"] = f"flat:{res.provider}"
        return obj
    return None


def score_item_against_themes(it: dict[str, Any], themes: list[dict[str, Any]]) -> tuple[float, str]:
    blob = " ".join(
        [
            str(it.get("subject") or ""),
            str(it.get("summary") or ""),
            str(it.get("from_email") or ""),
            str(it.get("partner") or ""),
            str(it.get("original_body") or "")[:500],
        ]
    )
    # ノイズになりやすい単独語は、もう1語と組にならない限り加点しない
    weak = {"カード", "olive", "ai", "cursor", "jarvis", "pp"}
    best = 0.0
    reason = ""
    for th in themes:
        kws = [str(k) for k in (th.get("keywords") or []) if k]
        hits = [k for k in kws if k and k in blob]
        if not hits:
            continue
        strong = [h for h in hits if h.lower() not in weak]
        if not strong and len(hits) < 2:
            continue
        sc = float(len(strong) * 2 + max(0, len(hits) - len(strong)))
        if (it.get("kind") or "") == "skim":
            sc += 1.0
        # 既に high の mail は二重注釈を避ける
        if (it.get("kind") or "mail") == "mail" and (it.get("priority") or "") == "high":
            payload = it.get("payload") if isinstance(it.get("payload"), dict) else {}
            if payload.get("intent_promoted_at"):
                continue
            sc -= 0.5
        if sc > best:
            best = sc
            reason = f"{th.get('label')}: {', '.join((strong or hits)[:4])}"
    return best, reason


def match_promotes(
    items: list[dict[str, Any]],
    themes: list[dict[str, Any]],
    llm_promotes: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    ids = {str(it.get("id")) for it in items}
    by_id = {str(it.get("id")): it for it in items}
    out: list[dict[str, Any]] = []
    seen: set[str] = set()

    for p in llm_promotes or []:
        if not isinstance(p, dict):
            continue
        tid = str(p.get("triage_id") or "")
        if tid not in ids or tid in seen:
            continue
        it = by_id[tid]
        payload = it.get("payload") if isinstance(it.get("payload"), dict) else {}
        if payload.get("intent_promoted_at"):
            continue
        seen.add(tid)
        out.append(
            {
                "triage_id": tid,
                "reason": str(p.get("reason") or "関心と一致")[:200],
                "kind": it.get("kind"),
            }
        )
        if len(out) >= PROMOTE_MAX:
            return out

    scored: list[tuple[float, str, str, int]] = []
    for it in items:
        tid = str(it.get("id") or "")
        if not tid or tid in seen:
            continue
        sc, reason = score_item_against_themes(it, themes)
        kind = it.get("kind") or "mail"
        # skim は 1.5、既存 mail はより厳しめ
        need = 1.5 if kind == "skim" else 2.5
        if sc >= need:
            skim_boost = 0 if kind == "skim" else 1
            scored.append((sc, tid, reason, skim_boost))
    scored.sort(key=lambda x: (x[3], -x[0]))
    for sc, tid, reason, _ in scored:
        if len(out) >= PROMOTE_MAX:
            break
        seen.add(tid)
        out.append(
            {
                "triage_id": tid,
                "reason": reason[:200],
                "kind": by_id[tid].get("kind"),
            }
        )
    return out


def apply_promotes(
    sb: Any,
    items: list[dict[str, Any]],
    promotes: list[dict[str, Any]],
    *,
    dry_run: bool,
) -> list[dict[str, Any]]:
    by_id = {str(it.get("id")): it for it in items}
    applied: list[dict[str, Any]] = []
    now = datetime.now(timezone.utc).isoformat()
    for p in promotes[:PROMOTE_MAX]:
        tid = p["triage_id"]
        it = by_id.get(tid)
        if not it:
            continue
        kind = it.get("kind") or "mail"
        payload = it.get("payload") if isinstance(it.get("payload"), dict) else {}
        payload = {
            **payload,
            "intent_promoted_at": now,
            "intent_reason": p.get("reason"),
        }
        summary = str(it.get("summary") or "")
        note = f"【関心】{p.get('reason')}"
        if note not in summary:
            summary = f"{note} / {summary}".strip(" /")[:500]

        if kind == "skim":
            update = {
                "kind": "mail",
                "priority": "high",
                "summary": summary,
                "payload": payload,
                "updated_at": now_iso(),
            }
            action = "skim_to_mail"
        else:
            update = {
                "priority": "high",
                "summary": summary,
                "payload": payload,
                "updated_at": now_iso(),
            }
            action = "annotate_mail"

        applied.append(
            {
                "triage_id": tid,
                "subject": it.get("subject"),
                "action": action,
                "reason": p.get("reason"),
            }
        )
        if dry_run:
            print(f"# dry-run promote {action} id={tid} {it.get('subject')}", file=sys.stderr)
            continue
        sb.table("triage_items").update(update).eq("id", tid).execute()
        print(f"📎 intent_promote: {action} id={tid}", file=sys.stderr)
    return applied


def push_intent_digest(sb: Any, digest: dict[str, Any]) -> None:
    meta = now_iso()
    sb.table("sync_meta").upsert(
        {
            "key": "intent_digest",
            "value": json.dumps(digest, ensure_ascii=False),
            "updated_at": meta,
        },
        on_conflict="key",
    ).execute()


def build_digest(
    *,
    themes: list[dict[str, Any]],
    notes: list[str],
    applied: list[dict[str, Any]],
    via: str,
    journal_dates: list[str],
) -> dict[str, Any]:
    return {
        "generated_at": now_iso(),
        "via": via,
        "journal_dates": journal_dates,
        "themes": themes,
        "digest_notes": notes[:5],
        "promoted": applied,
        "load_note": "朝1回＋手動。常時監視なし。昇格最大3件。",
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Journal/Chat → 要確認アップデート")
    ap.add_argument("--dry-run", action="store_true", help="Supabase へ書かない")
    ap.add_argument("--push", action="store_true", help="昇格＋sync_meta 反映（本番）")
    ap.add_argument("--pull-journal", action="store_true", help="先に OGD Journal pull")
    ap.add_argument("--no-llm", action="store_true", help="AI を使わず規則だけで抽出")
    ap.add_argument("--skip-promote", action="store_true", help="抽出のみ（昇格しない）")
    ap.add_argument("--check", action="store_true", help="設定と置き場の確認だけ（通信・書き込みなし）")
    args = ap.parse_args(argv)

    if args.check:
        return check()
    if args.push and not args.dry_run:
        missing = missing_supabase_envs()
        if missing:
            print(missing_supabase_message(missing), file=sys.stderr)
            return 2

    if args.pull_journal:
        maybe_pull_journal()

    journals = read_recent_journals()
    jblob = journal_blob(journals)
    cblob, chat_paths = read_recent_user_chats()
    print(
        f"# journals={len(journals)} chat_files={len(chat_paths)} "
        f"j_chars={len(jblob)} c_chars={len(cblob)}",
        file=sys.stderr,
    )

    do_write = bool(args.push) and not args.dry_run
    sb = None
    items: list[dict[str, Any]] = []
    if do_write or args.push or args.dry_run:
        try:
            sb = sb_client()
            items = fetch_pending_other(sb)
        except SystemExit:
            if args.push and not args.dry_run:
                raise
            print(f"# メールの照合を飛ばします。{missing_supabase_message(missing_supabase_envs())}", file=sys.stderr)
        except Exception as e:
            if args.push and not args.dry_run:
                raise
            print(f"# supabase fetch skip: {e}", file=sys.stderr)

    catalog = [
        {
            "id": it.get("id"),
            "kind": it.get("kind"),
            "subject": it.get("subject"),
            "from": it.get("from_email") or it.get("partner"),
            "summary": (it.get("summary") or "")[:120],
        }
        for it in items[:50]
    ]

    via = "rule"
    themes: list[dict[str, Any]] = []
    llm_promotes: list[dict[str, Any]] = []
    notes: list[str] = []

    if not args.no_llm:
        obj = gemini_extract(jblob, cblob, catalog)
        if obj:
            via = str(obj.get("_via") or "gemini")
            themes = [t for t in (obj.get("themes") or []) if isinstance(t, dict)][:6]
            llm_promotes = [
                p for p in (obj.get("promote_candidates") or []) if isinstance(p, dict)
            ]
            notes = [str(x) for x in (obj.get("digest_notes") or []) if str(x).strip()][
                :5
            ]

    if not themes:
        themes = rule_extract_themes(jblob + "\n" + cblob)
        via = "rule" if via == "rule" else via + "+rule_themes"

    if not notes and themes:
        notes = [f"いまの関心: {', '.join(t.get('label') or t.get('id') for t in themes[:3])}"]

    promotes = match_promotes(items, themes, llm_promotes) if items else []
    applied: list[dict[str, Any]] = []
    if not args.skip_promote and promotes and sb is not None:
        applied = apply_promotes(sb, items, promotes, dry_run=args.dry_run or not args.push)

    digest = build_digest(
        themes=themes,
        notes=notes,
        applied=applied if applied else [
            {"triage_id": p["triage_id"], "reason": p.get("reason"), "action": "candidate"}
            for p in promotes
        ],
        via=via,
        journal_dates=[j["date"] for j in journals],
    )

    write_json(state_dir() / "intent_digest.json", digest)

    if args.push and not args.dry_run and sb is not None:
        push_intent_digest(sb, digest)
        # 要確認件数が変わったので digest 再生成（軽量）
        try:
            from jarvis_other_mail_digest import build_and_maybe_push

            build_and_maybe_push(do_push=True, use_llm=False, reclassify=False)
        except Exception as e:
            print(f"# other_mail_digest refresh skipped: {e}", file=sys.stderr)

        st = load_state()
        st.update(
            {
                "last_run_at": now_iso(),
                "last_journal_dates": digest["journal_dates"],
                "last_chat_files": chat_paths[:20],
                "last_promoted": [a.get("triage_id") for a in applied],
            }
        )
        save_state(st)
        print(
            f"# intent_digest pushed themes={len(themes)} promoted={len(applied)} via={via}",
            file=sys.stderr,
        )

    print(json.dumps(digest, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
