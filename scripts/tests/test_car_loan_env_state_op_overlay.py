"""load_env が op run で渡された鍵（config/op/money_personal.env の名前）を環境変数から拾うこと。"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from car_loan import env_state  # noqa: E402


def test_overlay_only_listed_keys(tmp_path, monkeypatch):
    listing = tmp_path / "money.env"
    listing.write_text("# c\nFOO_KEY=op://x/y/z\n", encoding="utf-8")
    envf = tmp_path / ".env"
    envf.write_text("OTHER=1\n", encoding="utf-8")
    monkeypatch.setattr(env_state, "MONEY_OP_ENV", listing)
    monkeypatch.setenv("FOO_KEY", "v1")
    monkeypatch.setenv("NOT_LISTED", "v2")
    got = env_state.load_env(envf)
    assert got["FOO_KEY"] == "v1" and got["OTHER"] == "1" and "NOT_LISTED" not in got


def test_missing_env_file_still_overlays(tmp_path, monkeypatch):
    listing = tmp_path / "money.env"
    listing.write_text("FOO_KEY=op://x/y/z\n", encoding="utf-8")
    monkeypatch.setattr(env_state, "MONEY_OP_ENV", listing)
    monkeypatch.setenv("FOO_KEY", "v1")
    assert env_state.load_env(tmp_path / "none") == {"FOO_KEY": "v1"}
