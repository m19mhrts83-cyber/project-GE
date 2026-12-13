# 設定・導入パッケージ

個別設定はルートの `config/loan_consult_watch_514.json` だけ。`replace_on_install` 配列が差し替え印。
秘密は指定envまたは既存環境変数だけから取得し、設定ファイルに値を書かない。

入れる物:

- `scripts/jarvis_loan_consult_watch_514.py`
- `config/loan_consult_watch_514.json`
- `apps/jarvis-dashboard/supabase/migrations/20261213_514_owner_handed_deals.sql`
- `tests/test_loan_consult_watch_514.py`
- 514の `flow.md` / `flow.json` / `CLAUDE.md` / `TASK.md` と本書
- Python 3.10以降・python-dotenv（既存venvを利用）

本番適用はマージ後に人が行う。SQLは列追加のみ、繰り返し適用可、既存行は補完しない。
物件の受け渡しは案件単位で複数の打診に共通し、打診行がない段階にも発生するため、印は `kurashift_re_deals` に置く。

既定runtime_dirは `~/git-repos/.jarvis_state/514/`。既存のprivate_pathsとgitignore対象で、社員フォルダのDrive同期には載せない。
下書きは別名・権限600、未知情報は要確認。社員output/には実データを保存しない。

```sh
~/selenium_env/venv/bin/python scripts/jarvis_loan_consult_watch_514.py --dry-run --summary
~/selenium_env/venv/bin/python -m unittest discover -s tests -p 'test_loan_consult_watch_514.py' -v
```

既定はdry-run（表示のみ）。`--summary` は手動の件数診断用。通常は正常・0件・同じ例外でstdoutも無出力。
内部通知を行う場合だけ `--notify`、本人依頼の下書きを保存する場合だけ `--draft-deal-id "$DEAL_ID" --write-draft`。
`--dry-run` は他オプションより優先し、本文はstdoutにも出さない。DBは全操作GETのみ。

定期案はGHA毎日07:00 JST。stateの永続保存先・並列制御・cache消失時の扱いを決めてから登録する。
launchd案ならMacの既定runtime_dirを使える。今回は両方とも未登録。

状態破損・日付不正・接続失敗・ロック競合は非0終了し、成功として記録しない。
Slack投稿前にstate.jsonのpendingを保存する。失敗・結果不明は自動再送せず、人がSlack履歴を確認する。
未達確定ならpendingのみ解除、到達済なら今回の指紋に更新してから再開する。復旧の自動削除や別チャンネルへのfallbackはない。
