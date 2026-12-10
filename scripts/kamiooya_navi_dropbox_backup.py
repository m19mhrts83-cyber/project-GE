#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""神大家AIナビのプログラム一式を、運営と共有の Dropbox へ書き出す（毎週・最新1回分だけ）。

12/9 第5回運営協議の決定「AIナビのプログラムは WeStudy と同じ Dropbox に置く」の実装（2026-12-11）。
WeStudy 週次バックアップ（scripts/westudy_html_backup.py --export-source）と同じ作り。

流れ:
  1. git fetch して config の ref（origin/main）を git archive で一時フォルダへ取り出す（手元の未コミット物は入らない）
  2. config の exclude（.env 類・鍵・会員データ・node_modules・ログ等）を取り除く
  3. 秘密らしい文字列・会員情報らしいもの（メール・電話番号の形）を走査する。
     1件でも出たら Dropbox には置かずに終了コード 3 で止める（報告はファイル名と件数だけ。値は出さない）
  4. VERSION.txt（コミット・日時・含めたパス一覧）を書く
  5. Dropbox の <dest_root>/01_ソースコード.new へ写し終えてから、前回分と入れ替える（失敗時は前回分が残る）

実行例:
  python3 scripts/kamiooya_navi_dropbox_backup.py --dry-run   # 書き出しと走査だけ（Dropbox に触れない）
  python3 scripts/kamiooya_navi_dropbox_backup.py             # 本番
"""

from __future__ import annotations

import argparse
import base64
import fnmatch
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

REPO = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = REPO / "config" / "kamiooya_navi_dropbox_backup.yaml"


def log(msg: str) -> None:
    print(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}", flush=True)


def load_config(path: Path) -> dict[str, Any]:
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


# ---------------------------------------------------------------- 取り出し


def git(*args: str) -> str:
    return subprocess.run(["git", "-C", str(REPO), *args], check=True, capture_output=True, text=True).stdout


def extract_ref(ref: str, include: list[str], out: Path) -> str:
    """ref の include パスを out へ取り出す。返り値はコミット（短縮なし）。"""
    commit = git("rev-parse", "--verify", f"{ref}^{{commit}}").strip()
    missing = [p for p in include if not git("ls-tree", "--name-only", commit, "--", p).strip()]
    if missing:
        raise FileNotFoundError("ref に無いパス: " + ", ".join(missing))
    proc = subprocess.run(
        ["git", "-C", str(REPO), "archive", "--format=tar", commit, "--", *include],
        check=True, capture_output=True,
    )
    tar_path = out.parent / "archive.tar"
    tar_path.write_bytes(proc.stdout)
    with tarfile.open(tar_path) as tf:
        if hasattr(tarfile, "data_filter"):
            tf.extractall(out, filter="data")
        else:  # Python 3.11 以前（macOS の /usr/bin/python3 など）。中身は自分のリポジトリの git archive
            tf.extractall(out)
    tar_path.unlink()
    return commit


def is_excluded(rel: str, patterns: list[str]) -> bool:
    parts = rel.split("/")
    for pat in patterns:
        if fnmatch.fnmatch(rel, pat) or any(fnmatch.fnmatch(part, pat) for part in parts):
            return True
    return False


def prune(root: Path, patterns: list[str]) -> int:
    """exclude に当たるファイル・フォルダを消す。消した数（ファイル）を返す。"""
    removed = 0
    for p in sorted(root.rglob("*"), key=lambda x: len(x.parts), reverse=True):
        if not p.exists() and not p.is_symlink():
            continue
        rel = p.relative_to(root).as_posix()
        if p.is_symlink():
            p.unlink()  # 共有フォルダにリンクは置かない
            removed += 1
        elif is_excluded(rel, patterns):
            if p.is_dir():
                removed += sum(1 for x in p.rglob("*") if x.is_file())
                shutil.rmtree(p)
            else:
                p.unlink()
                removed += 1
    for d in sorted((x for x in root.rglob("*") if x.is_dir()), key=lambda x: len(x.parts), reverse=True):
        if not any(d.iterdir()):
            d.rmdir()
    return removed


# ---------------------------------------------------------------- 走査

SECRET_PATTERNS: dict[str, re.Pattern[str]] = {
    "private_key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "anthropic_or_openai_key": re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_\-]{20,}"),
    "aws_access_key": re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    "github_token": re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}|\bgithub_pat_[A-Za-z0-9_]{30,}"),
    "slack_token": re.compile(r"\bxox[abposr]-[A-Za-z0-9\-]{10,}"),
    "slack_webhook": re.compile(r"hooks\.slack\.com/(?:services|workflows|triggers)/[A-Za-z0-9/_\-]+"),
    "discord_webhook": re.compile(r"discord(?:app)?\.com/api/webhooks/\d+/[A-Za-z0-9_\-]+"),
    "google_api_key": re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b"),
    "gas_webapp_url": re.compile(r"script\.google\.com/macros/s/[A-Za-z0-9_\-]{20,}"),
    "supabase_secret_key": re.compile(r"\bsb_secret_[A-Za-z0-9_\-]{10,}"),
    "stripe_key": re.compile(r"\b(?:sk|rk)_live_[A-Za-z0-9]{10,}"),
    "jwt": re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}"),
    # password = "....." の形（環境変数の参照・空・例示は除く。下の looks_placeholder で判定）
    "password_literal": re.compile(
        r"""(?i)\b(?:password|passwd|pwd|secret|api[_-]?key|access[_-]?token|auth[_-]?token)\b["']?\s*[:=]\s*["']([^"'\s]{8,})["']"""
    ),
}

PERSONAL_PATTERNS: dict[str, re.Pattern[str]] = {
    "email": re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}"),
    "phone": re.compile(r"(?<![\d\-])0\d{1,4}-\d{1,4}-\d{3,4}(?![\d\-])|(?<!\d)0[5789]0\d{8}(?!\d)"),
}

# 例示用・仕組み用で、人の連絡先ではないメールの領域
EMAIL_SAFE_DOMAINS = (
    "example.com", "example.org", "example.net", "example.jp", "example.co.jp", "test.com", "test", "localhost",
    "users.noreply.github.com", "noreply.github.com", "anthropic.com",
)
EMAIL_SAFE_LOCAL = ("noreply", "no-reply", "user", "test", "foo", "bar", "you", "your", "name", "xxx", "dummy", "sample")
# コードによく出る、メールの形をした別物（npm の scope@version、画像の @2x など）
EMAIL_FALSE_SUFFIX = (".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".js", ".mjs", ".ts", ".css", ".json", ".map")

PLACEHOLDER_HINTS = ("example", "your", "xxx", "dummy", "sample", "changeme", "placeholder", "__", "${", "{{", "<", "env", "process", "deno", "redacted", "****", "fixture", "never-", "fake", "mock")
TEXT_SUFFIX_MAX_BYTES = 20 * 1024 * 1024


def fingerprint(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]


def jwt_role(token: str) -> str:
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        return str(json.loads(base64.urlsafe_b64decode(payload)).get("role") or "")
    except Exception:
        return ""


def looks_placeholder(value: str) -> bool:
    v = value.lower()
    return any(h in v for h in PLACEHOLDER_HINTS) or len(set(v)) <= 3


def email_is_safe(addr: str) -> bool:
    a = addr.lower()
    local, _, domain = a.partition("@")
    if a.endswith(EMAIL_FALSE_SUFFIX) or re.fullmatch(r"\d+(\.\d+)*", domain.split(".")[0] or ""):
        return True
    if domain in EMAIL_SAFE_DOMAINS or any(domain.endswith("." + d) for d in EMAIL_SAFE_DOMAINS):
        return True
    return local in EMAIL_SAFE_LOCAL


def scan_text(text: str, allow: set[str]) -> dict[str, int]:
    """種類ごとの件数（許可済み・例示・公開用 anon 鍵は数えない）。値は返さない。"""
    hits: dict[str, int] = {}

    def add(kind: str, value: str) -> None:
        if fingerprint(value) in allow:
            return
        hits[kind] = hits.get(kind, 0) + 1

    for kind, pat in SECRET_PATTERNS.items():
        for m in pat.finditer(text):
            value = m.group(1) if pat.groups else m.group(0)
            if kind == "jwt" and jwt_role(value) == "anon":
                continue  # Supabase の anon 鍵は画面に埋める公開用
            if kind == "password_literal" and looks_placeholder(value):
                continue
            add(kind, value)
    for m in PERSONAL_PATTERNS["email"].finditer(text):
        if not email_is_safe(m.group(0)):
            add("email", m.group(0).lower())
    for m in PERSONAL_PATTERNS["phone"].finditer(text):
        add("phone", m.group(0))
    return hits


def scan_tree(root: Path, allow: set[str]) -> dict[str, dict[str, int]]:
    """ファイル（相対パス）→ 種類 → 件数。出なかったファイルは入れない。"""
    result: dict[str, dict[str, int]] = {}
    for p in sorted(root.rglob("*")):
        if not p.is_file() or p.stat().st_size > TEXT_SUFFIX_MAX_BYTES:
            continue
        raw = p.read_bytes()
        if b"\0" in raw[:8192]:
            # 文字でないファイル（画像など）は中身を読まないが、残っていれば名前で気づけるよう記録
            result.setdefault(p.relative_to(root).as_posix(), {})["binary"] = 1
            continue
        hits = scan_text(raw.decode("utf-8", errors="replace"), allow)
        if hits:
            result[p.relative_to(root).as_posix()] = hits
    return result


# ---------------------------------------------------------------- 置き場所へ


def write_version(root: Path, commit: str, ref: str, include: list[str], removed: int) -> None:
    files = sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())
    size = sum((root / f).stat().st_size for f in files)
    lines = [
        f"書き出し: {datetime.now().strftime('%Y-%m-%d %H:%M')}",
        f"元リポジトリのコミット: {commit[:8]}（{ref}・{commit}）",
        f"ファイル数: {len(files)}（容量 {size / 1024 / 1024:.1f} MB。除外 {removed} ファイル）",
        "含めたパス:",
        *[f"  {p}" for p in include],
        "",
        "ファイル:",
        *[f"  {f}" for f in files],
    ]
    (root / "VERSION.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")


def swap_into(dest_root: Path, name: str, staged: Path) -> Path:
    """staged を dest_root/name.new へ写し終えてから、前回分と入れ替える。"""
    dest_root.mkdir(parents=True, exist_ok=True)
    final = dest_root / name
    new = dest_root / f"{name}.new"
    old = dest_root / f"{name}.old"
    for leftover in (new, old):
        if leftover.exists():
            shutil.rmtree(leftover)
    shutil.copytree(staged, new)
    if final.exists():
        final.rename(old)
    new.rename(final)
    if old.exists():
        shutil.rmtree(old)
    return final


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    ap.add_argument("--ref", help="config の ref を上書き（例: HEAD）")
    ap.add_argument("--no-fetch", action="store_true", help="git fetch しない")
    ap.add_argument("--dry-run", action="store_true", help="取り出しと走査だけ。Dropbox に触れない")
    ap.add_argument("--keep", type=Path, help="取り出した一式をここに残す（確認用）")
    args = ap.parse_args(argv)

    cfg = load_config(args.config)
    ref = args.ref or cfg.get("ref") or "origin/main"
    include = list(cfg.get("include") or [])
    exclude = list(cfg.get("exclude") or [])
    allow = {str(x) for x in (cfg.get("allow_sha256_16") or [])}
    dest_root = Path(os.path.expanduser(str(cfg["dest_root"])))
    name = str(cfg.get("source_dir_name") or "01_ソースコード")

    if not args.no_fetch and ref.startswith("origin/"):
        branch = ref.split("/", 1)[1]
        log(f"git fetch origin {branch}")
        subprocess.run(["git", "-C", str(REPO), "fetch", "--quiet", "origin", branch], check=True)

    with tempfile.TemporaryDirectory(prefix="kamiooya_navi_backup_") as tmp:
        staged = Path(tmp) / name
        staged.mkdir()
        commit = extract_ref(ref, include, staged)
        removed = prune(staged, exclude)
        log(f"{ref} = {commit[:8]} を取り出し（除外 {removed} ファイル）")

        found = scan_tree(staged, allow)
        if found:
            total = sum(sum(v.values()) for v in found.values())
            log(f"止めました: 秘密・会員情報らしいものが {len(found)} ファイル・{total} 件（Dropbox には置いていません）")
            for rel, kinds in found.items():
                log("  " + rel + "  " + ", ".join(f"{k} {n}" for k, n in sorted(kinds.items())))
            return 3
        log("走査: 秘密・会員情報らしいものは 0 件")

        write_version(staged, commit, ref, include, removed)
        if args.keep:
            if args.keep.exists():
                shutil.rmtree(args.keep)
            shutil.copytree(staged, args.keep)
            log(f"確認用に残した: {args.keep}")
        if args.dry_run:
            log("dry-run: Dropbox には書いていません")
            return 0

        final = swap_into(dest_root, name, staged)
        readme = cfg.get("readme")
        if readme:
            try:  # 書き出した版の README を使う（まだ main に無い時だけ手元のもの）
                readme_text = git("show", f"{commit}:{readme}")
            except subprocess.CalledProcessError:
                readme_text = (REPO / str(readme)).read_text(encoding="utf-8")
            if scan_text(readme_text, allow):
                log("止めました: README に秘密・会員情報らしいものがある（README は更新していません）")
                return 3
            (dest_root / "README.md").write_text(readme_text, encoding="utf-8")
        n = sum(1 for p in final.rglob("*") if p.is_file())
        log(f"書き出し完了: {final}（{n} ファイル・{commit[:8]}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
