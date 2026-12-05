#!/usr/bin/env python3
"""社員ビルダーの変数（profile）を読む共通部品（第2弾 2026-12-06）。

- Git にあるのは見本 config/profile.example.yaml と、このリポの運用値 config/profile.repo.yaml（公開してよい値だけ）。
  個人の値は config/profile.yaml（.gitignore 済み）。読む順は 見本 → 運用値 → profile.yaml（local=True の時だけ）。
- ダッシュの写し（agentTeam.json・agentFlows）は CI と Mac で同じ結果にするため **見本** から作る。
  個人の値（Drive の置き場など、その PC でしか使わない物）は local=True で profile.yaml を重ねて読む。
- リポの URL（repo.web_base／raw_base）は空なら、CI は GITHUB_REPOSITORY、手元は git remote origin から作る。
  直書きしない（他の人のリポでもそのまま動く）。
- 読めない時は推測しないで止める（ProfileError）。
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import Any

import yaml

REPO = Path(__file__).resolve().parents[1]
PROFILE_EXAMPLE = REPO / "config" / "profile.example.yaml"
PROFILE_LOCAL = REPO / "config" / "profile.yaml"
# このリポの運用値（Git に入れる・公開してよい値だけ）。見本の上に重ね、CI と Mac で同じ結果にする（2026-12-06）
PROFILE_REPO = REPO / "config" / "profile.repo.yaml"


class ProfileError(ValueError):
    """profile が読めない・形が違う。値を推測しないで止める。"""


def _read(p: Path) -> dict[str, Any]:
    if not p.is_file():
        raise ProfileError(f"profile が読めません: {p}（値を推測しないで止めます）")
    data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise ProfileError(f"profile の形が違います: {p}")
    return data


def _merge(base: dict[str, Any], over: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        elif v not in (None, ""):
            out[k] = v
    return out


def _github_slug(repo: Path = REPO) -> str:
    """owner/name。CI は GITHUB_REPOSITORY、手元は git remote origin。取れなければ空。"""
    env = os.environ.get("GITHUB_REPOSITORY", "").strip()
    if env:
        return env
    try:
        url = subprocess.run(
            ["git", "-C", str(repo), "remote", "get-url", "origin"],
            capture_output=True, text=True, timeout=5, check=False,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""
    m = re.search(r"github\.com[:/]([^/]+/[^/]+?)(?:\.git)?$", url)
    return m.group(1) if m else ""


def fill_repo_defaults(data: dict[str, Any], repo: Path = REPO) -> dict[str, Any]:
    out = dict(data)
    r = dict(out.get("repo") or {})
    if not r.get("web_base") or not r.get("raw_base"):
        slug = _github_slug(repo)
        if slug:
            r.setdefault("web_base", "")
            r.setdefault("raw_base", "")
            r["web_base"] = r["web_base"] or f"https://github.com/{slug}/blob/main"
            r["raw_base"] = r["raw_base"] or f"https://raw.githubusercontent.com/{slug}/main"
    out["repo"] = r
    return out


def load(path: Path | None = None, *, local: bool = False, repo: Path = REPO) -> dict[str, Any]:
    """path を渡せばそれだけ。既定は見本＋このリポの運用値（profile.repo.yaml）。local=True はさらに profile.yaml を重ねる。"""
    if path is not None:
        data = _read(path)
    else:
        data = _read(PROFILE_EXAMPLE if repo == REPO else repo / "config" / "profile.example.yaml")
        repo_p = PROFILE_REPO if repo == REPO else repo / "config" / "profile.repo.yaml"
        if repo_p.is_file():
            data = _merge(data, _read(repo_p))
        local_p = PROFILE_LOCAL if repo == REPO else repo / "config" / "profile.yaml"
        if local and local_p.is_file():
            data = _merge(data, _read(local_p))
    return fill_repo_defaults(data, repo)


def get(data: dict[str, Any], dotted: str, default: Any = "") -> Any:
    cur: Any = data
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return default
        cur = cur[part]
    return default if cur in (None, "") else cur


def expand_path(value: str) -> Path | None:
    """~ を展開。空なら None（使わない）。"""
    v = (value or "").strip()
    return Path(os.path.expanduser(v)) if v else None
