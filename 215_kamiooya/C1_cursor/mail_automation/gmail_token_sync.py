#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Gmail のトークンファイル保存後、バックアップ先と GitHub Actions の Secret を自動で揃える。

- token.json / token_estate.json / token_m19m.json / token_livingsupport.json 等について、git-repos の 1b と OneDrive 215 の同フォルダへ相互ミラー
- GITHUB_GMAIL_SECRET_REPO と gh CLI が使えるとき、保存したファイルが token.json または token_m19m.json の場合のみ GMAIL_TOKEN_B64 を更新（estate 単体の更新で Secret を潰さない）
- token_estate.json が 215 フルスコープのとき、別途 GMAIL_ESTATE_TOKEN_B64 を project-GE へ追従
  （失敗しても呼び出し元の送信は止めない）

無効化:
  GMAIL_TOKEN_SYNC_DISABLE=1  … ミラー・GitHub 更新の両方をスキップ
  GMAIL_TOKEN_SKIP_GITHUB_SYNC=1 … GitHub だけスキップ（OneDrive 等は実施）
  GMAIL_ESTATE_TOKEN_SKIP_GITHUB_SYNC=1 … estate → GMAIL_ESTATE_TOKEN_B64 だけオフ
追加ミラー（任意）:
  GMAIL_TOKEN_EXTRA_MIRRORS=/path/a/token.json,/path/b/token.json
"""

from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path


def _truthy_env(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


def _manual_gitrepos() -> Path:
    return Path.home() / "git-repos/215_kamiooya/C1_cursor/1b_Cursorマニュアル"


def _manual_onedrive() -> Path:
    return (
        Path.home()
        / "Library/CloudStorage/OneDrive-個人用/215_神・大家さん倶楽部/C1_cursor/1b_Cursorマニュアル"
    )


def _gitrepos_token_path() -> Path:
    return _manual_gitrepos() / "token.json"


def _onedrive_token_path() -> Path:
    return _manual_onedrive() / "token.json"


def _extra_mirror_paths() -> list[Path]:
    raw = os.environ.get("GMAIL_TOKEN_EXTRA_MIRRORS", "").strip()
    if not raw:
        return []
    return [Path(p.strip()) for p in raw.split(",") if p.strip()]


def _mirror_targets_for_primary(primary: Path) -> list[Path]:
    primary = primary.resolve()
    targets: list[Path] = []
    gr = _gitrepos_token_path().resolve()
    od = _onedrive_token_path().resolve()

    # git-repos 側が更新された → OneDrive へ（親フォルダがあれば）
    if gr == primary and od.parent.is_dir():
        targets.append(od)

    # OneDrive 側が更新された → git-repos へ（親フォルダがあれば）
    if od == primary and gr.parent.is_dir():
        targets.append(gr)

    gr_m = _manual_gitrepos()
    od_m = _manual_onedrive()
    for name in ("token_estate.json", "token_m19m.json", "token_livingsupport.json", "token_chk59.json"):
        gr_f = (gr_m / name).resolve()
        od_f = (od_m / name).resolve()
        if primary == gr_f and od_m.is_dir():
            targets.append(od_m / name)
        if primary == od_f and gr_m.is_dir():
            targets.append(gr_m / name)

    for p in _extra_mirror_paths():
        if p.resolve() != primary:
            p.parent.mkdir(parents=True, exist_ok=True)
            targets.append(p)

    # 重複除去（順序維持）
    seen: set[Path] = set()
    out: list[Path] = []
    for t in targets:
        tr = t.resolve()
        if tr not in seen:
            seen.add(tr)
            out.append(t)
    return out


def sync_token_mirrors(
    primary_token_file: Path,
    *,
    log_prefix: str = "📎 Gmail token",
    skip_github: bool = False,
) -> None:
    """
    primary_token_file に書き込んだ直後に呼ぶ。ミラー先へ copy2、必要なら gh で Secret 更新。
    skip_github: True のときファイルコピーのみ（refresh_token_and_update_github_secret 等で API 更新する場合）
    """
    if _truthy_env("GMAIL_TOKEN_SYNC_DISABLE"):
        return

    primary = primary_token_file.resolve()
    if not primary.is_file():
        return

    targets = _mirror_targets_for_primary(primary)
    for dest in targets:
        try:
            shutil.copy2(primary, dest)
            print(f"{log_prefix}: ミラーしました → {dest}", file=sys.stderr)
        except OSError as e:
            print(f"{log_prefix}: ミラー失敗 {dest}: {e}", file=sys.stderr)

    if skip_github or _truthy_env("GMAIL_TOKEN_SKIP_GITHUB_SYNC"):
        # admin → Vercel は GitHub スキップ時も実施（別系統）。estate Secret はスキップに従う
        _maybe_sync_admin_to_vercel(primary)
        return

    # GitHub Actions（いけとも AI ニュース等）は m19m 系トークンを想定。estate だけの再保存で GMAIL_TOKEN_B64 を潰さない
    if primary.name in ("token.json", "token_m19m.json") and shutil.which("gh") is not None:
        repo = os.environ.get("GITHUB_GMAIL_SECRET_REPO", "m19mhrts83-cyber/DX-_-").strip()
        if "/" in repo:
            token_b64 = base64.b64encode(primary.read_bytes()).decode("ascii").replace("\n", "")
            try:
                proc = subprocess.run(
                    ["gh", "secret", "set", "GMAIL_TOKEN_B64", "--repo", repo],
                    input=token_b64,
                    capture_output=True,
                    text=True,
                    timeout=120,
                )
                if proc.returncode == 0:
                    print(
                        f"{log_prefix}: GitHub Secret GMAIL_TOKEN_B64 を更新しました（{repo}）",
                        file=sys.stderr,
                    )
                else:
                    err = (proc.stderr or proc.stdout or "").strip()
                    print(
                        f"{log_prefix}: gh secret set 失敗（exit {proc.returncode}）{': ' + err if err else ''}",
                        file=sys.stderr,
                    )
            except (subprocess.TimeoutExpired, OSError) as e:
                print(f"{log_prefix}: gh 実行エラー: {e}", file=sys.stderr)

    _maybe_sync_estate_to_github(primary, log_prefix=log_prefix)
    _maybe_sync_admin_to_vercel(primary)


def _maybe_sync_estate_to_github(primary: Path, *, log_prefix: str) -> None:
    """token_estate.json が 215 フルスコープのとき GMAIL_ESTATE_TOKEN_B64 を追従。

    失敗しても例外を上げない（送信・再同意の本線を止めない）。
    """
    if primary.name != "token_estate.json":
        return
    if _truthy_env("GMAIL_ESTATE_TOKEN_SKIP_GITHUB_SYNC"):
        return
    if _truthy_env("GMAIL_TOKEN_SYNC_DISABLE"):
        return

    try:
        data = json.loads(primary.read_text(encoding="utf-8"))
    except Exception as e:
        print(f"{log_prefix}: estate Secret スキップ（読取失敗: {e}）", file=sys.stderr)
        return

    # gmail_api_scopes は 1b 配下。mail_automation から相対で import
    try:
        manual = Path(__file__).resolve().parent.parent / "1b_Cursorマニュアル"
        if str(manual) not in sys.path:
            sys.path.insert(0, str(manual))
        from gmail_api_scopes import token_satisfies_215_scopes  # noqa: WPS433
    except Exception as e:
        print(f"{log_prefix}: estate Secret スキップ（scopes 判定不可: {e}）", file=sys.stderr)
        return

    if not token_satisfies_215_scopes(data):
        print(
            f"{log_prefix}: estate Secret スキップ（send 等不足・フル再同意後に追従）",
            file=sys.stderr,
        )
        return

    if shutil.which("gh") is None:
        print(f"{log_prefix}: estate Secret スキップ（gh なし）", file=sys.stderr)
        return

    # いけとも DX-_- の GMAIL_TOKEN_B64 とは別。既定は project-GE（KURASHIFT / Cloud 送信）
    repo = os.environ.get(
        "GITHUB_GMAIL_ESTATE_SECRET_REPO", "m19mhrts83-cyber/project-GE"
    ).strip()
    if "/" not in repo:
        return

    token_b64 = base64.b64encode(primary.read_bytes()).decode("ascii").replace("\n", "")
    try:
        proc = subprocess.run(
            ["gh", "secret", "set", "GMAIL_ESTATE_TOKEN_B64", "--repo", repo],
            input=token_b64,
            capture_output=True,
            text=True,
            timeout=120,
        )
        if proc.returncode == 0:
            print(
                f"{log_prefix}: GitHub Secret GMAIL_ESTATE_TOKEN_B64 を更新しました（{repo}）",
                file=sys.stderr,
            )
        else:
            err = (proc.stderr or proc.stdout or "").strip()
            print(
                f"{log_prefix}: GMAIL_ESTATE_TOKEN_B64 更新失敗（exit {proc.returncode}）"
                f"{': ' + err if err else ''} ※送信は続行可",
                file=sys.stderr,
            )
    except (subprocess.TimeoutExpired, OSError) as e:
        print(
            f"{log_prefix}: GMAIL_ESTATE_TOKEN_B64 gh エラー: {e} ※送信は続行可",
            file=sys.stderr,
        )


def _maybe_sync_admin_to_vercel(primary: Path) -> None:
    """token_livingsupport.json 更新時のみ admin → Vercel 投影。"""
    if primary.name != "token_livingsupport.json":
        return
    if _truthy_env("GMAIL_ADMIN_TOKEN_VERCEL_SYNC_DISABLE"):
        return
    try:
        # scripts は git-repos 直下。mail_automation から相対で辿る
        sync_script = (
            Path(__file__).resolve().parents[3] / "scripts" / "jarvis_gmail_admin_token_to_vercel.py"
        )
        # Path: …/215_kamiooya/C1_cursor/mail_automation → parents[3]=git-repos? 
        # mail_automation parents: 0=mail_automation, 1=C1_cursor, 2=215_kamiooya, 3=git-repos ✓
        if not sync_script.is_file():
            sync_script = Path.home() / "git-repos/scripts/jarvis_gmail_admin_token_to_vercel.py"
        if not sync_script.is_file():
            print("📎 Gmail admin token → Vercel: スクリプト未検出", file=sys.stderr)
            return
        py = Path("/Users/matsunomasaharu2/selenium_env/venv/bin/python")
        exe = str(py if py.is_file() else sys.executable)
        proc = subprocess.run(
            [exe, str(sync_script), "--token", str(primary)],
            capture_output=True,
            text=True,
            timeout=180,
            cwd=str(Path.home() / "git-repos"),
        )
        # 子の stderr を中継（値は子が出さない）
        if proc.stderr:
            sys.stderr.write(proc.stderr)
        if proc.returncode != 0 and proc.stdout:
            sys.stderr.write(proc.stdout[:500])
    except (subprocess.TimeoutExpired, OSError) as e:
        print(f"📎 Gmail admin token → Vercel: FAIL {e}", file=sys.stderr)


def _narrows_saved_token(token_path: Path, creds_json: str) -> bool:
    """同じ refresh_token のまま scopes が減る保存なら True（狭い access token で上書きしない）。"""
    try:
        new = json.loads(creds_json)
        old = json.loads(token_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not new.get("refresh_token") or new.get("refresh_token") != old.get("refresh_token"):
        return False

    def scopes(d: dict) -> set[str]:
        raw = d.get("scopes") or []
        return set(raw.split() if isinstance(raw, str) else raw)

    return bool(scopes(new)) and not scopes(old) <= scopes(new)


def save_token_json_and_sync(token_path: Path, creds_json: str, *, log_prefix: str = "📎 Gmail token") -> None:
    """token を保存してからミラー・GitHub 更新。許可が減る保存はしない。"""
    if _narrows_saved_token(token_path, creds_json):
        print(
            f"{log_prefix}: 保存しません（今の token より許可が狭い）→ {token_path.name}",
            file=sys.stderr,
        )
        return
    token_path.parent.mkdir(parents=True, exist_ok=True)
    token_path.write_text(creds_json, encoding="utf-8")
    sync_token_mirrors(token_path, log_prefix=log_prefix)
