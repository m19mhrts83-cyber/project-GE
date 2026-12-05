#!/usr/bin/env python3
"""Shared paths/config for NotebookLM Studio automation (separate from MCP)."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

import yaml

REPO = Path(__file__).resolve().parents[1]
CFG_PATH = REPO / "config" / "notebooklm_studio.yaml"
SELECTORS_PATH = REPO / "config" / "notebooklm_studio_selectors.yaml"
STATE_PATH = REPO / ".jarvis_state" / "notebooklm_studio_run.json"

PROFILE_MCP = Path.home() / "Library/Application Support/notebooklm-mcp/chrome_profile"
STATE_MCP = Path.home() / "Library/Application Support/notebooklm-mcp/browser_state"
PROFILE_STUDIO = Path.home() / "Library/Application Support/notebooklm-studio/chrome_profile"
STATE_STUDIO = Path.home() / "Library/Application Support/notebooklm-studio/browser_state"


def expand(p: str | Path) -> Path:
    return Path(os.path.expanduser(str(p))).resolve()


def load_cfg() -> dict[str, Any]:
    return yaml.safe_load(CFG_PATH.read_text(encoding="utf-8")) or {}


def load_selectors() -> dict[str, Any]:
    if not SELECTORS_PATH.is_file():
        return {}
    return yaml.safe_load(SELECTORS_PATH.read_text(encoding="utf-8")) or {}


def save_selectors(data: dict[str, Any]) -> None:
    SELECTORS_PATH.write_text(
        yaml.safe_dump(data, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )


def profile_paths(kind: str) -> tuple[Path, Path]:
    """kind: mcp | studio"""
    if kind == "studio":
        return PROFILE_STUDIO, STATE_STUDIO
    return PROFILE_MCP, STATE_MCP


def resolve_notebook_url(cfg: dict[str, Any], url: str | None, key: str | None) -> str:
    if url and str(url).strip():
        return str(url).strip()
    if key:
        notebooks = cfg.get("notebooks") or {}
        if key in notebooks:
            # キー指定時は当該ノートの url のみ（空なら default に落とさない）
            return str((notebooks.get(key) or {}).get("url") or "").strip()
    return str(cfg.get("default_notebook_url") or "").strip()


def resolve_notebook_meta(cfg: dict[str, Any], key: str | None) -> dict[str, Any]:
    if not key:
        return {}
    return dict((cfg.get("notebooks") or {}).get(key) or {})


def resolve_drive_out(cfg: dict[str, Any], folder: str | None = None) -> Path:
    root = expand(cfg.get("drive_root") or "")
    sub = folder or cfg.get("default_drive_folder") or ""
    out_sub = cfg.get("output_subdir") or "★アウトプット"
    return root / sub / out_sub


def write_run_state(payload: dict[str, Any]) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def extract_prompt_section(text: str, section: str) -> str:
    """
    section: info | slides | full
    Looks for markdown fences under ①/インフォ or ②/スライド headings.
    """
    section = (section or "full").lower().strip()
    if section in ("full", "all", ""):
        return text.strip()

    # Prefer fenced blocks after markers
    markers_info = (
        r"①\s*インフォ",
        r"##\s*①",
        r"インフォグラフィック修正",
        r"prompt-section:\s*info",
    )
    markers_slides = (
        r"②\s*スライド",
        r"##\s*②",
        r"スライド修正",
        r"prompt-section:\s*slides",
    )
    markers = markers_info if section in ("info", "infographic", "インフォ") else markers_slides

    # Safer: find marker then next fence
    for mpat in markers:
        m = re.search(mpat, text, re.I)
        if not m:
            continue
        after = text[m.end() :]
        fm = re.search(r"```(?:\w+)?\n(.*?)```", after, re.S)
        if fm:
            return fm.group(1).strip()
    # Fallback: whole file
    return text.strip()


def extract_slide_page_prompt(text: str, page_num: int) -> str:
    """Extract a single ### Slide N block from slides section (or full text)."""
    slides = extract_prompt_section(text, "slides")
    pat = rf"###\s*Slide\s*{page_num}\s*[:：].*?(?=###\s*Slide\s*\d+|#\s*NG|\Z)"
    m = re.search(pat, slides, re.S | re.I)
    if not m:
        # fallback: Japanese スライドN
        pat2 = rf"スライド\s*{page_num}\s*[:：].*?(?=スライド\s*\d+|#\s*NG|\Z)"
        m = re.search(pat2, slides, re.S | re.I)
    if not m:
        raise ValueError(f"slide_page_prompt_not_found:{page_num}")
    body = m.group(0).strip()
    # Wrap as focused revision instruction
    return (
        f"このスライド（Slide {page_num}）だけを次の指示どおりに修正してください。"
        f"他のスライドは変えないでください。スタイル（いけともゆるキャラ／白背景／水彩／細いペン線）は維持。\n\n"
        f"{body}"
    )


def first_match(page, selectors: list[str], timeout_ms: int = 2000):
    """Return first visible locator or None."""
    for sel in selectors or []:
        try:
            loc = page.locator(sel)
            if loc.count() == 0:
                continue
            target = loc.first
            if target.is_visible(timeout=timeout_ms):
                return target, sel
        except Exception:
            continue
    return None, None


# ---------------------------------------------------------------------------
# ブラウザの出し方（2026-12-05 松野さん: 自動作業は裏で・前面に出さない）
#   headless  … 画面に出さない（既定）。2026-12-05 に Studio 表示まで確認済み
#   offscreen … headless を Google に弾かれた時の逃げ道。窓を画面外に置く
#   headed    … ログインのやり直しなど、人が画面を見る時だけ明示で使う
# 既定は環境変数 NOTEBOOKLM_BROWSER_DISPLAY で変えられる（無ければ headless）。
# bring_to_front / activate は呼ばない。
# ---------------------------------------------------------------------------
DISPLAY_MODES = ("headless", "offscreen", "headed")
DISPLAY_ENV = "NOTEBOOKLM_BROWSER_DISPLAY"
OFFSCREEN_POSITION = "-32000,-32000"
CHROME_INFO_PLIST = Path("/Applications/Google Chrome.app/Contents/Info.plist")


def default_display() -> str:
    v = (os.environ.get(DISPLAY_ENV) or "").strip().lower()
    return v if v in DISPLAY_MODES else "headless"


def add_display_args(ap, *, help_suffix: str = "") -> None:
    """--display / --headed / --headless / --offscreen を argparse に足す。

    既存の呼び出し（--headless・引数なし）はそのまま動く。--headed は明示時だけ前面に出す。
    """
    g = ap.add_argument_group("ブラウザの出し方")
    g.add_argument(
        "--display",
        choices=DISPLAY_MODES,
        default=None,
        help=f"headless（既定）| offscreen（画面外）| headed（前面・人が見る時だけ）{help_suffix}",
    )
    g.add_argument("--headed", action="store_true", help="前面に出す（ログインなど人が見る時だけ）")
    g.add_argument("--headless", action="store_true", help="画面に出さない（既定）")
    g.add_argument("--offscreen", action="store_true", help="窓を画面外に置く（headless が弾かれた時）")


def resolve_display(args) -> str:
    if getattr(args, "display", None):
        return args.display
    if getattr(args, "headed", False):
        return "headed"
    if getattr(args, "offscreen", False):
        return "offscreen"
    if getattr(args, "headless", False):
        return "headless"
    return default_display()


def _chrome_major_version() -> str | None:
    try:
        import plistlib

        with CHROME_INFO_PLIST.open("rb") as f:
            ver = str(plistlib.load(f).get("CFBundleShortVersionString") or "")
        major = ver.split(".")[0]
        return major if major.isdigit() else None
    except Exception:
        return None


def display_launch_kwargs(display: str, extra_args: list[str] | None = None) -> dict[str, Any]:
    """launch_persistent_context に渡す headless / args / user_agent を返す。"""
    if display not in DISPLAY_MODES:
        raise ValueError(f"unknown display: {display}")
    args = list(extra_args or [])
    kw: dict[str, Any] = {"headless": display == "headless"}
    if display == "headless":
        # UA の「HeadlessChrome」で弾かれないよう、通常の Chrome と同じ表記にそろえる
        major = _chrome_major_version()
        if major:
            kw["user_agent"] = (
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                f"(KHTML, like Gecko) Chrome/{major}.0.0.0 Safari/537.36"
            )
    elif display == "offscreen":
        args.append(f"--window-position={OFFSCREEN_POSITION}")
    kw["args"] = args
    return kw
