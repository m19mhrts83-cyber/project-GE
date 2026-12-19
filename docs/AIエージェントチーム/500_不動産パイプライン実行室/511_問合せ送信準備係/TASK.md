# TASK — 511 問合せ催促の下書きと個別了承

- task_id: inquiry-reminder-draft-approval
- executor: codex
- status: running
- started_at: 2026-12-19

## 依頼・完了条件

返事待ち7日で同一スレッドに催促下書き。1物件1回、既存メール了承経路のみで送信。
催促後さらに7日なら見送り候補の報告だけ。113の内見催促は対象外。
モック検証・本番読取だけのdry-run・PRチェック確認まで。マージ・本番更新・定時登録なし。

## 成果物

手順・設定・復旧の説明は [inquiry_reminder.md](./inquiry_reminder.md)。
