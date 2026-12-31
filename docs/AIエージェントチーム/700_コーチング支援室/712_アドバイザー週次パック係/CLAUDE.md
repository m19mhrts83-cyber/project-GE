# アドバイザー週次パック係

ID: **712**。registry は **候補**のまま（試運転を運用への格上げと扱わない）。

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/712](https://jarvis-dashboard-amber.vercel.app/agent-team/712)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- FlowForge は移行期間の参考・読むだけ: [flow_IiBZKm1hgAZJ5AH7Vv6p9ZLl](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_IiBZKm1hgAZJ5AH7Vv6p9ZLl)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

- **FlowForge（移行期間の参考・読むだけ）**: [flow_IiBZKm1hgAZJ5AH7Vv6p9ZLl](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_IiBZKm1hgAZJ5AH7Vv6p9ZLl)
- 一覧・進捗: [`15_FlowForge全体系_進捗_20261010.md`](../../15_FlowForge全体系_進捗_20261010.md)
- 設計の流れ図（あれば）: [`flow.md`](./flow.md)

## 役割と試運転（2026-12-31）

- 役割: 事業の数字と進み具合を集め、金融機関との折衝の論点を整理した週次報告の下書きを作る。**送らない**。
- **既存**: `scripts/jarvis_advisor_weekly_pack.py`（会議ノート要約・パートナー差分・git・Journal ギャップの材料パック。相談役向けの outbox 用）。作り直さず、週の区切り（土〜金）だけ再利用。相手の範囲が同じかは未決 Q1。
- **試運転**: `scripts/jarvis_advisor_pack_trial_712.py`。AI は呼ばない。論点は決まった条件の「候補」で、重要かは人が決める。
- **未実装**: 実の事業数値・進捗ログの接続、人の直しを受けた整形（n07）、Drive 保存（n08）、Slack 投稿、定時。
- 型: 715（週の起動・報告）と 516（dry-run・結果別の報告）。同じシリーズの 711 の試運転と同じ作り。両者の外部送信の権限は引き継がない。

```bash
python3 scripts/jarvis_advisor_pack_trial_712.py --sample                 # 架空の見本
python3 scripts/jarvis_advisor_pack_trial_712.py --input-dir <フォルダ>   # numbers.json と progress.md
python3 -m unittest discover -s scripts/tests -p test_advisor_pack_trial_712.py -v
```

Python 3.9 以上。秘密・ネット・画面操作は不要（pyyaml はあれば使う）。

## 実行権限・停止条件

- 書く先は `output/<run_id>/` だけ（git に入れない・`output/.gitignore`）。フォルダ700・ファイル600。下書きを PR・Slack に貼らない。
- 秘密・口座・個人番号らしき行は読み捨て、件数だけ残す。機械の判定なので漏れはあり得る。入力には入れない。
- 両方読めて欠けなし＝成功、欠けあり＝部分成功、両方読めない＝失敗（下書きなし）。二重起動はロックで停止。
- `--apply`・送信・投稿・削除・DB・Drive の口は無い。
- 取り直し: n02 の入力を直して新しい run。論点の直し n06→n04、下書きの直し n09→n07（どちらも未接続）。次回の基準は本人が採用した物だけ。

## 未決・仮置き（勝手に確定しない）

正本は [`flow.json`](./flow.json) の `unconfirmed`（Q1〜Q7）。

## 報告先（追記）

### Slack 書き出し（FRIDAY／Jarvis 共通）

| ch | いつ |
|---|---|
| `#report` | 完了・定型・生存確認 |
| `#consult` | 要判断。末尾「次の担当」3行必須 |
| `#ops` | 障害・失敗・枠切れ |

`#consult` 末尾: `次: Grokで続行 | Jarvisに依頼 | 人判断のみ` ＋ `担当メモ` ＋ `橋渡し`  
正本: [`38_Slack書き出し_FRIDAY_Jarvis_20261018.md`](../../38_Slack書き出し_FRIDAY_Jarvis_20261018.md) · [`36_`](../../36_Slack_consult手渡し_次の担当_20261018.md)


## 7. 改善ログ

| 日付 | 内容 |
|---|---|
| 2026-10-09 | Phase D スタブ |
| 2026-12-31 | アイテム520: 既存11工程を維持して試運転版（dry-run）とテストを追加。候補のまま |
