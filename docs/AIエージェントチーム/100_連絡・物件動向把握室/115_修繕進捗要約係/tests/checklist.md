# 115 完了チェック

- [x] 入力が揃っている（やり取り正本の置き場が読める。読めない時は failed で止まる）
- [x] 成果物パスが `TASK.md` に書いてある
- [x] 権限境界を超えていない（試運転は外送信・削除・金・本番の記録への書き込み 0。`writes` が全部 0）
- [ ] 報告が必要な場合、Slack チャンネルが正しい（本番は未決 U6。試運転は送らない）
- [x] `python3 -m unittest scripts/tests/test_repair_summary_115.py` が通る
