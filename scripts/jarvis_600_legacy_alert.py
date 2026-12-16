#!/usr/bin/env python3
"""600室の旧い失敗・停止通知（Slack Webhook 直）を止める共通スイッチ（2026-12-16 松野さん決定「一部だけ止める」）。

🔴見張り（jarvis_600_red_alert_precheck.py）が既に拾えている失敗・停止だけ、旧通知を止める。
止めるのは呼び出し側が「見張りで拾える」と確認した通知だけ（表は PR／docs の棚卸し）。
成功の定時報告・週次まとめ・見張りが見ていない失敗は、このスイッチの対象にしない。

  既定: 止める（通知を出さない。緊急ログ・run 記録・ダッシュボードはそのまま残る）
  戻す: 環境変数 JARVIS_600_LEGACY_FAIL_ALERT=1（GitHub Actions は repo variable 同名を workflow の env へ渡す）

コードは消さない。このファイルの legacy_enabled() を呼ぶ分岐だけで止めている。
"""
from __future__ import annotations

import os

ENV_NAME = "JARVIS_600_LEGACY_FAIL_ALERT"
_TRUE = ("1", "true", "yes", "on")


def legacy_enabled() -> bool:
    """True＝旧い失敗通知を従来どおり出す（戻した状態）。既定は False（見張りが拾うので止める）。"""
    return (os.environ.get(ENV_NAME) or "").strip().lower() in _TRUE
