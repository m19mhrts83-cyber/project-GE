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

## 定時実行（2026-12-15 本人了承・運用開始）

Mac launchdで毎日07:00 JST。MacのタイムゾーンはAsia/Tokyoを前提とする。
ログイン中のLaunchAgentなので、ログアウト中・電源断では実行しない。スリープ中の予定は復帰時に実行される。
GHAはstate永続化が未設計のため登録しない。

雛形: `launchd/loan-consult-watch-514.plist.template`（差し替え: Label の頭・Python・リポ・ホームは `launchd/render_loan_consult_watch_514_plist.sh` が環境変数から埋める。既定で作ると今の登録と同じ中身）。
既存venv `~/selenium_env/venv/bin/python` から正本 `~/git-repos/scripts/jarvis_loan_consult_watch_514.py --notify` を実行。
RunAtLoadはfalse、stateは既存の非公開runtime_dirを継続使用する。
導入・再登録（既存登録がある場合は先に停止、再登録だけでは即時実行しない）:

```sh
mkdir -p ~/Library/Logs/jarvis_514
launchd/render_loan_consult_watch_514_plist.sh ~/Library/LaunchAgents/com.matsunoma.jarvis.loan-consult-watch-514.plist
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.matsunoma.jarvis.loan-consult-watch-514.plist
launchctl print gui/$(id -u)/com.matsunoma.jarvis.loan-consult-watch-514
# 停止（plistとstateは残す）
launchctl bootout gui/$(id -u)/com.matsunoma.jarvis.loan-consult-watch-514
```

ログ: `~/Library/Logs/jarvis_514/launchd.out.log` / `launchd.err.log`。
12/15の登録後、`launchctl kickstart gui/$(id -u)/com.matsunoma.jarvis.loan-consult-watch-514` を1回実行し、runs=1・last exit code=0、両ログ0行を確認。
正常・変化なしの無出力は成功。日次の実行確認はlaunchctlのruns・last exit codeと非公開stateのchecked_atで行う。

状態破損・日付不正・接続失敗・ロック競合は非0終了し、成功として記録しない。
Slack投稿前にstate.jsonのpendingを保存する。失敗・結果不明は自動再送せず、人がSlack履歴を確認する。
未達確定ならpendingのみ解除、到達済なら今回の指紋に更新してから再開する。復旧の自動削除や別チャンネルへのfallbackはない。

## 人に渡す時に変える所

- 差し替え: `JARVIS_LAUNCHD_LABEL_PREFIX`（config/personal.example.env）… launchd の Label の頭（既定 `com.matsunoma`）。変えたら上の `launchctl` の名前も同じ頭にする
- 差し替え: `JARVIS_PYTHON_MAC` … 実行する Python（既定 `~/selenium_env/venv/bin/python`）
- 差し替え: `JARVIS_REPO_DIR` … リポの置き場（既定 `~/git-repos`）
- ホーム（ログの置き場 `~/Library/Logs/jarvis_514/`）は実行する人の `$HOME` を使う
- Slack・Supabase の接続先と state の置き場は上の「設定」の非公開側で相手の値にする

## 入れる物の一覧

- 上の「入れる物」すべてと macOS（launchd）
- `launchd/loan-consult-watch-514.plist.template` と `launchd/render_loan_consult_watch_514_plist.sh`（書き出すだけ。登録は人が上の手順で行う）
- 非公開の設定（Supabase 読取・Slack 通知の値。値はチャット・PR に書かない）
