"""CHRLINE 本文取得率の数え方（画像・スタンプと読み直しを除く）。ダミーデータのみ。"""
from __future__ import annotations

import importlib
import json
import sys
import tempfile
import types
import unittest
from datetime import datetime, timedelta
from pathlib import Path

POC = Path(__file__).resolve().parents[2] / "line_unofficial_poc"


def _load_with_stubs(name: str, stubs: dict):
    saved = {k: sys.modules.get(k) for k in stubs}
    sys.modules.update(stubs)
    sys.path.insert(0, str(POC))
    try:
        sys.modules.pop(name, None)
        return importlib.import_module(name)
    finally:
        sys.path.remove(str(POC))
        for k, v in saved.items():
            if v is None:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = v


_noop = lambda *a, **k: None  # noqa: E731
inventory = _load_with_stubs(
    "chrline_placeholder_inventory",
    {
        "chrline_client_utils": types.SimpleNamespace(save_root_from_env=lambda: Path(".")),
        "chrline_md_block_utils": types.SimpleNamespace(
            PLACEHOLDER_PREFIX="[", find_placeholder_blocks=_noop, iter_yoritoori_blocks=_noop
        ),
        "chrline_sync_to_yoritoori": types.SimpleNamespace(
            DECODE_STATS_FILENAME="x.jsonl",
            RETRY_QUEUE_FILENAME="q.json",
            _default_kamiooya_kanji_yoritoori_path=_noop,
            _default_leaf_yoritoori_path=_noop,
            _default_tcell_yoritoori_path=_noop,
            _load_retry_queue=_noop,
            _retry_queue_path=_noop,
        ),
    },
)
health = _load_with_stubs(
    "chrline_line_health",
    {
        "chrline_client_utils": types.SimpleNamespace(save_root_from_env=lambda: Path(".")),
        "chrline_placeholder_inventory": types.SimpleNamespace(
            _line_default_md_paths=lambda: [], build_inventory=lambda **k: {}
        ),
    },
)


def _row(days_ago: int, *, seen, textual, media, placeholder, dedup, mid="t1"):
    ts = (datetime.now() - timedelta(days=days_ago, hours=1)).isoformat(timespec="seconds")
    return {
        "ts": ts,
        "stats": [
            {
                "target_mid": mid,
                "seen": seen,
                "textual": textual,
                "media_or_stamp": media,
                "placeholder": placeholder,
                "dedup_skipped": dedup,
            }
        ],
    }


def _summary(rows, since_days=7):
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "stats.jsonl"
        p.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
        return inventory._decode_stats_summary(p, since_days)


class DecodeRateTest(unittest.TestCase):
    def test_media_and_rereads_excluded(self):
        # 同じ画像・スタンプ 43 件を4晩読み直す・未復号は毎晩数え直し（実データの形を模したダミー）
        rows = [
            _row(6, seen=56, textual=0, media=43, placeholder=13, dedup=0),
            _row(5, seen=61, textual=0, media=43, placeholder=18, dedup=43),
            _row(4, seen=61, textual=0, media=43, placeholder=18, dedup=43),
            _row(3, seen=63, textual=1, media=43, placeholder=19, dedup=43),
            _row(2, seen=2, textual=1, media=0, placeholder=1, dedup=1),
        ]
        s = _summary(rows)
        self.assertEqual(s["seen"], 243)  # 生の合計は残す
        self.assertEqual(s["unique_textual"], 1)  # 2晩目の textual は読み直し
        self.assertEqual(s["unique_placeholder"], 19)  # 宛先ごとの最大
        self.assertEqual(s["rate_base"], 20)
        self.assertEqual(s["textual_rate_pct"], 5.0)

    def test_placeholder_max_is_per_target(self):
        rows = [
            _row(1, seen=3, textual=1, media=0, placeholder=2, dedup=0, mid="a"),
            _row(1, seen=4, textual=1, media=0, placeholder=3, dedup=0, mid="b"),
        ]
        s = _summary(rows)
        self.assertEqual(s["unique_placeholder"], 5)
        self.assertEqual(s["unique_textual"], 2)

    def test_old_rows_and_missing_file(self):
        s = _summary([_row(10, seen=50, textual=0, media=0, placeholder=50, dedup=0)])
        self.assertEqual(s["rate_base"], 0)
        s2 = inventory._decode_stats_summary(Path("/nonexistent/stats.jsonl"), 7)
        self.assertEqual(s2["textual_rate_pct"], 0.0)
        self.assertEqual(s2["rate_base"], 0)


class AlertUsesRateBaseTest(unittest.TestCase):
    def _rate_alerts(self, cur):
        return [a for a in health.evaluate_alerts(cur, None) if "本文取得率" in a]

    def test_many_media_does_not_trigger(self):
        # 生の seen は多いが、一意の母数が少なければ標本不足で警告しない
        cur = {"decode_seen": 251, "decode_rate_base": 10, "textual_rate_pct": 0.0}
        self.assertEqual(self._rate_alerts(cur), [])

    def test_low_rate_with_enough_base_triggers(self):
        cur = {"decode_seen": 30, "decode_rate_base": 25, "textual_rate_pct": 4.0}
        self.assertEqual(len(self._rate_alerts(cur)), 1)

    def test_old_snapshot_without_base_falls_back_to_seen(self):
        cur = {"decode_seen": 30, "textual_rate_pct": 1.0}
        self.assertEqual(len(self._rate_alerts(cur)), 1)


if __name__ == "__main__":
    unittest.main()
