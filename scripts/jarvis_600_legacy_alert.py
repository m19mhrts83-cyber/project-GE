#!/usr/bin/env python3
"""600室の旧い失敗・停止通知（Slack Webhook 直）を止めるための切り替え（2026-12-16・松野さんの答えが割れたため既定は「止めない」）。

🔴見張り（jarvis_600_red_alert_precheck.py）が既に拾える失敗・停止だけが対象。
止めてよいのは呼び出し側が「見張りで拾える」と確認した通知だけ（表は docs の棚卸し）。

  既定: 今まで通り出す（止めない）
  止める: 環境変数 JARVIS_600_LEGACY_FAIL_ALERT_STOP=1（GitHub Actions は repo variable 同名を workflow の env へ渡す）
  戻す: その変数を外す（または 0）

コードは消さない。止めても run 記録・緊急ログ・ダッシュボード・見張りの判定は変わらない。
"""
from __future__ import annotations

import os

ENV_NAME = "JARVIS_600_LEGACY_FAIL_ALERT_STOP"
_TRUE = ("1", "true", "yes", "on")


def stop_requested() -> bool:
    """True＝旧い失敗通知を止める（切り替えを入れた時だけ）。既定は False（今まで通り出す）。"""
    return (os.environ.get(ENV_NAME) or "").strip().lower() in _TRUE


def legacy_enabled() -> bool:
    """True＝旧い失敗通知を出す（既定）。"""
    return not stop_requested()
