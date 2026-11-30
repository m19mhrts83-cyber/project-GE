# -*- coding: utf-8 -*-
"""公開リポに置かない設定（YAML・*.private.json）を読む（実値は非公開リポ project-GE-private の同じ相対パス）。

探す順: この checkout の同じ相対パス（Mac では private_data_sync.py が戻した ignore 済みファイル）
→ 非公開リポの clone（PRIVATE_DATA_REPO_DIR または既定の場所。作業ツリーから動かすとき用）。
どちらにも無い・中身が空のときは、既定値で続けずに止める（誤った結果を保存・反映しないため）。
公開側の *.example.yaml は書き方の見本で、読み込み先にはしない。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from private_data_sync import private_dir

REPO = Path(__file__).resolve().parents[1]
EXIT_CODE = 2
OWNER_CONTACT_REL = "config/owner_contact.private.json"
TRANSFER_AMOUNTS_REL = "config/kurashift_transfer_amounts.private.yaml"


class PrivateConfigError(RuntimeError):
    """非公開の設定ファイルが読めない。呼び出し側は EXIT_CODE で終わる。"""


def resolve(rel: str, repo: Path = REPO) -> Path:
    for base in (repo, private_dir()):
        path = base / rel
        if path.is_file():
            return path
    raise PrivateConfigError(
        f"{rel} がありません。非公開リポ project-GE-private を pull してから "
        "python scripts/private_data_sync.py restore を実行してください"
    )


def load_units_yaml(rel: str, repo: Path = REPO) -> dict[str, Any]:
    """units（1件以上の一覧）を持つ設定 YAML を読む。"""
    path = resolve(rel, repo)
    try:
        import yaml
    except ImportError as e:
        raise PrivateConfigError("PyYAML が必要です") from e
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as e:
        # 例外の本文には中身の行が入るので、ログに出さない
        raise PrivateConfigError(f"{rel} を YAML として読めません") from e
    if not isinstance(data, dict) or not isinstance(data.get("units"), list) or not data["units"]:
        raise PrivateConfigError(f"{rel} の units が空です")
    return data


def owner_mobile(repo: Path = REPO) -> str:
    """松野さんの携帯番号（署名・案内文用）。公開リポには書かない。"""
    path = resolve(OWNER_CONTACT_REL, repo)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise PrivateConfigError(f"{OWNER_CONTACT_REL} を JSON として読めません") from e
    value = str(data.get("mobile") or "").strip() if isinstance(data, dict) else ""
    if not value:
        raise PrivateConfigError(f"{OWNER_CONTACT_REL} の mobile が空です")
    return value


def transfer_amounts(rail_id: str, repo: Path = REPO) -> dict[str, int]:
    """送金アシストの既定の金額と残す下限（円）。片方でも欠ければ止める（0 や既定値で送らない）。"""
    path = resolve(TRANSFER_AMOUNTS_REL, repo)
    try:
        import yaml
    except ImportError as e:
        raise PrivateConfigError("PyYAML が必要です") from e
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        row = data["rails"][rail_id]
        amount, floor = row["amount_jpy"], row["keep_floor_jpy"]
    except (OSError, yaml.YAMLError, KeyError, TypeError) as e:
        raise PrivateConfigError(f"{TRANSFER_AMOUNTS_REL} に {rail_id} の金額がありません") from e
    valid = all(type(v) is int for v in (amount, floor)) and amount > 0 and floor >= 0
    if not valid:
        raise PrivateConfigError(f"{TRANSFER_AMOUNTS_REL} の {rail_id} の金額が不正です")
    return {"amount_jpy": amount, "keep_floor_jpy": floor}
