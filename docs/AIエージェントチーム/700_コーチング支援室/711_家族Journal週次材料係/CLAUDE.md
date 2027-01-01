# 711 家族Journal週次材料係

ID: **711**。コーチング支援室。registry は **候補**のまま（試運転を運用昇格と扱わない）。

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/711](https://jarvis-dashboard-amber.vercel.app/agent-team/711)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- FlowForge は移行期間の参考・読むだけ: [flow_RG36AFjCWVCR-1j3cp2GeLut](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_RG36AFjCWVCR-1j3cp2GeLut)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

## 1. 役割と棚卸し（2026-12-30）

- **既存**: `scripts/jarvis_family_journal_weekly.py` の金締（土〜金）パック、日別抜粋、固定キーワード分類、Notionフォールバックのコード。作り直さずパック関数を再利用。
- **今回の試運転**: `scripts/jarvis_family_journal_trial_711.py`。ローカル材料の読み取り・欠日検出・未確認の材料パック・非機微な報告案を作る。
- **未実装**: AIでの重要度判断・構成の取捨選択・人の判断を受けて生成し直す接続・採用判断ログの保存/次回取得。固定キーワードと日別抜粋はその代替完了ではない。
- **未確認**: Drive直読み・OGD鮮度、日曜08:00投影と21:00統括の現在の実行状況、既存Notion投影の承認運用。既存コードがあることと現在稼働中は別。
- **既存の週次投影の入口**: `launchd/family_journal_weekly_runner.sh`（日曜08:00＋RunAtLoad＋朝の取りこぼし）。使い方・設定・秘密の読み先は先頭と `--help`、確かめは `--check`（通信・書き込みなし）と `--dry-run`（手元の Journal を読むだけ）。画面・ブラウザ・Keychain は使わない。見本 `config/family_journal_weekly_runner.example.env`、テスト `scripts/tests/test_family_journal_weekly_runner.py`。
- 型: 715 `CLAUDE.md` / `TASK.md` / `flow.json` / `scripts/friday_family_meeting_weekly.py`（週次開始、排他、結果別報告）。516の同文書と `scripts/jarvis_vendor_outreach_stall_runner.py`（入力確認、dry-run、取得/判断/報告を分離）。両者の外部送信・削除の権限は引き継がない。

## 2. 動き出す合図

今回の入口は人/担当者による **明示的なdry-run** のみ。排他ロックを取り、対象週と入力を確認して始める。定時を作らない・既存定時を変更しない。

```bash
python3 scripts/jarvis_family_journal_trial_711.py --dry-run --sample --end 2030-01-11
# 実材料を試す場合: 明示したローカルのコピーだけ読む（鮮度は未確認）
python3 scripts/jarvis_family_journal_trial_711.py --dry-run --journal-root /path/to/local-snapshot --end 2030-01-11
python3 -m unittest discover -s scripts/tests -p test_family_journal_trial_711.py -v
```

Python 3.9以上・標準ライブラリのみ。秘密・ネット・画面操作不要。実Journalは今回は読まない。正本を読む運用へ移す時は共通R11のOGD Pullと鮮度確認が必要（この入口では自動Pullしない）。他環境では入力コピーのパスだけ変更し、出力はその利用者のホーム配下。

## 3. 実行権限・停止条件

- 書く先は `~/.jarvis_state/711/<run_id>/` のみ。フォルダ700・ファイル600。`materials.md` / `pack.json` は機微情報を含み得るためリポ・PR・Slackへ貼らない。
- stdout と `run.json` は件数・欠日・run_id・結果・出力先だけ。`report.txt` は番号＋役割語の報告案。外部投稿なし。
- 7日取得＝試運転成功、1〜6日＝部分成功、0日/読取不能＝失敗。空ファイルは材料なしとして欠日。本文が途切れた場合は省略表示を残す。成功でも本人確認と重要度判断は未了。
- 同時実行はロックで停止。入力不在/読取不能は失敗を記録し n02 の入力を直して新runで再試行。出力不能は非機微なエラーだけ返す。
- `--apply` / `--pull` / 自動完了/Notion/Slack/Drive/DB書込・削除・課金・送金の口は持たない。既存投影コードのmainは呼ばない。

## 4. 報告・判断の戻り

715/516に合わせ結果・取得数・次の手当てを短く残す。試運転ではローカル案のみ。将来の宛先は既存設計の成功=#report、要判断=#consult、障害=#opsを参考にするが有効化しない。本文は非公開経路で人が確認する。

今回の再試行は n02→n03。取捨選択の修正は n06→n04、完了判定の修正は n10→n07。次回へ適用する基準は本人採用が必要で、未採用の提案をルールとして自動適用しない。判断ログの接続は未実装。

## 5. 未決（勝手に確定しない）

- **Q1 🔴 開始の本線**: A 日曜21:00統括＋既存08:00投影を維持し現状照合後に接続（推奨） / B 人依頼のみ。今回は手動試運転だけ。
- **Q2 🟡 分類と構成**: A 当面は日別材料パックを人が選ぶ（推奨・今回の仮置き） / B 定額AIで重要度・構成案を作る（担当と評価基準の決定が必要）。
- **Q3 🔴 承認と投影**: A ローカル成果物を非公開経路で本人確認、Notionは選択・承認後の別作業（推奨） / B 判断ログと承認済み投影の連携を次段で設計。今回どちらも外部へ書かない。

## 7. 改善ログ

| 日付 | 内容 |
|---|---|
| 2026-10-09 | Phase D スタブ |
| 2026-12-30 | item 520: 既存11工程とパックを維持しdry-run入口・試験を追加。715/516型で権限と結果を明示。候補・未決を維持。 |
| 2027-01-02 | アイテム570: 週次投影ランナーを渡しやすく（Python・ログ置き場・vault を設定へ。`--check`/`--dry-run`/`--help`・本体 `--check-config`・テスト）。既定の動き・launchd は変えない。 |
