# TASK — 315 連携健全性点検係

## 2026-12-21 新着なしの鮮度誤判定修正

- task: task_eebfe3dc67dd / executor: codex / status: implemented
- 依頼: 生存確認が新しい間だけ受信の猶予を延長し、停止時は従来の上限で検知する。個別条件は設定ファイルに集約。
- 完了条件: 境界・停止・欠落・回復通知の回帰テスト、読取専用dry-run、公開PRのCI成功と競合なし。マージは行わない。
- 検証: 関連59テスト成功。指定dry-runは終了0（worktree内の非公開状態ファイルは欠落）。同じ修正版をMac正本の状態ファイル参照でdry-runし、対象は12時間前・上限48h・OK。投稿・状態保存・本番変更なし。
- PR: [#1175](https://github.com/m19mhrts83-cyber/project-GE/pull/1175)。CI・レビュー・競合の最新結果はPRを参照。未マージ。

規格: [`30_共通Agentフォルダ規格_BCP`](../../30_共通Agentフォルダ規格_BCP_20261017.md)

| 項目 | 値 |
|---|---|
| task_id | codex-quality-plan-20261025 |
| agent_id | 315 |
| executor | codex |
| status | done |
| started_at | 2026-10-25T01:02:42+09:00 |
| finished_at | 2026-10-25T15:26:43+09:00 |

## 依頼

文書50の品質・効率改善計画を実施する。既存315を拡張し、4者の実行担当は固定しない。実際の1件の引き継ぎ検証は次回。

## 完了条件

- [x] 期待する成果物が `output/`（または記した外部パス）にある
- [x] `tests/` のチェックを通す
- [x] 必要なとき Slack `#report`／`#consult`／`#ops` に報告（今回は外部投稿不要）

## 成果物

- `output/20261025_品質改善検証.md`
- `../../50_4者共通運用と品質改善_20261025.md`
- `../../51_品質確認セット_20261025.md`

## メモ・障害

- Supabase egress上限超過を検出。課金変更せずTodoistオーナー確認へ起票。
- Dashboard本体はローカルbuild成功。ログイン後UIだけSupabase制限で未確認。
- 実際の1件を使った引き継ぎは次回（ユーザー指定）。

## 引き継ぎ

- 正本入力・版: 文書50 v1 / 文書51 v1
- 完了: 共通運用、品質ケース、TASKテンプレート、315、Askコスト制御、資料ハブ、残件整理、admin Drive写し同期
- 判断・了承: 外部投稿・デプロイ・課金変更なし
- 残作業: Supabase判断、実モデル評価、実1件の引き継ぎ検証
- 検証: Python 84、Node 6、TypeScript、Next build成功
- 次の一手: Todoist `6hqg5j75rjx8RWG6` を確認
- ロック: `codex-quality-plan-20261025` を final=done で解放済み

## 2026-11-22 315-B参照切替

- task_id: task_0d225d7c3974
- executor: codex（Chappy）
- status: done（実装・ローカル検証完了、PRチェック確認後もマージは本人）
- 依頼: 作り直した315-Bへregistry・共有URL・Dashboard投影を切り替える。315-A・旧フロー・FlowForge内容は変更しない。
- 完了条件: 対象参照だけの差分、315/315-B resolve・patch宛先検証、Node/Python/tsc/build/public guard成功、PR作成とチェック確認。マージは本人。
- 検証: Dashboard npm test 134件・Python unittest 23件・tsc --noEmit・Next build成功。ローカルMCPのresolve(view=edit)は315-B→flow_ZQIfYZY4GJF2XspXY8i0sGWD、315→flow_S5g_i7CCiE0P6RKIp2_MkMTA。共有APIの読取のみで確認。
- 差分: agentTeam.jsonはupdatedと315.extra_flows以外同一。同期で日付だけ変わった31ファイルは復元。patch待ち箱の実関数をメモリ内の保存先で実行し、315-B/315のflow_idを検証（本番書込なし）。
- マージ後: Vercelデプロイ成功と本番resolveを確認し、Macのmainを追従。今回のデータ変更に見張り再起動は不要（1件ごとにJSON読取）。切替前の待ち箱が残っていれば内容と新フローのノードIDの適合を確認してから扱う。

## 2026-11-22 315-A 確定工程への差分実装

- task_id: task_74a1ee3381cf / executor: codex / status: done（実装・ローカル検証完了、PRチェック確認）
- 依頼: 315-Aのみ、既存週次運用と確定FlowForgeを照合し最小差分を実装する。
- 完了条件: GHA履歴・保存済みSquare probe・CHRLINE healthを突合、成功/部分成功/失敗を区別、dry-runで投稿/mark/復旧なし、テストとpublic guard成功、PR確認。マージ/デプロイなし。
- 追記(11/22): CHRLINE healthは315本体のvenvにCHRLINE/geventが無く常に「取得できない」になっていたため、`line_unofficial_poc/.venv` のpythonを子プロセスで呼ぶ方式に変更（読取専用・save_baseline=False維持）。失敗理由は確認不能の説明に出す。Square保存側（定期実行なし）は別件で未対応。
- 方針: Square liveはtoken削除/更新を伴うため呼ばない。
- 変更(11/22・松野さん了承): Square判定を手動probe保存ではなく常駐watchの状態ファイル（heartbeat・state・書込エラー）の自動判定へ。上限24h、probeは外す。読取専用。

## 2026-11-22 315-B 停止・空回り監視の実装

- 依頼: FlowForge 315-B の 11 ノードどおり、既存の鮮度監視の最小拡張で日次の停止・空回り監視を作る。315-A は触らない。
- 実装: `scripts/jarvis_stall_watch_315b.py`、`config/freshness_slo.yaml` の `stall_watch_315b`、`launchd/freshness_watch_runner.sh`（相乗り）、Dashboard `StallWatchSection`。
- 完了条件: 工程対応、基準の読取失敗を正常にしない、311・313 の反復をテストで検知、異常継続中の重複なし、回復 1 回、通知失敗後の再送、成功／部分成功／失敗の区別、315-A 退行なし。
- 詳細・未確認: [`315-B_停止空回り監視_20261122.md`](./315-B_停止空回り監視_20261122.md)。マージ・Mac 追従は本人。

## 2026-11-28 安定週も異常0件を報告

- task_id: task_6f9981d2e35f / executor: codex / status: done（実装・検証完了、PR確認・反映を続行）
- 依頼: 正常な週も #ops に `:large_green_circle: 315 連携 異常0件` を必ず含める。異常時の本文・名義・宛先は維持。
- 完了条件: 安定・異常のdry-run（実投稿・復旧なし）、PRチェック緑とレビュー確認、mainとMac本体への反映、日曜21:45のlaunchd確認。
- 検証: `python3 -m unittest scripts.tests.test_ops_health_315 -v` 21件成功。正常・異常・確認不能のfixtureでmainのdry-runを通し、投稿・復旧・markなし、異常本文の完全一致を確認。quiet-green-afterは既存11/22修正で除去済み。
- 実行経路: GHA日曜21:00はmainをcheckout。Mac日曜21:45は `~/git-repos/launchd/ops_health_315_runner.sh` から本体Pythonを毎回起動。マージ後、本体をmainでpullすれば適用（plist変更・再読込不要）。

## 2026-12-19 判定ずれの照合

- task: task_50839ed5195c / executor: codex / status: checks_pending
- 依頼: 312の候補相談と315点検・鮮度監視の赤を元投稿と実行履歴で照合し、判定ずれを見張り側で修正する。
- 完了条件: 候補相談を黄、週次点検の更新周期内を正常とする回帰テスト、公開情報だけのPR、チェックとレビューの確認。
