# TASK — 814 Jarvisダッシュボード更新係

規格: [`30_共通Agentフォルダ規格_BCP`](../../30_共通Agentフォルダ規格_BCP_20261017.md)

| 項目 | 値 |
|---|---|
| task_id | アイテム520（余り枠シリーズ③・試運転） |
| agent_id | 814 |
| executor | launchd（dashboard-push 12:30 の後の点検）／GHA（朝の外側の番人） |
| status | 運用（2026-12-27 松野さん「上げる」） |
| started_at | 2026-12-22 |
| finished_at | 2026-12-27 |

## 依頼

814 の役目（Jarvis ダッシュボードの投影を更新し、画面が古くならないよう見張る）を具体化する。既存（launchd 12:30 の push・ui_cycle）は壊さず、足りない点検（push ログの 0 バイト／終了行なし／抜けた日・画面ごとの鮮度・`/agent-team` の鮮度）を**読むだけの試運転**で確かめる。手順・範囲は [CLAUDE.md](./CLAUDE.md) §6b・§6c。

手の確認: `python3 scripts/jarvis_dashboard_trial_814.py trial`（`--no-remote`／`--sample` あり）

## 完了条件

- [x] `flow.json` を n01〜n13 で埋め、未決（赤）・仮置き（黄）と問い Q1〜Q8（おすすめつき）を並べた
- [x] `python3 -m unittest scripts/tests/test_dashboard_trial_814.py` が通る（22件）
- [x] 試運転を1回実行し `~/git-repos/.jarvis_state/814/trial.log` に残した
- [x] 問い Q1〜Q8 を松野さんが決めた（最後の Q7・Q8 は 12/27）
- [x] Q1=B（12/22）: 外側の番人 GHA を追加（読むだけ・古い時だけ #ops）
- [x] Q3=A（12/26）: push が落ちた日も点検と #ops まで届くように runner を直し、テストを足した
- [x] Q4=A（12/26）: 毎朝の番人に `/agent-team` の鮮度（8日）を足し、テストを足した（試運転は前から判定に含む）
- [x] Q5=A（12/26）: 週1の生存確認は出さない（動きは変えない）
- [x] 閾値 Q2 を本線の点検へ反映（`jarvis_ui_cycle_814.py`・画面別）
- [x] Q6=A（12/26）: 814 の点検を 815 との共有から分け、テストを足した
- [x] Q7=A（12/27）: 別件はこのファイル末尾の「別件の記録」のまま（動きは変えない）
- [x] Q8=B（12/27）: 既知の穴は初回検出日つきで partial、新しい穴だけ failed。テストを足した
- [x] registry を運用へ（2026-12-27 松野さん「上げる（表示を運用に・異常の時だけ #ops）」）
- [x] 試運転の点検を 12:30 の push の後の点検へ組み込み、テストを足した（新しい定時なし）
- [ ] 本番の初回（main 反映後の 12:30）を `.jarvis_state/814/latest.json` で確認
- [ ] 必要なとき Slack `#report`／`#consult`／`#ops` に報告

## 成果物

- `scripts/jarvis_ui_cycle_814.py`・`scripts/tests/test_dashboard_ui_cycle_814.py`
- `scripts/jarvis_dashboard_trial_814.py`・`scripts/tests/test_dashboard_trial_814.py`・`.github/workflows/dashboard-trial-814-test.yml`
- `flow.json`（n01〜n13・decisions Q1〜Q8）／`flow.md`
- `~/git-repos/.jarvis_state/814/`（リポの外）

## メモ・障害

- 2026-12-26 Q6=A を実装。push が落ちた日は 814 と 815 が別々に #ops へ出る（1通→2通）。Mac の `~/git-repos` が main に追従してから効く。
- 2026-12-26 Q4=A を実装。番人は main のファイルを読む（配備後の画面そのものは見ない）。
- 2026-12-26 Q3=A を実装。Mac の `~/git-repos` が main に追従してから効く。
- 2026-12-22 試運転は読むだけ。送信0・削除0・本番の表への書き込み0。launchd/GHA の登録は変えていない。既存の push・ui_cycle は呼ばず・変えていない。
- 実読の結果: 画面5件は目安内、`/agent-team` は約3日前で正常。**12/20 の push ログが 0 バイト**（その日完走したか未確認・既存の点検は OK のまま）。

---

# 別件の記録（814 の役目ではない・2026-12-22 に分離）

以下は 814 の TASK.md に混ざっていた別の案件（Obsidian 読取 API／神大家運営の作業履歴画面／月別 Journal）。中身は消さずに退避した。松野さんの決定（Q7=A・2026-12-27）で、移さずこのまま残す。

## 依頼（2026-11-12追加）

ChatGPTからMac正本Obsidian Vaultを安全に検索・抜粋できる読み取りAPIを実装し、既存日次レビュー保存経路と権限を分離する。Mac heartbeatとSlack #opsのoffline/recovery通知も実装する。

## 完了条件

- [x] allowlist配下のMarkdownだけを検索・抜粋するread-only要求・応答キューを実装
- [x] ChatGPT read toolとMac poll/responseを別キーで認証
- [x] Mac heartbeatを記録し、GAS監視から状態遷移時だけSlack #ops通知
- [x] 既存レビュー保存のローカル正本・no-clobber・OGD同期を維持
- [x] 運用手順・Secrets/手動設定/未デプロイ事項を文書化
- [x] 実装結果をworktreeで確認し、TASKをdoneにしてロック解放

## 実装結果（2026-11-12）

- 追加対応中: PR #379はmainへmerge済み。Supabase migrationとVercel Production秘密変数を設定し、Site plugin version 3を公開。LaunchAgent付け替え・GAS Script Properties/trigger設定・live確認が残る。ブラウザー操作はWork設定で無効。

- 読取MCP、Mac側allowlist検索、短期Supabase要求箱、専用鍵、heartbeat/watchdog/Slack状態通知を追加。LaunchAgentは既存負荷を保つ60秒間隔とした。
- Supabase migration適用、Vercel本番設定、Site plugin更新済み。GitHub PR ChecksとPreview buildは成功。Slack通知・Vault書込み・live検索要求は未実施。
- 運用・残手順: `docs/Obsidian日次レビュー受信.md`。Google Apps ScriptはUI操作でScript Properties/triggerを登録する必要あり。現在のLaunchAgentは一時worktree参照のまま。

## 依頼

Dashboardの履歴画面から時間の訂正・作業記録の追記を可能にする。旧記録と訂正理由を保持し、エージェントと画面の同時更新を失わず双方向同期する。

## 完了条件

- [x] `/kamiooya/history` に追記・時間訂正・質問回答フォームと認証済み保存を追加
- [x] 同時追記・訂正・入力検証についてNode/Pythonテストを追加
- [ ] 必要なとき Slack `#report`／`#consult`／`#ops` に報告

## 成果物

- OneDrive `P806_神大家AI推進/工数管理/work_history.json` とJarvis Supabaseを履歴IDでマージ。公開画面の保存確認結果は案件履歴の `manual-edit` 項目へ記録する。

## メモ・障害

- 個別案件データはGitに保存しない。既存未追跡 `kiso_course_whisper.json` は変更しない。公開画面の確認結果は案件履歴へ追記する。

## 追加案件 2026-11-06: Q&A効率化の仕上げ点検

- task_id: kamiooya-efficiency-audit-20261106 / executor: codex / status: done
- 依頼: 品質を落とさず待ち時間・AI使用量を減らす追加改善を実装し検証する。
- 完了条件: 依存関係のない待ち合わせを削減し、根拠選択・モデル入力が変わらない統合テスト、結果と残る提案を文書化。

- 結果: 独立取得を前倒し、LINE取得失敗時の不完全生成を抑止。Node76/Deno3/Edge型チェック成功。旧mainでは新しい回帰試験2件が失敗することも確認。PR #242。

## 月別Journal保存（2026-11-13）

- task_id: obsidian-monthly-journal-20261113 / executor: codex / status: running
- 目的: `★Journal/YYYY-MM/YYYY-MM-DD.md` に生ログと戦術レビューを1件として保存。対象日から月を決め、競合時は停止。Drive直接uploadを呼ばず、既存Obsidian同期に任せる。
- 完了条件: 月跨ぎ・再送・競合を検証、APIの新旧receipt対応を本番反映、11/12統合ノートを上書きなしで作成。旧2ファイルは保持。
