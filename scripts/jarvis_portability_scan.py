#!/usr/bin/env python3
"""「人に渡せる作り」KPI（アイテム455）: 個人の値の直書きと、渡す手順の整い具合を数える（読むだけ・AI を呼ばない）。

  python3 scripts/jarvis_portability_scan.py                 # 表示だけ（Mac なら私的リポ・ボットの分も数える）
  python3 scripts/jarvis_portability_scan.py --push          # metrics / sync_meta へ写す（朝の Mac 更新で毎日）
  python3 scripts/jarvis_portability_scan.py --weekly        # 週の報告ファイル＋悪化した時だけ Slack
  python3 scripts/jarvis_portability_scan.py --public-only --brief          # GHA 用（件数だけ1行）
  python3 scripts/jarvis_portability_scan.py --public-only --diff-against ../base   # PR で増えた分の警告

指標（まとめの点 = 0.4×B + 0.3×C + 0.3×D。A は件数でそのまま見る）:
  A 個人の値の直書き件数（コード。行×種類で数える）… 少ないほど良い
  B 直書きゼロのコードファイルの割合
  C 設定の一覧化率: コードが読む「個人の値の変数」のうち、見本ファイル（config/personal.example.env か
    .env.jarvis_private.example）に名前が載っている割合
  E 渡せる項目の数（アイテム523。点には混ぜない）: config/portability_items.yaml の「一式」ごとに A 判定
    （直書き0・読む変数が一覧に載る・渡す2節あり・ファイルが全部在る）を出し、「渡せる件数／全項目」を週ごとに追う
  D 渡す手順の整い率: 社員（CLAUDE.md）・スキル（SKILL.md）・アプリ（README.md）のうち、
    「人に渡す時に変える所」と「入れる物の一覧」の節を両方持つ割合

【最重要の安全線】
  - 個人の値の一覧（照合パターン）は公開リポに置かない。読む先: .env.jarvis_private（名前・メール・住所・各種 ID の変数）、
    ~/git-repos-private/project-GE-private/config/portability_patterns.private.json、
    環境変数 JARVIS_PORTABILITY_PATTERNS_FILE / JARVIS_PORTABILITY_PATTERNS_JSON（GHA は secrets）。
    このファイルに入れるのは「形（メール・/Users/・Slack ID など）」だけで、個人の値は一つも書かない。
  - 出力・ログ・Supabase に出すのは「件数・ファイルのパス・種類」だけ。当たった値そのものは出さない。
    私的リポ・ボットのファイルは領域名（先頭の場所）までで、個別のパスは出さない。
  - 届かない場所は数えず「未計測」と出す（0 と偽らない）。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

JST = timezone(timedelta(hours=9))
REPO = Path(__file__).resolve().parents[1]
HOME = Path.home()
PRIVATE_REPO = HOME / "git-repos-private" / "project-GE-private"
PRIVATE_PATTERNS = PRIVATE_REPO / "config" / "portability_patterns.private.json"
BOTS_DIR = HOME / ".orca" / "bots"
STATE_DIR = HOME / ".jarvis_portability"  # 履歴・週の報告の置き場（リポの外）
SYNC_KEY = "kpi_portability"
ITEMS_CONFIG = REPO / "config" / "portability_items.yaml"
METRIC = "kpi_portability_score"

CODE_EXT = {".py", ".ts", ".tsx", ".js", ".mjs", ".cjs", ".sh", ".bash", ".zsh", ".yml", ".yaml", ".plist"}
SKIP_PARTS = {"node_modules", "archive", ".git", "tests", "__tests__", "fixtures", "dist", ".next", "venv", ".venv"}
SKIP_NAME = re.compile(r"(\.example\b|\.sample\b|\.test\.|\.spec\.|package-lock|\.min\.|_test\.py$|^test_)")

KIND_LABEL = {
    "home_path": "ホームの絶対パス",
    "email": "メールアドレス",
    "phone": "電話番号",
    "slack_id": "Slack の ID",
    "supabase": "Supabase の ref・URL",
    "google_id": "Drive/Sheets の ID",
    "person_name": "本人・家族・会社の名前",
    "address": "住所",
    "member_no": "会員番号",
    "personal_misc": "その他の個人の値",
}

# ---- 形のパターン（個人の値は書かない。形だけ） ----
PLACEHOLDER_HOME = re.compile(r"^(shared|you|your|user|username|name|me|xxx+|runner|someone|example|<.*|\$.*|\{.*)$", re.I)
HOME_RE = re.compile(r"/Users/([A-Za-z0-9._-]+)")
EMAIL_RE = re.compile(r"(?<![\w.%+-])([A-Za-z0-9._%+-]+)@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,})\b")
EMAIL_BAD_TLD = {"png", "jpg", "jpeg", "gif", "webp", "svg", "js", "ts", "css", "json", "md", "py", "html", "mjs", "ico", "mp4"}
EMAIL_PLACEHOLDER = re.compile(r"(example\.|noreply|no-reply|localhost|\.invalid$|users\.noreply\.github\.com)", re.I)
PHONE_RE = re.compile(r"(?<![\d\-])(0\d{1,4}-\d{1,4}-\d{4}|0[789]0\d{8})(?![\d\-])")
SLACK_ID_RE = re.compile(r"\b[UWCT][A-Z0-9]{8,10}\b")
SLACK_CTX = re.compile(r"slack|channel|チャンネル", re.I)
SUPABASE_RE = re.compile(r"\b[a-z]{20}\.supabase\.(?:co|com)\b|supabase\.com/dashboard/project/[a-z]{20}")
GOOGLE_URL_RE = re.compile(r"(?:/d/|/folders/|[?&]id=)[A-Za-z0-9_-]{25,}")
GOOGLE_ID_RE = re.compile(r"[\"'][A-Za-z0-9_-]{33,44}[\"']")
GOOGLE_CTX = re.compile(r"drive|sheet|folder|spreadsheet|docs?\b|gdrive|フォルダ|シート", re.I)

# 個人の値を読む変数の名前（C の分母）
PERSONAL_ENV_NAME = re.compile(
    r"(^(PERSONAL|COMPANY|OWNER|HOME|FAMILY|SPOUSE|REPRESENTATIVE|EMPLOYER|KAMIOOYA_MEMBER)_"
    r"|_EMAIL$|_MAIL_(TO|FROM)$|_EMAIL_(TO|FROM)$|_PHONE$|_ADDRESS$|MEMBER_ID$"
    r"|^SLACK_.*(USER|CHANNEL|MEMBER|DM)[A-Z_]*$|_(FOLDER|SHEET|SPREADSHEET|DRIVE|DOC)_?ID$"
    r"|^(JARVIS_)?SUPABASE_(URL|PROJECT_REF)$|_USER_ID$|_LOGIN_ID$)"
)
NOT_PERSONAL_ENV = re.compile(r"(PASSWORD|TOKEN|SECRET|KEY|WEBHOOK|COOKIE|PIN$)")
ENV_READ_RE = re.compile(
    r"""(?:os\.environ\.get|os\.getenv|os\.environ\[|environ\.get|personal_value)\(?\s*["']([A-Z][A-Z0-9_]{2,})["']"""
    r"""|process\.env\.([A-Z][A-Z0-9_]{2,})|process\.env\[\s*["']([A-Z][A-Z0-9_]{2,})["']"""
)

HAND_OVER_HEADS = ("人に渡す時に変える所", "人に渡す時に変える")
INSTALL_HEADS = ("入れる物の一覧", "入れる物")


# ---------------------------------------------------------------- 個人の値の一覧（私的側）
def _env_file() -> Path | None:
    for p in (os.environ.get("JARVIS_ENV_FILE"), str(HOME / "git-repos" / ".env.jarvis_private"), str(REPO / ".env.jarvis_private")):
        if p and Path(p).is_file():
            return Path(p)
    return None


def _env_kind(key: str) -> str | None:
    k = key.upper()
    if re.search(r"PASSWORD|TOKEN|SECRET|API_?KEY|COOKIE|WEBHOOK|PIN$|PASS$", k):
        return None
    if re.search(r"EMAIL|MAIL_ADDR", k):
        return "email"
    if re.search(r"PHONE|TEL$", k):
        return "phone"
    if re.search(r"MEMBER", k):
        return "member_no"
    if re.search(r"SLACK", k) and re.search(r"(_ID|CHANNEL|USER)", k):
        return "slack_id"
    if re.search(r"SUPABASE", k) and re.search(r"(URL|REF)", k):
        return "supabase"
    if re.search(r"(FOLDER|SHEET|SPREADSHEET|DRIVE|DOC)_?ID", k):
        return "google_id"
    if re.search(r"ADDRESS|POSTAL|STREET|BANTI", k):
        return "address"
    if re.search(r"NAME|KANA|REPRESENTATIVE", k):
        # 銀行・販売店・貸主など「相手先の名前」は個人の値ではないので除く（本人・家族・自社の名前だけ）
        if re.search(r"BANK|LENDER|DEALER|MODEL|PRUDENTIAL|ZURICH|EMPLOYER_(ORG|DEPARTMENT|SECTION|TEAM|DIVISION)", k):
            return None
        if re.search(r"PERSONAL|REPRESENTATIVE|CONTACT|SHAREHOLDER|COMPANY_NAME|SPOUSE|FAMILY|MADOKA|CHILD", k):
            return "person_name"
        return None
    if re.search(r"CORPORATE_NUMBER|INVOICE_NUMBER|ACCOUNT_NAME", k):
        return "personal_misc"
    return None


def _literal_variants(kind: str, value: str) -> set[str]:
    v = value.strip().strip("'\"")
    out: set[str] = set()
    if not v:
        return out
    if kind == "supabase":
        m = re.search(r"([a-z]{20})\.supabase", v)
        if m:
            out.add(m.group(1))
        return out
    if kind in ("person_name", "address"):
        out.add(v)
        out.add(re.sub(r"\s+", "", v))
        if kind == "person_name":
            out.update(t for t in re.split(r"[\s　]+", v) if len(t) >= 2)
        return {x for x in out if len(x) >= (2 if kind == "person_name" else 6)}
    if kind == "member_no":
        return {v} if len(v) >= 4 else set()
    return {v} if len(v) >= 5 else set()


def load_literals() -> tuple[dict[str, set[str]], dict[str, Any]]:
    """個人の値（照合用）を集める。値は返すが、呼び出し側はどこにも出さない。"""
    lit: dict[str, set[str]] = defaultdict(set)
    src: dict[str, Any] = {"env_file": False, "private_json": False, "env_json": False, "literal_count": 0}
    ef = _env_file()
    if ef:
        src["env_file"] = True
        for line in ef.read_text(encoding="utf-8", errors="replace").splitlines():
            m = re.match(r"\s*(?:export\s+)?([A-Z][A-Z0-9_]*)=(.*)$", line)
            if not m:
                continue
            kind = _env_kind(m.group(1))
            if kind:
                lit[kind].update(_literal_variants(kind, m.group(2)))
    paths = [os.environ.get("JARVIS_PORTABILITY_PATTERNS_FILE"), str(PRIVATE_PATTERNS)]
    for p in paths:
        if p and Path(p).is_file():
            src["private_json"] = True
            _merge_json(lit, Path(p).read_text(encoding="utf-8"))
            break
    raw = os.environ.get("JARVIS_PORTABILITY_PATTERNS_JSON")
    if raw:
        src["env_json"] = True
        _merge_json(lit, raw)
    # 家のユーザー名はホームのパスから（個人の値は /Users/<名前> の正規表現でも拾う）
    src["literal_count"] = sum(len(v) for v in lit.values())
    return dict(lit), src


def _merge_json(lit: dict[str, set[str]], raw: str) -> None:
    try:
        d = json.loads(raw)
    except ValueError:
        return
    for kind, vals in ((d.get("literals") if isinstance(d, dict) else None) or {}).items():
        if kind in KIND_LABEL and isinstance(vals, list):
            for v in vals:
                if isinstance(v, str):
                    lit[kind].update(_literal_variants(kind, v) or ({v} if len(v) >= 2 else set()))


def compile_literals(lit: dict[str, set[str]]) -> dict[str, re.Pattern[str]]:
    out: dict[str, re.Pattern[str]] = {}
    for kind, vals in lit.items():
        vals = {v for v in vals if v}
        if not vals:
            continue
        parts = []
        for v in sorted(vals, key=len, reverse=True):
            e = re.escape(v)
            if re.match(r"[A-Za-z0-9]", v):
                e = rf"(?<![A-Za-z0-9]){e}(?![A-Za-z0-9])"
            parts.append(e)
        out[kind] = re.compile("|".join(parts), re.I)
    return out


# ---------------------------------------------------------------- 1行を調べる
def line_kinds(line: str, lit_re: dict[str, re.Pattern[str]], allow_domains: set[str]) -> set[str]:
    kinds: set[str] = set()
    if "/Users/" in line:
        for m in HOME_RE.finditer(line):
            if not PLACEHOLDER_HOME.match(m.group(1)):
                kinds.add("home_path")
                break
    if "@" in line:
        for m in EMAIL_RE.finditer(line):
            dom = m.group(2).lower()
            if dom.rsplit(".", 1)[-1] in EMAIL_BAD_TLD or EMAIL_PLACEHOLDER.search(m.group(0)) or dom in allow_domains:
                continue
            kinds.add("email")
            break
    if PHONE_RE.search(line):
        kinds.add("phone")
    if SLACK_CTX.search(line):
        for m in SLACK_ID_RE.finditer(line):
            s = m.group(0)
            if re.search(r"\d", s) and re.search(r"[A-Z]", s):
                kinds.add("slack_id")
                break
    if "supabase" in line and SUPABASE_RE.search(line):
        kinds.add("supabase")
    if GOOGLE_URL_RE.search(line):
        kinds.add("google_id")
    elif GOOGLE_CTX.search(line):
        for m in GOOGLE_ID_RE.finditer(line):
            s = m.group(0)[1:-1]
            if re.search(r"\d", s) and re.search(r"[A-Za-z]", s) and not s.isupper():
                kinds.add("google_id")
                break
    for kind, rx in lit_re.items():
        if kind not in kinds and rx.search(line):
            kinds.add(kind)
    return kinds


def allow_domains(root: Path) -> set[str]:
    p = root / "config" / "public_guard_allow.txt"
    out: set[str] = set()
    if p.is_file():
        for ln in p.read_text(encoding="utf-8").splitlines():
            ln = ln.strip().lower()
            if ln and not ln.startswith("#"):
                out.add(ln.split("@")[-1])
    return out


# ---------------------------------------------------------------- ファイルの列挙
def is_code(rel: str) -> bool:
    p = Path(rel)
    if p.suffix.lower() not in CODE_EXT:
        return False
    if SKIP_PARTS & set(p.parts):
        return False
    return not SKIP_NAME.search(p.name)


def tracked_files(root: Path) -> list[str]:
    try:
        out = subprocess.run(["git", "-C", str(root), "ls-files", "-z"], capture_output=True, timeout=60, check=True).stdout
        return [x for x in out.decode("utf-8", "replace").split("\0") if x]
    except (OSError, subprocess.SubprocessError):
        return [str(p.relative_to(root)) for p in root.rglob("*") if p.is_file() and ".git" not in p.parts]


def area_of(rel: str) -> str:
    """場所（室・アプリ）。docs の室は NNN_室名、アプリは apps/<名>、それ以外は先頭の場所。"""
    parts = Path(rel).parts
    if len(parts) >= 3 and parts[0] == "docs" and parts[1] == "AIエージェントチーム":
        return f"室:{parts[2]}" if re.match(r"\d{3}_", parts[2]) else "docs/AIエージェントチーム"
    if len(parts) >= 2 and parts[0] == "apps":
        return f"アプリ:{parts[1]}"
    if len(parts) >= 3 and parts[0] == "215_kamiooya":
        return "215_kamiooya"
    return parts[0] if len(parts) > 1 else "(ルート)"


def read_lines(path: Path) -> list[str]:
    try:
        if path.stat().st_size > 2_000_000:
            return []
        return path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []


def scan_files(root: Path, rels: Iterable[str], lit_re: dict[str, re.Pattern[str]], allow: set[str]) -> dict[str, dict[str, int]]:
    """rel → {種類: 行数}。直書きゼロのファイルも {} で入れる。"""
    res: dict[str, dict[str, int]] = {}
    for rel in rels:
        c: Counter[str] = Counter()
        for ln in read_lines(root / rel):
            if len(ln) > 2000:
                continue
            for k in line_kinds(ln, lit_re, allow):
                c[k] += 1
        res[rel] = dict(c)
    return res


# ---------------------------------------------------------------- C: 設定の一覧化率
def env_reads(root: Path, rels: Iterable[str]) -> set[str]:
    names: set[str] = set()
    for rel in rels:
        if Path(rel).suffix not in {".py", ".ts", ".tsx", ".js", ".mjs"}:
            continue
        txt = "\n".join(read_lines(root / rel))
        for m in ENV_READ_RE.finditer(txt):
            n = next(g for g in m.groups() if g)
            if PERSONAL_ENV_NAME.search(n) and not NOT_PERSONAL_ENV.search(n):
                names.add(n)
    return names


def listed_env_names(root: Path) -> set[str]:
    names: set[str] = set()
    for rel in ("config/personal.example.env", ".env.jarvis_private.example", ".env.example"):
        for ln in read_lines(root / rel):
            m = re.match(r"\s*#?\s*(?:export\s+)?([A-Z][A-Z0-9_]+)\s*=", ln)
            if m:
                names.add(m.group(1))
    return names


# ---------------------------------------------------------------- D: 渡す手順の整い率
def _has(text: str, heads: tuple[str, ...]) -> bool:
    return any(re.search(rf"^#{{1,6}}\s*.*{re.escape(h)}", text, re.M) for h in heads)


def handover_unit(path: Path, kind: str, name: str) -> dict[str, Any]:
    text = "\n".join(read_lines(path)) if path.is_file() else ""
    return {"kind": kind, "name": name, "has_file": path.is_file(), "change": _has(text, HAND_OVER_HEADS), "install": _has(text, INSTALL_HEADS)}


def handover_units(root: Path, rels: list[str]) -> list[dict[str, Any]]:
    units = []
    for rel in rels:
        p = Path(rel)
        if p.name == "CLAUDE.md" and rel.startswith("docs/AIエージェントチーム/") and re.match(r"\d{3}_", p.parent.name):
            units.append(handover_unit(root / rel, "社員", p.parent.name))
        elif p.name == "SKILL.md" and rel.startswith(".agents/skills/"):
            units.append(handover_unit(root / rel, "スキル", p.parent.name))
    for app in sorted((root / "apps").glob("*")) if (root / "apps").is_dir() else []:
        if app.is_dir():
            units.append(handover_unit(app / "README.md", "アプリ", app.name))
    return units


# ---------------------------------------------------------------- E: 項目ごとの A 判定（アイテム523）
def load_items(root: Path) -> list[dict[str, Any]]:
    p = root / "config" / "portability_items.yaml"
    if not p.is_file():
        return []
    try:
        import yaml  # type: ignore

        d = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except Exception:
        return []
    return [i for i in (d.get("items") or []) if isinstance(i, dict) and i.get("id")]


def judge_items(root: Path, lit_re: dict[str, re.Pattern[str]], allow: set[str], listed: set[str]) -> list[dict[str, Any]]:
    """項目ごとに A（渡せる）か B（少し直せば）か。出すのは件数と理由の種類だけ（値・行は出さない）。"""
    out: list[dict[str, Any]] = []
    for it in load_items(root):
        files = [str(x) for x in it.get("files") or []]
        docs = [str(x) for x in it.get("docs") or []]
        absent = [f for f in files + docs if not (root / f).is_file()]
        hard = sum(sum(c.values()) for c in scan_files(root, [f for f in files if (root / f).is_file()], lit_re, allow).values())
        used = env_reads(root, [f for f in files if (root / f).is_file()])
        env_missing = sorted(used - listed)
        d_ok = any(
            (u := handover_unit(root / d, "項目", d))["change"] and u["install"] for d in docs if (root / d).is_file()
        )
        reasons = []
        if absent:
            reasons.append(f"ファイルが無い {len(absent)}")
        if hard:
            reasons.append(f"直書き {hard}件")
        if env_missing:
            reasons.append(f"一覧に無い変数 {len(env_missing)}")
        if not d_ok:
            reasons.append("渡す2節なし")
        # リポの外（ボットの SKILL.md）。ある所だけ見る。A 判定には入れない
        ext_names = [str(x) for x in it.get("external_docs") or []]
        ext_pending = 0
        ext_measured = False
        for n in ext_names:
            for sk in sorted(BOTS_DIR.glob(f"*/skills/{n}/SKILL.md")) if BOTS_DIR.is_dir() else []:
                ext_measured = True
                u = handover_unit(sk, "スキル(ボット)", n)
                if not (u["change"] and u["install"]):
                    ext_pending += 1
        out.append({
            "id": it["id"], "name": it.get("name", it["id"]), "grade": "A" if not reasons else "B",
            "hardcoded": hard, "env_missing": env_missing, "handover_ok": d_ok, "reasons": reasons,
            "external_pending": ext_pending if ext_measured else None,
        })
    return out


# ---------------------------------------------------------------- 全体
def collect(root: Path, public_only: bool = False) -> dict[str, Any]:
    now = datetime.now(JST)
    lit, srcinfo = load_literals()
    lit_re = compile_literals(lit)
    allow = allow_domains(root)
    rels_all = tracked_files(root)
    pub_rels = [r for r in rels_all if is_code(r)]
    pub = scan_files(root, pub_rels, lit_re, allow)

    scopes: dict[str, dict[str, Any]] = {"public": {"measured": True, "files": len(pub)}}
    unmeasured: list[str] = []
    extra: dict[str, dict[str, dict[str, int]]] = {}  # 領域 → rel → kinds（個別のパスは出さない）
    extra_roots: dict[str, Path] = {}
    if not public_only:
        if PRIVATE_REPO.is_dir():
            extra_roots["private"] = PRIVATE_REPO
        else:
            unmeasured.append("private（~/git-repos-private が届かない）")
        bot_dirs = [p for p in sorted(BOTS_DIR.glob("*")) if p.is_dir()] if BOTS_DIR.is_dir() else []
        if not bot_dirs:
            unmeasured.append("bots（~/.orca/bots が届かない）")
    for name, r in extra_roots.items():
        rels = [x for x in tracked_files(r) if is_code(x)]
        extra[name] = scan_files(r, rels, lit_re, allow)
        scopes[name] = {"measured": True, "files": len(rels)}
    if not public_only and BOTS_DIR.is_dir():
        bots: dict[str, dict[str, int]] = {}
        n = 0
        for b in sorted(BOTS_DIR.glob("*")):
            for sub in ("skills", "scripts"):
                d = b / sub
                if not d.is_dir():
                    continue
                for f in d.rglob("*"):
                    if f.is_file():
                        rel = str(f.relative_to(b))
                        if is_code(rel) or f.name == "SKILL.md":
                            if f.name == "SKILL.md":
                                continue
                            bots[f"{b.name}/{rel}"] = scan_files(b, [rel], lit_re, allow)[rel]
                            n += 1
        extra["bots"] = bots
        scopes["bots"] = {"measured": True, "files": n}

    # 件数・種類・場所
    by_kind: Counter[str] = Counter()
    by_area: Counter[str] = Counter()
    file_rows: list[dict[str, Any]] = []
    total_files = 0
    clean_files = 0
    for rel, kinds in pub.items():
        total_files += 1
        n = sum(kinds.values())
        if not n:
            clean_files += 1
            continue
        by_kind.update(kinds)
        by_area[area_of(rel)] += n
        file_rows.append({"path": rel, "area": area_of(rel), "count": n, "kinds": kinds})
    for name, files in extra.items():
        for rel, kinds in files.items():
            total_files += 1
            n = sum(kinds.values())
            if not n:
                clean_files += 1
                continue
            by_kind.update(kinds)
            by_area[f"{name}:{Path(rel).parts[0] if name != 'bots' else 'ボットの skills/scripts'}"] += n
    file_rows.sort(key=lambda x: -x["count"])
    a_total = sum(by_kind.values())
    b_pct = round(100 * clean_files / total_files, 1) if total_files else None

    # C
    used = env_reads(root, pub_rels)
    listed = listed_env_names(root)
    c_listed = sorted(used & listed)
    c_missing = sorted(used - listed)
    c_pct = round(100 * len(c_listed) / len(used), 1) if used else None

    # D
    units = handover_units(root, rels_all)
    if not public_only and BOTS_DIR.is_dir():
        for sk in sorted(BOTS_DIR.glob("*/skills/*/SKILL.md")):
            units.append(handover_unit(sk, "スキル(ボット)", f"{sk.parts[-4]}/{sk.parent.name}"))
    d_ok = [u for u in units if u["change"] and u["install"]]
    d_pct = round(100 * len(d_ok) / len(units), 1) if units else None
    d_by_kind: dict[str, dict[str, int]] = {}
    for u in units:
        e = d_by_kind.setdefault(u["kind"], {"total": 0, "ok": 0})
        e["total"] += 1
        e["ok"] += 1 if (u["change"] and u["install"]) else 0

    items = judge_items(root, lit_re, allow, listed)
    parts = [(0.4, b_pct), (0.3, c_pct), (0.3, d_pct)]
    have = [(w, v) for w, v in parts if v is not None]
    score = round(sum(w * v for w, v in have) / sum(w for w, _ in have), 1) if have else None

    return {
        "generated_at": now.isoformat(timespec="seconds"),
        "date": now.strftime("%Y-%m-%d"),
        "score": score,
        "A_hardcoded": a_total,
        "B_clean_file_pct": b_pct,
        "C_listed_pct": c_pct,
        "D_handover_pct": d_pct,
        "files_total": total_files,
        "files_clean": clean_files,
        "by_kind": dict(by_kind.most_common()),
        "by_area": dict(by_area.most_common(12)),
        "top_files": file_rows[:10],
        "C": {"used": len(used), "listed": len(c_listed), "missing": c_missing[:40]},
        "D": {"total": len(units), "ok": len(d_ok), "by_kind": d_by_kind,
              "lacking": [f"{u['kind']}:{u['name']}" for u in units if not (u["change"] and u["install"]) and not u["kind"].endswith("(ボット)")][:60]},
        "E_items_ready": sum(1 for i in items if i["grade"] == "A"),
        "E_items_total": len(items),
        "items": items,
        "scopes": scopes,
        "unmeasured": unmeasured,
        "pattern_sources": {k: v for k, v in srcinfo.items() if k != "literal_count"} | {"literals_loaded": srcinfo["literal_count"] > 0},
        "_per_file": {r["path"]: r["count"] for r in file_rows},  # 週の悪化比較用（push しない）
    }


# ---------------------------------------------------------------- 出力・記録
def public_view(rep: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in rep.items() if not k.startswith("_")}


def brief(rep: dict[str, Any]) -> str:
    return (f"portability: score={rep['score']} A={rep['A_hardcoded']} B={rep['B_clean_file_pct']}% "
            f"C={rep['C_listed_pct']}% D={rep['D_handover_pct']}% E={rep['E_items_ready']}/{rep['E_items_total']} files={rep['files_total']}"
            f" literals_loaded={rep['pattern_sources']['literals_loaded']}")


def push(rep: dict[str, Any]) -> bool:
    url = (os.environ.get("JARVIS_SUPABASE_URL") or "").strip()
    key = (os.environ.get("JARVIS_SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not url or not key:
        print("# supabase skip: JARVIS_SUPABASE_* 未設定", file=sys.stderr)
        return False
    try:
        from supabase import create_client

        sb = create_client(url, key)
        pv = public_view(rep)
        sb.table("sync_meta").upsert(
            {"key": SYNC_KEY, "value": json.dumps(pv, ensure_ascii=False), "updated_at": rep["generated_at"]},
            on_conflict="key",
        ).execute()
        rows = []
        for ent, val, unit in (
            ("score", rep["score"], "pt"), ("hardcoded", rep["A_hardcoded"], "count"),
            ("clean_files", rep["B_clean_file_pct"], "pct"), ("listed", rep["C_listed_pct"], "pct"),
            ("handover", rep["D_handover_pct"], "pct"),
            ("items_ready", rep["E_items_ready"], "count"), ("items_total", rep["E_items_total"], "count"),
        ):
            if val is not None:
                rows.append({"metric": METRIC, "entity": ent, "value": val, "unit": unit, "recorded_at": rep["date"],
                             "payload": {"unmeasured": rep["unmeasured"], "scopes": rep["scopes"], "basis": "v1"}})
        for i in rep["items"]:  # 項目ごと（1=渡せる・0=まだ）。理由の種類だけ payload へ
            rows.append({"metric": METRIC, "entity": f"item:{i['id']}", "value": 1 if i["grade"] == "A" else 0, "unit": "bool",
                         "recorded_at": rep["date"], "payload": {"name": i["name"], "reasons": i["reasons"], "basis": "v1"}})
        sb.table("metrics").upsert(rows, on_conflict="metric,entity,recorded_at").execute()
        return True
    except Exception as e:
        print(f"# supabase skip: {type(e).__name__}: {e}"[:200], file=sys.stderr)
        return False


def load_history() -> dict[str, Any]:
    try:
        return json.loads((STATE_DIR / "history.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_history(h: dict[str, Any]) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    (STATE_DIR / "history.json").write_text(json.dumps(h, ensure_ascii=False), encoding="utf-8")


def room_owner(rel: str, root: Path) -> str:
    """担当の室。docs の室ならそのまま、scripts/launchd は室の資料に名前が出る数が一番多い室。"""
    a = area_of(rel)
    if a.startswith("室:"):
        return a[2:]
    if a.startswith("アプリ:"):
        return a
    base = Path(rel).name
    stem = Path(rel).stem
    best: Counter[str] = Counter()
    team = root / "docs" / "AIエージェントチーム"
    if team.is_dir():
        for room in team.glob("[0-9][0-9][0-9]_*"):
            for md in room.rglob("*.md"):
                try:
                    t = md.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                n = t.count(base) or (t.count(stem) if len(stem) >= 8 else 0)
                if n:
                    best[room.name] += n
    return best.most_common(1)[0][0] if best else "室不明（共通・大佐が割り振り）"


def weekly(rep: dict[str, Any], root: Path, post: bool) -> str:
    hist = load_history()
    prev = hist.get("weekly") or {}
    prev_files: dict[str, int] = prev.get("per_file") or {}
    worse_files = [(p, n, n - prev_files.get(p, 0)) for p, n in rep["_per_file"].items() if prev_files and n > prev_files.get(p, 0)]
    worse_files.sort(key=lambda x: -x[2])
    d_score = None if prev.get("score") is None or rep["score"] is None else round(rep["score"] - prev["score"], 1)
    d_a = None if prev.get("A") is None else rep["A_hardcoded"] - prev["A"]
    worsened = bool((d_score is not None and d_score < 0) or (d_a is not None and d_a > 0))
    top = [(r["path"], r["count"], r["kinds"]) for r in rep["top_files"]]
    lines = [
        f"# 人に渡せる作り 週の報告 {rep['date']}",
        "",
        f"- まとめの点: {rep['score']}（前週 {prev.get('score', '—')}・差 {d_score if d_score is not None else '—'}）",
        f"- A 直書き {rep['A_hardcoded']}件（前週差 {d_a if d_a is not None else '—'}）／B {rep['B_clean_file_pct']}%／C {rep['C_listed_pct']}%／D {rep['D_handover_pct']}%",
        f"- 渡せる項目（E）: {rep['E_items_ready']}／{rep['E_items_total']}（前週 {prev.get('E', '—')}）",
        f"- 未計測: {', '.join(rep['unmeasured']) or 'なし'}",
        f"- 悪化: {'あり' if worsened else 'なし'}",
        "",
        "## 直書きの多い上位10ファイル（値は書かない。種類と件数だけ）",
        "",
        "| # | ファイル | 担当の室 | 件数 | 種類 |",
        "|---|---|---|---|---|",
    ]
    for i, (p, n, k) in enumerate(top, 1):
        kinds = "・".join(f"{KIND_LABEL.get(x, x)}{c}" for x, c in k.items())
        lines.append(f"| {i} | `{p}` | {room_owner(p, root)} | {n} | {kinds} |")
    if worse_files:
        lines += ["", "## 前週より増えたファイル（上位）", ""]
        lines += [f"- `{p}`（{room_owner(p, root)}）: {n}件（+{d}）" for p, n, d in worse_files[:10]]
    lines += ["", "## 項目ごとの判定（A=渡せる／B=少し直せば。理由は種類と件数だけ）", "", "| 項目 | 判定 | 前週 | 残り |", "|---|---|---|---|"]
    prev_items: dict[str, str] = prev.get("items") or {}
    for i in rep["items"]:
        rest = "・".join(i["reasons"]) or "—"
        if i.get("external_pending"):
            rest += "（外の SKILL.md の直し待ち）" if rest == "—" else "・外の SKILL.md の直し待ち"
        lines.append(f"| {i['name']} | {i['grade']} | {prev_items.get(i['id'], '—')} | {rest} |")
    lines += ["", "## 種類別", ""] + [f"- {KIND_LABEL.get(k, k)}: {v}件" for k, v in rep["by_kind"].items()]
    lines += ["", "## 渡す手順が足りない所（社員・スキル・アプリ、先頭30）", ""] + [f"- {x}" for x in rep["D"]["lacking"][:30]]
    lines += ["", "週の直しを誰に振るかは大佐が決める。", ""]
    body = "\n".join(lines)
    out_dir = PRIVATE_REPO / "docs" / "portability" if PRIVATE_REPO.is_dir() else STATE_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"weekly_{rep['date']}.md"
    path.write_text(body, encoding="utf-8")
    hist["weekly"] = {"date": rep["date"], "score": rep["score"], "A": rep["A_hardcoded"], "per_file": rep["_per_file"],
                      "E": rep["E_items_ready"], "items": {i["id"]: i["grade"] for i in rep["items"]}}
    save_history(hist)
    print(f"# 週の報告: {path}", file=sys.stderr)
    if worsened and post:
        msg = (f"【人に渡せる作り】先週より悪化: 点 {rep['score']}（{d_score:+}）・直書き {rep['A_hardcoded']}件"
               f"（{d_a:+}）\n増えた上位: " + "・".join(f"{p}（+{d}）" for p, _, d in worse_files[:3])
               + f"\n詳細: {path.name}（私的リポの docs/portability）") if d_score is not None and d_a is not None else ""
        if msg:
            subprocess.call([sys.executable, str(REPO / "scripts" / "jarvis_slack_webhook_post.py"), "--channel", "ops", "--agent", "300", "--text", msg])
    return str(path)


def diff_against(rep_head: dict[str, Any], base_root: Path) -> int:
    base = collect(base_root, public_only=True)
    h, b = rep_head["_per_file"], base["_per_file"]
    inc = sorted(((p, n - b.get(p, 0)) for p, n in h.items() if n > b.get(p, 0)), key=lambda x: -x[1])
    d = rep_head["A_hardcoded"] - base["A_hardcoded"]
    msg = f"個人の値の直書き: 基準 {base['A_hardcoded']}件 → この PR {rep_head['A_hardcoded']}件（{d:+}）"
    print(msg)
    if d > 0:
        files = "、".join(f"{p}(+{n})" for p, n in inc[:10])
        print(f"::warning title=人に渡せる作り::{msg}。増えたファイル: {files}。値は出しません。直書きを設定・変数へ（最初は警告のみ）")
    summ = os.environ.get("GITHUB_STEP_SUMMARY")
    if summ:
        with open(summ, "a", encoding="utf-8") as f:
            f.write(f"### 人に渡せる作り\n\n{msg}\n\n" + ("".join(f"- `{p}` +{n}\n" for p, n in inc[:20]) if inc else "増えたファイルなし\n"))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=str(REPO))
    ap.add_argument("--public-only", action="store_true", help="追跡ファイルだけ（私的リポ・ボットは数えない）")
    ap.add_argument("--push", action="store_true")
    ap.add_argument("--weekly", action="store_true")
    ap.add_argument("--no-post", action="store_true", help="--weekly で Slack に出さない")
    ap.add_argument("--brief", action="store_true")
    ap.add_argument("--diff-against", metavar="BASE_ROOT")
    args = ap.parse_args(argv)
    root = Path(args.root).resolve()
    rep = collect(root, public_only=args.public_only)
    if args.brief:
        print(brief(rep))
    elif not args.diff_against:
        print(json.dumps(public_view(rep), ensure_ascii=False, indent=1))
    if args.diff_against:
        print(brief(rep))
        return diff_against(rep, Path(args.diff_against).resolve())
    if args.push:
        print(f"# push: {'ok' if push(rep) else '失敗'}", file=sys.stderr)
    if args.weekly:
        weekly(rep, root, post=not args.no_post)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
