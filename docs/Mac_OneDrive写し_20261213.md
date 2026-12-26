# Mac だけにある物を毎晩 OneDrive へ写す（アイテム454・2026-12-13）

外付け SSD・Time Machine は保留中（松野さん 12/13）。それまでの間、Mac にしか無い物を毎晩 OneDrive へ**コピー**する。
作業中のフォルダ（`~/git-repos`・`~/.orca/bots`）は Mac に置いたまま。同期フォルダの中へは移さない（git や sqlite が壊れるため）。

## 仕組み

- 本体: `scripts/mac_to_onedrive_backup.sh`（AI は呼ばないプログラム。`--dry-run` で何を写すか確認できる）
- 登録: `scripts/install_mac_onedrive_backup_launchd.sh` → launchd ラベル `com.matsunoma.jarvis.mac-onedrive-backup`（毎晩 3:30）
- 写し先: `~/Library/CloudStorage/OneDrive-個人用/90_Macの写し/<名前>/`
- 写し方: `rsync -a -W`（-W＝丸ごと写し。変わった物は写し先も読むので、オンラインのみの物の実体化を有効にしてから呼ぶ。理由は下の「12/21〜22 の失敗」。`--delete` なし＝元で消えた物を写し先から消さない）。1 ファイル 100MB 超は写さない
- 再試行: 0 以外で終わった元だけ、30秒待って最大3回まで流す（`MAC_ONEDRIVE_TRIES`・`MAC_ONEDRIVE_RETRY_WAIT`）。やり直して通った元は記録に `ok(5)再試行1` と付き、各回のエラーは `last_<名前>.err` に残る
- 記録: `~/Library/Logs/mac_onedrive_backup/backup.log` に1回1行（日時・成否・新規更新の件数・MB・秒・元ごとの結果）
- 失敗した時だけ `#ops` に1行（`scripts/mac_to_onedrive_backup_notify.sh`・既存の Webhook 投稿を使う）。部分成功（写している間に元が消えた等）は記録だけ
  - 知らせの設定は環境変数か `.env.jarvis_private` で変えられる（`MAC_ONEDRIVE_NOTIFY_CHANNEL`・`_TAG`・`_LOG`・`_POSTER`・`_ENV_FILE`・`JARVIS_PYTHON`）。既定は今まで通り（`#ops`・`【ops】`）。一覧はスクリプト先頭のコメント
  - 送らずに確かめる: `scripts/mac_to_onedrive_backup_notify.sh --dry-run "試し"`（または `MAC_ONEDRIVE_NOTIFY_DRY_RUN=1`）。画面・ロック解除は要らない（Selenium も使わない。既定の python が selenium_env の venv にあるだけ）
  - テスト: `python3 -m unittest scripts.tests.test_mac_to_onedrive_backup_notify`（アイテム570・2026-12-22）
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

## 12/21〜22 の失敗と直し（アイテム585・2026-12-22）

- 形: 12/21 03:30・08:36、12/22 03:30 の3回、agent-handoff 以外の4本が rc1。`last_*.err` はどれも「<ファイル>: mmap: Resource deadlock avoided」→「unexpected end of file」
- 原因（事実）: 写し先 `90_Macの写し` のファイルがほぼ全部「オンラインのみ」（`ls -lO` で `dataless`）になっていた。macOS 標準の rsync（openrsync）は、変わった物の差分を作るため写し先の古い版を mmap で読む。オンラインのみの物はそこで失敗し、その元全体が止まる。止まった名前（001/MEMORY.md 等）は、どれも元で変わっていて写し先がオンラインのみの物
- agent-handoff だけ ok だったのは、変わった物が新しいファイル（写し先に古い版が無い）だけで、読みに行かなかったため
- 直し: `-W`（丸ごと写し）で写し先を読まないようにした。変わっていない物は大きさ・時刻で飛ばすので、オンラインのみの物をダウンロードもしない。失敗した元は、最初のエラーのファイル名を記録の行に出す（例: `orca-bots=失敗(rc1:001/MEMORY.md mmap)`）
- 手で流した結果（12/22 08:25）: 全部 ok・239 件・90 秒。続けてもう1回: 全部 ok・4 件・0 秒
- -W のあと（12/23 03:30・launchd）: まだ2本が rc1（`orca-bots=失敗(rc1:001/skills/…/SKILL.md mmap)`・`jarvis-state=失敗(rc1:agent_run_locks.json mmap)`）。手で回すと通るので、launchd 配下だけオンラインのみの物の実体化が無効なのが残りの原因（推測。WeStudy の runner と同じ形）
- 直し2（アイテム589・12/23）: 本体の頭で `scripts/macos_materialize_dataless.py` を通して起動し直し、実体化を有効にしてから rsync を呼ぶ。効いたかは次の 03:30 の `backup.log` の行で確かめる
- 直し2のあと（事実・backup.log）: 12/23 21:31（手で）全部 ok・207 件、12/24 03:30（launchd）全部 ok・48 件。launchd の回でも通ったので、直し2は効いた
- 見かけの赤（アイテム589・12/24）: 写しは戻ったのに KPI の「続いている赤」（/kpi/red）は 12/24 も赤のまま。写し側は失敗の時だけ 🔴 を出し、戻っても何も出さないため、赤は「🟢 が来る」か「8日赤が来ない」（12/31）まで閉じない
- 直し3: 失敗を知らせたあと、初めて全部 ok になった回だけ `#ops` に 🟢 を1回出す（見出しは「夜のOneDrive写しが失敗から戻った: …」で、赤と同じ鍵になる）。状態は `~/Library/Logs/mac_onedrive_backup/notified_state`（fail / ok）。無い時は backup.log に直近8日の FAIL があれば fail とみなす（今回の赤は、マージ後の最初の ok の回で閉じる）。毎晩の 🟢 は出さない
- 原因の確定（事実・12/25 に実物で再現）: 写し先がオンラインのみで元が変わっていたファイル1つで比べた。実体化を切ると `-W` 付きでも「mmap: Resource deadlock avoided」rc1、有効にすると rc0 で中身も一致。上の「-W で写し先を読まない」は誤りで、効いたのは直し2
- 12/23 03:30 の本体は `38bd916e0`（-W あり・直し2なし。直し2のマージは 05:35）
- 「書き換え中のファイルを読んだ」説は外れ: `agent_run_locks.json` の最終更新は 12/22 23:41。書き換え中の元を手元で作って写すと「file truncated while reading/hashing」の rc23 になり、mmap の rc1 とは形が違う
- 直し4（12/25）: 残る弱さは、1ファイルの一時的な失敗でその元全体がその晩は写らないこと。再試行を足した（書き換え中の rc23 と、オンラインのみの物の取り寄せ失敗に備える。実体化が切れたままの失敗は再試行では直らない）
- 未確認: いつ・何がオンラインのみにしたか（OneDrive は 12/12 から 26.213.1101 のまま、macOS は 11/26 から 27.2.1 のまま、空きは 416GB、スクリプトは 12/13 から変更なし。12/20 の fileproviderd ログには何も残っていなかった）

## 未確認

- 失敗時の `#ops` 通知は、実際に失敗させての投稿は未確認（宛先と書式は既存の投稿スクリプトに合わせた）
- Apple メモが iCloud にあることは確かめたが、手書きメモ 89 件がそこにあるかは未確認
- `~/Documents/500_Obsidian_r1`（788MB）・`~/Documents/Codex`・`~/Documents/AI資料` は今回の棚卸しの外。予備の有無は未確認
- 夜 3:30 の実行は、初回の夜を過ぎるまで未確認（ログを見る）
