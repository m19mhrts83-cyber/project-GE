# Mac だけにある物を毎晩 OneDrive へ写す（アイテム454・2026-12-13）

外付け SSD・Time Machine は保留中（松野さん 12/13）。それまでの間、Mac にしか無い物を毎晩 OneDrive へ**コピー**する。
作業中のフォルダ（`~/git-repos`・`~/.orca/bots`）は Mac に置いたまま。同期フォルダの中へは移さない（git や sqlite が壊れるため）。

## 仕組み

- 本体: `scripts/mac_to_onedrive_backup.sh`（AI は呼ばないプログラム。`--dry-run` で何を写すか確認できる）
- 登録: `scripts/install_mac_onedrive_backup_launchd.sh` → launchd ラベル `com.matsunoma.jarvis.mac-onedrive-backup`（毎晩 3:30）
- 写し先: `~/Library/CloudStorage/OneDrive-個人用/90_Macの写し/<名前>/`
- 写し方: `rsync -a`（`--delete` なし＝元で消えた物を写し先から消さない）。1 ファイル 100MB 超は写さない
- 記録: `~/Library/Logs/mac_onedrive_backup/backup.log` に1回1行（日時・成否・新規更新の件数・MB・秒・元ごとの結果）
- 失敗した時だけ `#ops` に1行（`scripts/mac_to_onedrive_backup_notify.sh`・既存の Webhook 投稿を使う）。部分成功（写している間に元が消えた等）は記録だけ
- 止める: `launchctl bootout gui/$(id -u)/com.matsunoma.jarvis.mac-onedrive-backup`
- マージ後は `~/git-repos` でインストール用スクリプトをもう一度実行し、実行パスを main checkout に向ける

## 棚卸し（予備がどこにも無い物だけ）

| 候補 | 場所 | 大きさ | 今の予備 | 写すか |
|------|------|------|------|------|
| ボットの覚え書き・手順・state（11体分） | `~/.orca/bots` | 277MB | 無し | **写す**（`orca-bots`） |
| 物件のチラシ・調べの置き場（ボット003配下） | `~/.orca/bots/003/properties` | 106MB | 無し | 上の行に含む |
| 実行の記録・判断メモ・作業結果 | `~/.local/share/jarvis` | 239MB | 無し | **写す**（`jarvis-local-share`） |
| 報告・下書き置き場 | `~/.jarvis_reports` | 17MB | 無し | **写す**（`jarvis-reports`） |
| Jarvis の実行時 state（git 管理外） | `~/git-repos/.jarvis_state` | 2.8GB（うち写す分 約1.1GB） | 一部のみ（非公開リポへ小さな記録を写している） | **写す**（`jarvis-state`・ブラウザのログイン情報と作り直せる大物は除く） |
| エージェント間の受け渡し | `~/git-repos/agent-handoff` | 43MB | 無し | **写す**（`agent-handoff`・`private-backups` は除く） |
| 物件調査の資料 | OneDrive `230_物件調査` | 7MB | 元から OneDrive | 写さない |
| 手書きメモ（Apple メモ） | `~/Library/Group Containers/group.com.apple.notes` | 704MB | **あり**（iCloud 同期） | 写さない（使用中の sqlite をコピーすると壊れるため。要確認の欄へ） |
| git で GitHub に押してある物（コード・docs・アプリ） | `~/git-repos` の追跡ファイル | — | GitHub | 写さない |
| 公開しない物（取引先・金額など） | 非公開リポ `project-GE-private` | — | GitHub（非公開） | 写さない |

## 除外の一覧

- 秘密: `.env`・`.env.*`・`*.env`、`token*.json`・`*token*.json`、`*.pem`・`*.key`・`*.p12`・`*.pfx`、`*credentials*`・`*creds*`・`*secret*`・`*passw*`・`*apikey*`・`*api_key*`、`id_rsa*`・`id_ed25519*`、`*.keychain*`、`*cookie*`・`*Cookies*`・`*storage_state*`、`*.1pux`・`*.kdbx`、`.credentials`、`1password*`、`*.bak`・`*.bak.*`・`*jarvis_private*`・`*private*.json`、`night_triage/queue.json`
- `.jarvis_state` の中で除く: `mf_me_browser_profile*`・`cursor_usage_chrome`・`cursor_usage_profile`（ブラウザのログイン情報）、`account-security`・`1password_migration`・`transfer_session`（口座・認証の画面）、`uiux_shots`（作り直せる画面写真）、`backups`（すでにバックアップ）
- `agent-handoff` の中で除く: `private-backups`
- 作り直せる物・キャッシュ: `node_modules`・`.venv*`・`venv`・`__pycache__`・`*.pyc`・`.cache`・`Cache(s)`・`.next`・`.DS_Store`・`*.log`・`.git`・`*.sock`・`*.lock`・`*.sqlite-shm`・`*.sqlite-wal`
- 1 ファイル 100MB 超

## 1回目の結果（2026-12-13）

- 5,114 件・1,591MB・9 秒で成功。2 回目は差分 7 件・1MB
- 写し先に除外パターンの物（`.env*`・`token*.json`・`*.pem`・`*credentials*`・`*.bak`・`node_modules`・`.venv*`）が無いことを確認
- 写す対象の全ファイルを秘密らしい文字列（各種トークン・秘密鍵・Webhook URL）で走査し、見つかった 3 件は除外に足してから実行

## 未確認

- 失敗時の `#ops` 通知は、実際に失敗させての投稿は未確認（宛先と書式は既存の投稿スクリプトに合わせた）
- Apple メモが iCloud にあることは確かめたが、手書きメモ 89 件がそこにあるかは未確認
- `~/Documents/500_Obsidian_r1`（788MB）・`~/Documents/Codex`・`~/Documents/AI資料` は今回の棚卸しの外。予備の有無は未確認
- 夜 3:30 の実行は、初回の夜を過ぎるまで未確認（ログを見る）
