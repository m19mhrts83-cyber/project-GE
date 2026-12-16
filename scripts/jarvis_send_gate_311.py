#!/usr/bin/env python3
"""311 送信前品質ゲート — 下書き1件の機械点検（LLMなし）。

経路B: --draft PATH --source s9|211|hawk|s2|manual
経路A: --from-inbox [DIR]（input/*.md を処理して processed/ へ）
  README.md / example_* はスキップ。既定は未処理をすべて（--limit で上限）
上流キック: --enqueue --draft PATH --source …（input/ に依頼 MD を書く）

  ~/selenium_env/venv/bin/python scripts/jarvis_send_gate_311.py \\
    --draft '/path/to/4.送信下書き.txt' --source manual --dry-run
  … --post   # Slack #consult(NG・要確認のみ。OK はログだけで投稿しない)
  … --from-inbox --post
  … --enqueue --draft PATH --source 211

秘密は .env.jarvis_private。チャットに出さない。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from jarvis_cloud_file import read_text_cloud  # noqa: E402
from jarvis_personal_config import personal_value  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
AGENT_DIR = (
    REPO
    / "docs"
    / "AIエージェントチーム"
    / "300_品質・タスク運用管理室"
    / "311_送信前品質係"
)
DEFAULT_INBOX = AGENT_DIR / "input"
DEFAULT_CONFIG = AGENT_DIR / "config" / "banned_patterns.yaml"
# パートナー連絡先一覧。SEND_GATE_CONTACT_LIST_PATH（任意・config/personal.example.env）が無ければ、
# 家の標準の置き場（ホームの OneDrive 配下）を見る
CONTACT_YAML = Path(
    personal_value("SEND_GATE_CONTACT_LIST_PATH")
    or str(
        Path.home()
        / "Library/CloudStorage/OneDrive-個人用"
        / "215_神・大家さん倶楽部/C2_ルーティン作業/26_パートナー社への相談"
        / "000_共通/連絡先一覧.yaml"
    )
)
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
HEADER_TO = re.compile(
    r"(?im)^(?:To|Cc|Bcc|宛先|TO|CC|BCC)[ \t]*[:：][ \t]*(.+)$"
)
# To 行そのもの（空欄も拾う。To 空欄は要確認にする）
HEADER_TO_ONLY = re.compile(r"(?im)^(?:To|宛先)[ \t]*[:：][ \t]*(.*)$")
HEADER_FROM = re.compile(
    r"(?im)^(?:From|Reply-To|送信者|返信先)\s*[:：]\s*(.+)$"
)
LINE_DEST = re.compile(r"(?im)^宛先[ \t]*[:：][ \t]*(.+)$")
# 本文冒頭の宛名（清水様 等）。長すぎる誤検出を避ける
GREET_SAMA_RE = re.compile(
    r"(?<![一-龥ぁ-んァ-ンA-Za-z0-9])([一-龥ぁ-んァ-ン]{1,8})様"
)
YORITOORI_TO_RE = re.compile(r"(?m)^\s*To:\s*(.+)$")
YORITOORI_CC_RE = re.compile(r"(?m)^\s*Cc:\s*(.+)$")
# パートナーフォルダ（P101_ / 旧101_ 互換）
from jarvis_partner_folder import (  # noqa: E402
    codes_from_path,
    is_partner_folder_name,
    lookup_partner_by_folder,
    partner_hint_from_path,
)


# 判定は3状態（2026-11-21）。OK=全部確認できた／REVIEW(要確認)=NGではないが確認できていない
# 項目がある／NG=明らかな問題。REVIEW は送信許可ではない（送らない側に倒す）。
ST_OK, ST_UNVERIFIED, ST_NG = "ok", "unverified", "ng"
OVERALL_OK, OVERALL_REVIEW, OVERALL_NG = "OK", "REVIEW", "NG"
OVERALL_LABEL = {OVERALL_OK: "OK", OVERALL_REVIEW: "要確認", OVERALL_NG: "NG"}
EXIT_OK, EXIT_NG, EXIT_REVIEW = 0, 10, 11
# 「確認できていない」を示す detail の目印（過去の gate_*.json の再判定でも使う）
UNVERIFIED_MARKERS = ("照合スキップ", "照合はスキップ", "紐づけのみ", "To空欄", "未設定", "経路不明")

# 送信経路ごとの「実際に送るアカウント」（コードで確認済み・2026-11-21）。
# yoritoori_send.py は PARTNER_SEND_TOKEN_NAMES（個人 Gmail のトークン2つ）だけで送る。
# jarvis_kurashift_re_inquiry.py は template の from_account（estate／admin＝どちらも本人のアカウント）の
# トークンで送る。いずれも本人のアカウントからしか送れないので、From 行が無くても名義は確か。
# 下書き（4.送信下書き.txt）を yoritoori で送る source: manual／211／s9／hawk／s2。
# 物件問合せ（kurashift_inquiry）の宛先は物件情報から機械で決まり、物件進行ゲートで本人が Yes を
# 押してから送る（2026-11-21 オーナー判断）。パートナー照合なしでも宛先は ok にする。
# 禁止宛先（noreply・運営宛）・From 本人外は従来どおり ng。
APPROVED_DEST_SOURCES = frozenset({"kurashift_inquiry"})
DEST_APPROVED_NOTE = "物件ゲートで本人承認済み（物件情報から決まった宛先のため照合なし）"

OWN_ACCOUNT_ROUTES = {
    "manual": "yoritoori_send（本人の個人Gmailトークンのみ）",
    "211": "yoritoori_send（本人の個人Gmailトークンのみ）",
    "s9": "yoritoori_send（本人の個人Gmailトークンのみ）",
    "hawk": "yoritoori_send（本人の個人Gmailトークンのみ）",
    "s2": "yoritoori_send（本人の個人Gmailトークンのみ）",
    "kurashift_inquiry": "kurashift 送信（template の from_account＝本人のGmailトークン）",
}


@dataclass
class CheckResult:
    ok: bool
    code: str
    detail: str
    status: str = ""  # ok | unverified | ng（空なら ok から決める）

    def __post_init__(self) -> None:
        if not self.status:
            self.status = ST_OK if self.ok else ST_NG
        # ok は「NGでない」。unverified も ok=True のまま持つ（旧 JSON 互換）


def unverified(code: str, detail: str) -> CheckResult:
    return CheckResult(True, code, detail, ST_UNVERIFIED)


def overall_of(checks: list[CheckResult]) -> str:
    if any(c.status == ST_NG for c in checks):
        return OVERALL_NG
    if any(c.status == ST_UNVERIFIED for c in checks):
        return OVERALL_REVIEW
    return OVERALL_OK


def exit_code_of(overall: str) -> int:
    return {OVERALL_OK: EXIT_OK, OVERALL_REVIEW: EXIT_REVIEW}.get(overall, EXIT_NG)


def legacy_status(ok: bool, detail: str, code: str = "", source: str = "") -> str:
    """旧 gate_*.json（status 無し）を3状態に読み替える（過去の出力の再判定用）。

    旧 sender の「From明示なし…想定」は、source が本人名義の確かな経路なら ok、それ以外は unverified。
    """
    if not ok:
        return ST_NG
    if code == "sender" and "想定" in detail:
        return ST_OK if (source or "").strip().lower() in OWN_ACCOUNT_ROUTES else ST_UNVERIFIED
    if (
        code == "dest"
        and (source or "").strip().lower() in APPROVED_DEST_SOURCES
        and ("照合はスキップ" in detail or "照合スキップ" in detail or "紐づけのみ" in detail)
    ):
        return ST_OK
    return ST_UNVERIFIED if any(m in detail for m in UNVERIFIED_MARKERS) else ST_OK


@dataclass
class GateResult:
    draft_path: str
    source: str
    overall: str  # OK | REVIEW | NG
    reason: str
    checks: list[CheckResult] = field(default_factory=list)
    meta: dict[str, Any] = field(default_factory=dict)


def _load_env() -> None:
    env_path = REPO / ".env.jarvis_private"
    if not env_path.is_file():
        return
    for line in env_path.read_text(encoding="utf-8", errors="replace").splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, _, v = s.partition("=")
        k = k.strip()
        v = v.strip().strip('"').strip("'")
        if k and k not in os.environ:
            os.environ[k] = v


def _load_yaml(path: Path) -> dict[str, Any]:
    try:
        import yaml  # type: ignore
    except ImportError:
        print("⚠ PyYAML が必要です（selenium_env venv）", file=sys.stderr)
        return {}
    if not path.is_file():
        return {}
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return data if isinstance(data, dict) else {}


def apply_personal_overlay(cfg: dict[str, Any]) -> dict[str, Any]:
    """個人の値（本人名義のアドレス・宛名↔アドレスの対応）は設定ファイルに書かず、.env.jarvis_private から足す。

    SEND_GATE_ALLOWED_FROM_EMAILS: 許容する From のアドレス（カンマ区切り）
    SEND_GATE_GREET_EMAIL_HINTS_JSON: {"宛名の呼び": "メール"} の JSON
    """
    cfg = dict(cfg)
    extra = [x.strip() for x in personal_value("SEND_GATE_ALLOWED_FROM_EMAILS").split(",") if x.strip()]
    if extra:
        cfg["allowed_from_emails"] = list(cfg.get("allowed_from_emails") or []) + extra
    raw = personal_value("SEND_GATE_GREET_EMAIL_HINTS_JSON")
    if raw:
        try:
            hints = json.loads(raw)
        except ValueError:
            hints = {}
        if isinstance(hints, dict):
            cfg["greet_email_hints"] = {**(cfg.get("greet_email_hints") or {}), **hints}
    return cfg


def _partner_from_path(draft: Path) -> dict[str, Any] | None:
    data = _load_yaml(CONTACT_YAML)
    partners = [p for p in (data.get("partners") or []) if isinstance(p, dict)]
    candidates = codes_from_path(draft)
    for folder in candidates:
        hit = lookup_partner_by_folder(folder, partners)
        if hit:
            return hit
    # 連絡先未登録でもパートナーフォルダらしきものがあればメモだけ返す
    for folder in candidates:
        if is_partner_folder_name(folder):
            return {"folder": folder, "name": folder, "emails": [], "line": ""}
    return None


def _list_inbox_mds(inbox: Path) -> list[Path]:
    """未処理の依頼MD。README / example_* はサンプルなのでスキップ。"""
    out: list[Path] = []
    for p in sorted(inbox.glob("*.md"), key=lambda x: x.stat().st_mtime):
        name = p.name.lower()
        if name == "readme.md":
            continue
        if name.startswith("example"):
            continue
        out.append(p)
    return out


def _partner_hint_from_path(draft: Path) -> str:
    """パス中のパートナーフォルダ。親の 215_神大家… より深い側（P103_Tcell 等）を優先。"""
    return partner_hint_from_path(draft)


def enqueue_request(
    draft_path: Path | str,
    *,
    source: str = "manual",
    partner_or_thread: str = "",
    inbox: Path | None = None,
    note: str = "",
) -> Path:
    """経路A: input/ に短い依頼 MD を書く（poll が拾う）。

    無効化: JARVIS_SEND_GATE_311_ENQUEUE_DISABLE=1 → FileNotFoundError ではなく
    呼び出し側で env を見るか、ここでは Path を返さず例外。
    """
    if (os.environ.get("JARVIS_SEND_GATE_311_ENQUEUE_DISABLE") or "").strip() in (
        "1",
        "true",
        "yes",
    ):
        raise RuntimeError("JARVIS_SEND_GATE_311_ENQUEUE_DISABLE=1")
    draft = Path(draft_path).expanduser().resolve()
    if not draft.is_file():
        raise FileNotFoundError(f"下書きがありません: {draft}")
    dest_dir = Path(inbox).expanduser() if inbox else DEFAULT_INBOX
    dest_dir.mkdir(parents=True, exist_ok=True)
    src = (source or "manual").strip() or "manual"
    partner = (partner_or_thread or _partner_hint_from_path(draft)).strip()
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    safe_src = re.sub(r"[^\w\-]+", "_", src)[:24] or "manual"
    safe_partner = re.sub(r"[^\w\-一-龥]+", "_", partner)[:40] if partner else "draft"
    name = f"{stamp}_{safe_src}_{safe_partner}.md"
    out = dest_dir / name
    if out.exists():
        out = dest_dir / f"{stamp}_{safe_src}_{safe_partner}_{os.getpid()}.md"
    body_note = note.strip() or "（上流キック・本文は下書き正本を参照）"
    text = (
        "---\n"
        f"draft_path: {draft}\n"
        f"source: {src}\n"
        f"partner_or_thread: {partner}\n"
        "---\n\n"
        f"# 311 依頼（{src}）\n\n"
        f"{body_note}\n"
    )
    out.write_text(text, encoding="utf-8")
    return out


def _parse_inbox_md(path: Path) -> tuple[Path, str]:
    """YAML frontmatter or simple key: value → draft_path, source."""
    text = path.read_text(encoding="utf-8", errors="replace")
    draft = ""
    source = "manual"
    if text.lstrip().startswith("---"):
        parts = text.split("---", 2)
        if len(parts) >= 3:
            fm = parts[1]
            for line in fm.splitlines():
                if ":" not in line:
                    continue
                k, _, v = line.partition(":")
                k, v = k.strip().lower(), v.strip().strip('"').strip("'")
                if k in ("draft_path", "draft"):
                    draft = v
                elif k == "source":
                    source = v or source
    if not draft:
        for line in text.splitlines():
            if ":" not in line:
                continue
            k, _, v = line.partition(":")
            k, v = k.strip().lower(), v.strip().strip('"').strip("'")
            if k in ("draft_path", "draft"):
                draft = v
            elif k == "source":
                source = v or source
    if not draft:
        raise ValueError(f"inbox MD に draft_path がありません: {path}")
    return Path(draft).expanduser(), source


class DraftNotReady(OSError):
    """Drive の未ダウンロード（EDEADLK）などで今は読めない。次の poll で読み直す。"""


def _read_draft(path: Path) -> str:
    if not path.is_file():
        raise FileNotFoundError(f"下書きがありません: {path}")
    text = read_text_cloud(path)
    if text is None:
        raise DraftNotReady(f"下書きを今は読めません（Drive 未同期の可能性）: {path.name}")
    return text


def _emails_in(text: str) -> list[str]:
    return [e.lower() for e in EMAIL_RE.findall(text or "")]


def _parse_email_list(raw: str | None) -> list[str]:
    if not raw:
        return []
    return _emails_in(raw.replace(";", ","))


# 「お疲れ様」「皆様」など挨拶・総称の「様」は宛名ではない
GREET_STOPWORDS = frozenset(
    {"お疲れ", "おつかれ", "お世話", "ご苦労", "お客", "皆", "みな", "各", "ご担当", "担当",
     "お待たせ", "お忙しい", "ご多忙", "お互い", "どちら", "こちら", "先日", "いつも"}
)


def _greet_names(body: str, *, max_lines: int = 20) -> list[str]:
    """本文先頭付近の「〇〇様」を抽出（署名ブロックは除外目安）。挨拶語は宛名にしない。"""
    head = "\n".join((body or "").splitlines()[:max_lines])
    names: list[str] = []
    for m in GREET_SAMA_RE.finditer(head):
        n = m.group(1).strip()
        if n in GREET_STOPWORDS:
            continue
        if n and n not in names:
            names.append(n)
    return names


def _yoritoori_preview_recipients(
    partner: str,
    *,
    via: str = "gmail",
) -> tuple[list[str], list[str], str]:
    """yoritoori_send --dry-run の To/Cc を取る。戻り: to, cc, raw_stdout末尾."""
    manual = (
        Path.home()
        / "git-repos"
        / "215_kamiooya"
        / "C1_cursor"
        / "1b_Cursorマニュアル"
        / "yoritoori_send.py"
    )
    if not manual.is_file():
        raise FileNotFoundError(f"yoritoori_send.py がありません: {manual}")
    env = os.environ.copy()
    env.setdefault(
        "YORITOORI_BASE_PATH",
        str(
            Path.home()
            / "Library/CloudStorage/OneDrive-個人用"
            / "215_神・大家さん倶楽部"
            / "C2_ルーティン作業/26_パートナー社への相談"
        ),
    )
    token = (
        Path.home()
        / "git-repos"
        / "215_kamiooya"
        / "C1_cursor"
        / "1b_Cursorマニュアル"
        / "token_estate.json"
    )
    if token.is_file():
        env.setdefault("GMAIL_TOKEN_PATH", str(token))
    cmd = [
        sys.executable,
        str(manual),
        "--partner",
        partner,
        "--via",
        via,
        "--dry-run",
        "--skip-confirm",
        "--skip-chrline",
    ]
    p = subprocess.run(cmd, capture_output=True, text=True, env=env, cwd=str(manual.parent))
    out = (p.stdout or "") + "\n" + (p.stderr or "")
    to: list[str] = []
    cc: list[str] = []
    m_to = YORITOORI_TO_RE.search(out)
    if m_to:
        to = _parse_email_list(m_to.group(1))
    m_cc = YORITOORI_CC_RE.search(out)
    if m_cc:
        cc = _parse_email_list(m_cc.group(1))
    if p.returncode != 0 and not to:
        raise RuntimeError(
            f"yoritoori dry-run 失敗 (exit={p.returncode}): {out[-800:]}"
        )
    return to, cc, out[-1200:]


def run_checks(
    *,
    draft_path: Path,
    body: str,
    source: str,
    partner: dict[str, Any] | None,
    cfg: dict[str, Any],
    resolved_to: list[str] | None = None,
    resolved_cc: list[str] | None = None,
) -> GateResult:
    checks: list[CheckResult] = []
    to_lines = [m.group(1).strip() for m in HEADER_TO.finditer(body)]
    from_lines = [m.group(1).strip() for m in HEADER_FROM.finditer(body)]
    line_dest = ""
    m_line = LINE_DEST.search(body)
    if m_line:
        line_dest = m_line.group(1).strip()

    dest_pre_approved = (source or "").strip().lower() in APPROVED_DEST_SOURCES
    to_header_blank = any(
        not m.group(1).strip() for m in HEADER_TO_ONLY.finditer(body)
    ) and not to_lines
    to_blob = "\n".join(to_lines) if to_lines else ""
    # ヘッダが無いメール下書きは本文全体からアドレス抽出（誤爆防止のためヘッダ優先）
    to_emails = _emails_in(to_blob) if to_blob else []
    # 送信直前プレビュー（yoritoori dry-run）があれば実Toを優先して宛先点検に使う
    resolved_to_l = [e.lower() for e in (resolved_to or []) if e]
    resolved_cc_l = [e.lower() for e in (resolved_cc or []) if e]
    if resolved_to_l:
        to_emails = list(resolved_to_l)
    from_emails = _emails_in("\n".join(from_lines))
    all_emails = _emails_in(body)

    # --- 点検1: 宛先 ---
    partner_emails = [e.lower() for e in (partner or {}).get("emails") or [] if e]
    partner_name = str((partner or {}).get("name") or "")
    partner_folder = str((partner or {}).get("folder") or "")

    if line_dest:
        # LINE: Phase1は「宛先行がある＋三桁フォルダ紐づけ」まで（グループ名≠社名のことが多い）
        if not line_dest.strip():
            checks.append(CheckResult(False, "dest", "LINE宛先行が空"))
        else:
            note = f"LINE宛先あり: {line_dest}"
            if partner_folder:
                note += f"（folder={partner_folder}）"
            checks.append(CheckResult(True, "dest", note))
    elif to_header_blank and not to_emails:
        checks.append(unverified("dest", "To空欄（宛先が書かれていないため照合できない）"))
    elif to_emails and partner_emails:
        if any(e in partner_emails for e in to_emails):
            checks.append(CheckResult(True, "dest", "Toがパートナー登録メールと一致"))
        else:
            checks.append(
                CheckResult(
                    False,
                    "dest",
                    f"To {to_emails} が登録メール {partner_emails} と不一致",
                )
            )
    elif partner_emails and all_emails:
        # ヘッダ無し・本文にメールあり: パートナー以外が混ざっていないか
        foreign = [e for e in all_emails if e not in partner_emails]
        # 自分側アドレスは除外
        allowed_self = set()
        for k in cfg.get("allowed_from_env_keys") or []:
            v = (os.environ.get(k) or "").strip().lower()
            if v:
                allowed_self.add(v)
        for e in cfg.get("allowed_from_emails") or []:
            allowed_self.add(str(e).lower())
        foreign = [e for e in foreign if e not in allowed_self]
        if foreign:
            checks.append(
                CheckResult(
                    False,
                    "dest",
                    f"本文中の宛先候補がパートナー外: {foreign[:3]}",
                )
            )
        else:
            checks.append(CheckResult(True, "dest", "本文中アドレスはパートナー／本人範囲"))
    elif partner:
        # メール下書きで To 明示なし → Phase1は「要確認」ではなくパス（パートナー紐づけのみ）
        if dest_pre_approved:
            checks.append(CheckResult(True, "dest", DEST_APPROVED_NOTE))
        else:
            checks.append(
                unverified(
                    "dest",
                    f"パートナー紐づけのみ確認（{partner_folder or partner_name}）。To明示なし",
                )
            )
    else:
        if dest_pre_approved:
            checks.append(CheckResult(True, "dest", DEST_APPROVED_NOTE))
        else:
            checks.append(
                unverified(
                    "dest",
                    "パートナー未特定のため宛先照合はスキップ（パスに三桁フォルダ推奨）",
                )
            )

    # --- 点検1b: 本文宛名 ↔ 実To（送信直前プレビューがあるとき）---
    # 教訓 2026-10-18: 日本総険・本文「清水様」なのに Reply-All で To=和久・清水はCc
    greets = _greet_names(body)
    greet_hints = cfg.get("greet_email_hints") or {}
    if not isinstance(greet_hints, dict):
        greet_hints = {}
    greet_hints_norm = {
        str(k).strip(): str(v).strip().lower()
        for k, v in greet_hints.items()
        if str(k).strip() and str(v).strip()
    }
    if resolved_to_l and greets and greet_hints_norm:
        mismatches: list[str] = []
        for name in greets:
            email = ""
            for hint_name, hint_email in greet_hints_norm.items():
                if name == hint_name or name.startswith(hint_name) or hint_name in name:
                    email = hint_email
                    break
            if not email:
                continue
            if email in resolved_to_l:
                continue
            where = "Cc" if email in resolved_cc_l else "To/Cc外"
            mismatches.append(f"{name}様→期待To {email}（実To={resolved_to_l}／{where}）")
        if mismatches:
            checks.append(
                CheckResult(
                    False,
                    "dest",
                    "本文宛名と実To不一致: " + "；".join(mismatches[:3]),
                )
            )
        else:
            checks.append(
                CheckResult(
                    True,
                    "dest",
                    f"本文宛名と実To整合（greet={greets} to={resolved_to_l}）",
                )
            )
    elif resolved_to_l and greets and not greet_hints_norm:
        checks.append(
            unverified(
                "dest",
                f"実Toあり・宛名ありだが greet_email_hints 未設定（greet={greets}）",
            )
        )

    # --- 点検2: 送信者名義 ---
    allowed = set()
    for k in cfg.get("allowed_from_env_keys") or []:
        v = (os.environ.get(k) or "").strip().lower()
        if v:
            allowed.add(v)
    for e in cfg.get("allowed_from_emails") or []:
        allowed.add(str(e).lower())

    if from_emails:
        bad = [e for e in from_emails if e not in allowed]
        if bad:
            checks.append(
                CheckResult(False, "sender", f"From/Reply-To が本人外: {bad}")
            )
        else:
            checks.append(CheckResult(True, "sender", "From/Reply-To が許容名義"))
    else:
        # 明示ヘッダなし → 下書きは社内正本前提でOK（送信時にyoritooriがFromを付ける）
        route = OWN_ACCOUNT_ROUTES.get((source or "").strip().lower())
        if route:
            checks.append(
                CheckResult(True, "sender", f"From明示なし。経路で本人名義を確認（{route}）")
            )
        else:
            checks.append(
                unverified("sender", f"From明示なし・送信経路不明（source={source}）のため名義を確認できない（経路不明）")
            )

    # --- 点検3: 禁止宛先 ---
    ban_subs = [s.lower() for s in (cfg.get("email_substrings") or [])]
    ban_kw = list(cfg.get("text_keywords") or [])
    hit: list[str] = []
    scan_emails = to_emails or all_emails
    for e in scan_emails:
        for sub in ban_subs:
            if sub in e:
                hit.append(e)
                break
    for kw in ban_kw:
        if kw and kw in body:
            hit.append(f"keyword:{kw}")
    if hit:
        checks.append(CheckResult(False, "banned", f"禁止宛先／運営混入: {hit[:5]}"))
    else:
        checks.append(CheckResult(True, "banned", "禁止宛先なし"))

    overall = overall_of(checks)
    flagged = [c for c in checks if c.status != ST_OK]
    if overall == OVERALL_NG:
        reason = "／".join(c.detail for c in flagged if c.status == ST_NG)
    elif overall == OVERALL_REVIEW:
        reason = "／".join(c.detail for c in flagged)
    else:
        reason = ""

    return GateResult(
        draft_path=str(draft_path),
        source=source,
        overall=overall,
        reason=reason,
        checks=checks,
        meta={
            "partner_folder": partner_folder,
            "partner_name": partner_name,
            "line_dest": line_dest,
            "to_emails": to_emails,
            "resolved_to": resolved_to_l,
            "resolved_cc": resolved_cc_l,
            "greet_names": greets,
        },
    )


def _review_hint(res: GateResult) -> str:
    return (
        "要確認: NGではありませんが、確認できていない項目があります（送信許可ではありません）。"
        "宛先（To）と名義（From）を人の目で確かめてから送る。"
        "確認済みなら下書きに To／From を明記して再ゲートすると OK になります。"
    )


def _ng_hint(res: GateResult) -> str:
    """人が読んで次の一手が分かる短いヒント。"""
    codes = {c.code for c in res.checks if c.status == ST_NG}
    partner = str(res.meta.get("partner_folder") or "")
    hints: list[str] = []
    if "dest" in codes:
        hints.append(
            "宛先点検NG: 下書きの宛先／To と、紐づけたパートナーフォルダが食い違っています。"
            "まずパス内のパートナーフォルダ（例: P103_Tcell）が意図どおりか確認。"
            "partner が 215_ など親フォルダ名だけなら紐づけ誤り（ゲート側の取り違え）を疑う。"
        )
    if "sender" in codes:
        hints.append(
            "名義点検NG: From／Reply-To が本人許容アドレス外です。"
            "別アカウント・代理名義が混ざっていないか確認。"
        )
    if "banned" in codes:
        hints.append(
            "禁止宛先NG: noreply／運営宛などが含まれています。"
            "To/Cc/Bcc と本文中のメールを見直し（送らず修正）。"
        )
    if not hints:
        hints.append("上記理由を確認。下書きは書き換えず、修正してから再ゲート。")
    if partner.startswith("215_"):
        hints.append(
            "※partner が 215_ 始まり: OneDrive親フォルダの誤認の可能性大（実害のない誤報になりやすい）。"
        )
    return " ".join(hints)


def _format_slack(res: GateResult) -> tuple[str, str]:
    """Return (channel, text). channel が空なら投稿しない（OK＝正常はログだけ）。"""
    name = Path(res.draft_path).name
    partner = res.meta.get("partner_folder") or "—"
    partner_name = res.meta.get("partner_name") or "—"
    if res.overall == OVERALL_REVIEW:
        lines = [f"  · [{c.code}] {c.detail}" for c in res.checks if c.status == ST_UNVERIFIED]
        text = (
            f"📎 311 送信前品質ゲート\n"
            f"- 判定: 要確認（NGではないが確認できていない件。送信許可ではない）\n"
            f"- 要約: {res.reason}\n"
            f"- 内訳:\n"
            + "\n".join(lines)
            + "\n"
            f"- 見方: {_review_hint(res)}\n"
            f"- source: {res.source}\n"
            f"- 紐づけ: {partner}（{partner_name}）\n"
            f"- ファイル: {name}\n"
            f"- パス: {res.draft_path}\n"
            f"- 次: 人が宛先・名義を確認 → 問題なければ To／From を明記して再実行。誤報なら Jarvis に「誤報」と伝える"
        )
        return "consult", text
    if res.overall == OVERALL_OK:
        text = (
            f"📎 311 送信前品質ゲート\n"
            f"- 判定: OK（この下書きはゲート通過。送信は別途・人が了承）\n"
            f"- 件数: 1\n"
            f"- source: {res.source}\n"
            f"- 紐づけ: {partner}（{partner_name}）\n"
            f"- file: {name}"
        )
        return "", text
    ng_lines = [f"  · [{c.code}] {c.detail}" for c in res.checks if c.status == ST_NG]
    text = (
        f"📎 311 送信前品質ゲート\n"
        f"- 判定: NG（送らないで確認してほしい件）\n"
        f"- 要約: {res.reason}\n"
        f"- 内訳:\n"
        + "\n".join(ng_lines)
        + "\n"
        f"- 見方: {_ng_hint(res)}\n"
        f"- source: {res.source}\n"
        f"- 紐づけ: {partner}（{partner_name}）\n"
        f"- ファイル: {name}\n"
        f"- パス: {res.draft_path}\n"
        f"- 次: 下書きを直す → 同じCLIで再実行。誤報なら Jarvis に「誤報」と伝える"
    )
    return "consult", text


def _post_slack(channel: str, text: str) -> int:
    py = sys.executable
    cmd = [
        py,
        str(REPO / "scripts" / "jarvis_slack_webhook_post.py"),
        "--channel",
        channel,
        "--username",
        "311 送信前品質",
        "--agent",
        "311",
        "--text",
        text,
    ]
    p = subprocess.run(cmd, capture_output=True, text=True)
    sys.stdout.write(p.stdout)
    sys.stderr.write(p.stderr)
    return p.returncode


def _write_output(res: GateResult) -> Path:
    out_dir = AGENT_DIR / "output"
    out_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).astimezone().strftime("%Y%m%d_%H%M%S")
    path = out_dir / f"gate_{ts}.json"
    payload = asdict(res)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


# ---- 重複排除（2026-11-21）----
# 同じ依頼（ファイル名の時刻＋source）・同じ内容（draft_path＋下書き本文のハッシュ）は
# 2回目から判定も通知もしない。state は .jarvis_state/（git 管理外）。
STATE_PATH = REPO / ".jarvis_state" / "send_gate_311_seen.json"
_STAMP_RE = re.compile(r"^(\d{8}_\d{6})")


def request_id_of(md: Path, source: str) -> str:
    m = _STAMP_RE.match(md.name)
    return f"{m.group(1) if m else md.stem}_{source}"


def content_hash_of(draft: Path, body: str) -> str:
    import hashlib

    h = hashlib.sha256()
    h.update(str(draft).encode("utf-8"))
    h.update(b"\0")
    h.update((body or "").encode("utf-8"))
    return h.hexdigest()


def _load_state(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data.setdefault("requests", {})
            data.setdefault("contents", {})
            data.setdefault("history", [])
            return data
    except (OSError, ValueError):
        pass
    return {"requests": {}, "contents": {}, "history": []}


def _save_state(path: Path, state: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    state["history"] = state.get("history", [])[-200:]
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def find_duplicate(state: dict[str, Any], request_id: str, chash: str) -> str:
    """重複なら理由（request|content）、新規なら空文字。"""
    prev = state["requests"].get(request_id)
    if prev and prev.get("content_hash") == chash:
        return "request"
    if chash in state["contents"]:
        return "content"
    return ""


def record_judged(
    state: dict[str, Any],
    request_id: str,
    chash: str,
    *,
    overall: str,
    forced: bool,
) -> None:
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    state["requests"][request_id] = {"content_hash": chash, "overall": overall, "at": now}
    state["contents"][chash] = {"request_id": request_id, "overall": overall, "at": now}
    if forced:
        state["history"].append(
            {"at": now, "event": "force_recheck", "request_id": request_id, "overall": overall}
        )


def _process_one(
    draft: Path,
    source: str,
    *,
    dry_run: bool,
    post: bool,
    cfg: dict[str, Any],
    resolved_to: list[str] | None = None,
    resolved_cc: list[str] | None = None,
    info: dict[str, Any] | None = None,
    body: str | None = None,
) -> int:
    if body is None:
        body = _read_draft(draft)
    partner = _partner_from_path(draft)
    res = run_checks(
        draft_path=draft,
        body=body,
        source=source,
        partner=partner,
        cfg=cfg,
        resolved_to=resolved_to,
        resolved_cc=resolved_cc,
    )
    out_path = _write_output(res)
    if info is not None:
        info["overall"] = res.overall
        info["posted"] = False
    print(f"overall={res.overall}")
    if res.reason:
        print(f"reason={res.reason}")
    for c in res.checks:
        mark = {ST_OK: "OK", ST_UNVERIFIED: "要確認", ST_NG: "NG"}[c.status]
        print(f"  [{mark}] {c.code}: {c.detail}")
    print(f"output={out_path}")
    exit_code = exit_code_of(res.overall)

    if dry_run and not post:
        print("dry-run: Slack投稿なし")
        return exit_code

    if post:
        ch, text = _format_slack(res)
        if ch:
            code = _post_slack(ch, text)
            if code != 0:
                return code
        else:
            print("OK: Slack投稿なし（ログのみ）")
        # OK も「処理済み」にして、同じ依頼を次の poll で判定し直さない
        if info is not None:
            info["posted"] = True
    return exit_code


def _move_processed(md: Path, processed_dir: Path) -> Path:
    dest = processed_dir / md.name
    if dest.exists():
        dest = processed_dir / f"{md.stem}_{datetime.now().strftime('%H%M%S')}{md.suffix}"
    md.rename(dest)
    print(f"inbox_processed={dest}")
    return dest


def main() -> int:
    _load_env()
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--draft", type=Path, help="下書きファイルパス（経路B）")
    ap.add_argument(
        "--source",
        default="manual",
        help="s9|211|hawk|s2|manual",
    )
    ap.add_argument(
        "--from-inbox",
        nargs="?",
        const=str(DEFAULT_INBOX),
        default=None,
        help="経路A: input/ の未処理 MD（省略時は既定 input/）",
    )
    ap.add_argument(
        "--limit",
        type=int,
        default=0,
        help="inbox 処理の上限件数（0=すべて）",
    )
    ap.add_argument(
        "--keep-inbox",
        action="store_true",
        help="処理後も input/ に残す（テスト用。定常pollでは使わない）",
    )
    ap.add_argument(
        "--enqueue",
        action="store_true",
        help="経路Aキック: input/ に依頼 MD を書いて終了（ゲートは走らない）",
    )
    ap.add_argument(
        "--partner",
        default="",
        help="--enqueue 時の partner_or_thread（省略時はパスから推定）",
    )
    ap.add_argument(
        "--force-recheck",
        action="store_true",
        help="重複済みの依頼でも再判定する（--from-inbox 用。履歴に残る）",
    )
    ap.add_argument(
        "--state-path",
        type=Path,
        default=Path(os.environ.get("JARVIS_311_STATE_PATH") or STATE_PATH),
        help="重複排除 state（既定 .jarvis_state/send_gate_311_seen.json）",
    )
    ap.add_argument("--dry-run", action="store_true", help="Slackに投稿しない")
    ap.add_argument("--post", action="store_true", help="NG・要確認を Slack #consult へ投稿（OK は投稿しない）")
    ap.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_CONFIG,
        help="banned_patterns.yaml",
    )
    ap.add_argument(
        "--resolved-to",
        default="",
        help="送信直前の実To（カンマ区切り）。yoritoori dry-run の To を渡す",
    )
    ap.add_argument(
        "--resolved-cc",
        default="",
        help="送信直前の実Cc（カンマ区切り）",
    )
    ap.add_argument(
        "--yoritoori-partner",
        default="",
        help="指定時: yoritoori_send --dry-run で To/Cc を自動取得してからゲート",
    )
    ap.add_argument(
        "--yoritoori-via",
        default="gmail",
        choices=["gmail", "imessage"],
        help="--yoritoori-partner 時の --via（既定 gmail）",
    )
    args = ap.parse_args()
    cfg = apply_personal_overlay(_load_yaml(args.config))

    resolved_to = _parse_email_list(args.resolved_to)
    resolved_cc = _parse_email_list(args.resolved_cc)
    if args.yoritoori_partner.strip():
        try:
            resolved_to, resolved_cc, preview_tail = _yoritoori_preview_recipients(
                args.yoritoori_partner.strip(),
                via=args.yoritoori_via,
            )
            print(f"yoritoori_preview To={resolved_to} Cc={resolved_cc}")
            if not resolved_to:
                print(
                    "⚠ yoritoori dry-run から To を取れませんでした（ゲートは下書きのみ）",
                    file=sys.stderr,
                )
                print(preview_tail[-400:], file=sys.stderr)
        except Exception as e:
            print(f"❌ yoritoori preview 失敗: {e}", file=sys.stderr)
            return 2

    if args.enqueue:
        if not args.draft:
            print("❌ --enqueue には --draft が必要です", file=sys.stderr)
            return 2
        try:
            written = enqueue_request(
                args.draft,
                source=args.source,
                partner_or_thread=args.partner,
            )
        except Exception as e:
            print(f"❌ enqueue 失敗: {e}", file=sys.stderr)
            return 2
        print(f"enqueued={written}")
        return 0

    if args.from_inbox is not None:
        inbox = Path(args.from_inbox).expanduser()
        if not inbox.is_dir():
            print(f"❌ inbox がありません: {inbox}", file=sys.stderr)
            return 2
        mds = _list_inbox_mds(inbox)
        if args.limit and args.limit > 0:
            mds = mds[: args.limit]
        if not mds:
            print(f"inbox に処理対象 MD がありません: {inbox}")
            return 0
        worst = 0
        state_path = args.state_path
        state = _load_state(state_path)
        processed_dir = inbox / "processed"
        processed_dir.mkdir(parents=True, exist_ok=True)
        for md in mds:
            print(f"--- inbox: {md.name}")
            try:
                draft, source = _parse_inbox_md(md)
                # 下書きが消えた／移動済みの受付は error_ へ退避する。
                # 例外のまま落とすと MD が inbox に残り、poll ごとに同じエラーが出続ける。
                if not draft.is_file():
                    raise ValueError(f"下書きがありません: {draft}")
            except ValueError as e:
                print(f"❌ {e}", file=sys.stderr)
                worst = max(worst, 2)
                if not args.keep_inbox:
                    bad = processed_dir / f"error_{md.name}"
                    if bad.exists():
                        bad = (
                            processed_dir
                            / f"error_{md.stem}_{datetime.now().strftime('%H%M%S')}{md.suffix}"
                        )
                    md.rename(bad)
                    print(f"inbox_error={bad}")
                continue
            try:
                body = _read_draft(draft)
                rid = request_id_of(md, source)
                chash = content_hash_of(draft, body)
                # 状態を使うのは --post のときだけ（dry-run が本番の通知を消さないように）
                use_state = bool(args.post)
                dup = (
                    find_duplicate(state, rid, chash)
                    if use_state and not args.force_recheck
                    else ""
                )
                if dup:
                    print(f"重複スキップ: {md.name}（{dup}一致・判定も通知もしない）")
                    if not args.keep_inbox:
                        _move_processed(md, processed_dir)
                    continue
                info: dict[str, Any] = {}
                code = _process_one(
                    draft,
                    source,
                    dry_run=args.dry_run,
                    post=args.post,
                    cfg=cfg,
                    resolved_to=resolved_to or None,
                    resolved_cc=resolved_cc or None,
                    info=info,
                    body=body,
                )
                if use_state and info.get("posted"):
                    record_judged(
                        state, rid, chash, overall=info.get("overall", ""), forced=args.force_recheck
                    )
                    _save_state(state_path, state)
            except DraftNotReady as e:
                # 1 件読めないだけで poll 全体を落とさない。MD は inbox に残し次回読み直す
                print(f"⏳ {e}（inbox に残して次回）", file=sys.stderr)
                worst = max(worst, 1)
                continue
            worst = max(worst, code)
            if not args.keep_inbox:
                _move_processed(md, processed_dir)
        print(f"inbox_done count={len(mds)} worst_exit={worst}")
        return worst

    if not args.draft:
        print("❌ --draft または --from-inbox を指定してください", file=sys.stderr)
        return 2
    return _process_one(
        args.draft.expanduser(),
        args.source,
        dry_run=args.dry_run,
        post=args.post,
        cfg=cfg,
        resolved_to=resolved_to or None,
        resolved_cc=resolved_cc or None,
    )


if __name__ == "__main__":
    raise SystemExit(main())
