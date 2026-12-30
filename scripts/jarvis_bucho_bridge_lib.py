"""Jarvis ↔ 部長 Drive ボックス共通（admin 【with Grok bot】）。"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None  # type: ignore

REPO = Path(__file__).resolve().parents[1]

# 部長ボックスは Google Drive 上。launchd から起動した子スクリプト（Todoist inbox apply・
# S9 候補 apply など）は「未ダウンロードのファイルを取りに行く」設定が OFF のままで、
# 読むたびに EDEADLK（Resource deadlock avoided）になっていた。jarvis_cloud_file は
# import 時にこのプロセスの設定を ON にする（9b6d9f43 と同じ対処を部長ブリッジにも。2026-11-14 314）。
try:
    import jarvis_cloud_file as _cloud_file  # noqa: F401,E402

    DATALESS_ON = _cloud_file.enable_dataless_materialization()
except Exception:  # pragma: no cover — 無くても従来どおり動く
    DATALESS_ON = False

CFG_PATH = REPO / "config" / "kurashift_grok_bridge_folders.yaml"
STATE_DIR = REPO / ".jarvis_state"
INBOX_STATE_PATH = STATE_DIR / "grok_bridge_inbox.json"

SKIP_NAME_PREFIXES = ("00_", ".", ".keep")


def load_bridge_cfg() -> dict[str, Any]:
    if yaml is None:
        raise SystemExit("PyYAML required")
    if not CFG_PATH.is_file():
        raise FileNotFoundError(f"missing {CFG_PATH}")
    data = yaml.safe_load(CFG_PATH.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise ValueError("bridge yaml must be a mapping")
    return data


def bridge_root(cfg: dict[str, Any] | None = None) -> Path:
    cfg = cfg or load_bridge_cfg()
    # 別の Mac・別アカウントでは JARVIS_GROK_BRIDGE_ROOT で差し替える（無ければ yaml のまま）
    root = Path(os.environ.get("JARVIS_GROK_BRIDGE_ROOT") or str(cfg.get("local_root") or "")).expanduser()
    if not root.is_dir():
        raise FileNotFoundError(f"bridge root missing: {root}")
    return root


def folder(name: str, cfg: dict[str, Any] | None = None) -> Path:
    """name: inbox_from_grok | outbox_to_grok | shared_working | archive | outbox_to_teams_root"""
    cfg = cfg or load_bridge_cfg()
    folders = cfg.get("folders") or {}
    rel = folders.get(name)
    if not rel:
        raise KeyError(f"folders.{name} missing in bridge yaml")
    p = bridge_root(cfg) / str(rel)
    p.mkdir(parents=True, exist_ok=True)
    return p


def team_folder(team_id: str, cfg: dict[str, Any] | None = None) -> Path:
    """outbox_to_teams/{team_id}/ — L3 部長／統括／天気Bot 用"""
    cfg = cfg or load_bridge_cfg()
    teams = cfg.get("outbox_to_teams") or {}
    rel_name = teams.get(team_id)
    if not rel_name:
        raise KeyError(f"outbox_to_teams.{team_id} missing in bridge yaml")
    root_rel = (cfg.get("folders") or {}).get("outbox_to_teams_root", "outbox_to_teams")
    p = bridge_root(cfg) / str(root_rel) / str(rel_name)
    p.mkdir(parents=True, exist_ok=True)
    return p


def outbox_dir_for_target(target: str, cfg: dict[str, Any] | None = None) -> Path:
    """target → 書込先。hawk=20_outbox_to_grok、他=outbox_to_teams/{team}/"""
    cfg = cfg or load_bridge_cfg()
    targets = cfg.get("targets") or {}
    spec = targets.get(target)
    if not spec:
        raise KeyError(f"targets.{target} missing in bridge yaml")
    folder_key = spec.get("folder")
    if folder_key:
        return folder(str(folder_key), cfg)
    team = spec.get("team")
    if team:
        return team_folder(str(team), cfg)
    raise ValueError(f"targets.{target} has neither folder nor team")


def list_target_ids(cfg: dict[str, Any] | None = None) -> list[str]:
    cfg = cfg or load_bridge_cfg()
    targets = cfg.get("targets") or {}
    return sorted(str(k) for k in targets)


def is_queue_file(path: Path) -> bool:
    if not path.is_file():
        return False
    name = path.name
    if name.startswith(SKIP_NAME_PREFIXES) or name == ".keep.txt":
        return False
    return path.suffix.lower() in {".md", ".txt"}


def list_queue_files(dir_path: Path) -> list[Path]:
    if not dir_path.is_dir():
        return []
    files = [p for p in dir_path.iterdir() if is_queue_file(p)]
    return sorted(files, key=lambda p: p.stat().st_mtime)


def request_max_age_days() -> int:
    """自動で反映する依頼の古さの上限（日）。JARVIS_BUCHO_REQUEST_MAX_AGE_DAYS で変える。0 以下で上限なし。"""
    try:
        return int((os.environ.get("JARVIS_BUCHO_REQUEST_MAX_AGE_DAYS") or "14").strip())
    except ValueError:
        return 14


def is_stale_request(path: Path, *, now: float | None = None) -> bool:
    """古い依頼か（更新時刻で見る）。Drive の写しが戻って 10〜11 月の依頼が受信箱に現れ、
    古い起票が Todoist に入った（2026-12-19）。古い物は自動で反映せず、ファイルは残して人が見る。"""
    days = request_max_age_days()
    if days <= 0:
        return False
    return (time.time() if now is None else now) - path.stat().st_mtime > days * 86400


def sanitize_title(title: str, max_len: int = 60) -> str:
    t = (title or "memo").strip()
    for ch in '/\\:*?"<>|\n\r\t':
        t = t.replace(ch, "_")
    t = "_".join(t.split())
    return (t[:max_len] or "memo").rstrip("._")
