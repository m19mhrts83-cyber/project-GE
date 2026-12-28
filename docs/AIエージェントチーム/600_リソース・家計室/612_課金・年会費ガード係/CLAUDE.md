# 課金・年会費ガード係

ID: **612**。Phase D スタブ。

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/612](https://jarvis-dashboard-amber.vercel.app/agent-team/612)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- FlowForge は移行期間の参考・読むだけ: [flow_1SiiCbmQIq7YL560XmunCwBY](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_1SiiCbmQIq7YL560XmunCwBY)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

- **FlowForge（移行期間の参考・読むだけ）**: [flow_1SiiCbmQIq7YL560XmunCwBY](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_1SiiCbmQIq7YL560XmunCwBY)
- 一覧・進捗: [`15_FlowForge全体系_進捗_20261010.md`](../../15_FlowForge全体系_進捗_20261010.md)
- 設計の流れ図（あれば）: [`flow.md`](./flow.md)

## 報告先（追記）

### Slack 書き出し（FRIDAY／Jarvis 共通）

| ch | いつ |
|---|---|
| `#report` | 完了・定型・生存確認 |
| `#consult` | 要判断。末尾「次の担当」3行必須 |
| `#ops` | 障害・失敗・枠切れ |

`#consult` 末尾: `次: Grokで続行 | Jarvisに依頼 | 人判断のみ` ＋ `担当メモ` ＋ `橋渡し`  
正本: [`38_Slack書き出し_FRIDAY_Jarvis_20261018.md`](../../38_Slack書き出し_FRIDAY_Jarvis_20261018.md) · [`36_`](../../36_Slack_consult手渡し_次の担当_20261018.md)

## 人に渡す時に変える所

- まだ無い（この社員フォルダ内に実行スクリプト・実設定はなく、個人の値を持つ実装も確認できない）。

## 入れる物の一覧

- まだ無い（社員フォルダには `TASK.md`、`flow.json`／`flow.md`、README、空の `config/`・`scripts/` とチェックリストがあるが、実行スクリプト、依存定義、定時起動設定は確認できない）。


## 7. 改善ログ

| 日付 | 内容 |
|---|---|
| 2026-10-09 | Phase D スタブ |

## 人に渡す時に変える所

値はここに書かない（本物は `.env.jarvis_private` か GHA Secret。変数の名前の見本は `config/personal.example.env`、書き方の手本は `docs/人に渡せる作り_書き方の手本_20261212.md`）。現状は候補（スタブ）で、実際に動くのは月次確認と一覧の取込だけ。

- 課金・サブスクの一覧 … `config/subscriptions.yaml`（相手の契約に作り直す。作った人の一覧は渡さない）
- 月次確認を止める … 変数 `JARVIS_BILLING_MONTHLY_DISABLE`（`scripts/jarvis_billing_monthly_check.py`）
- 一覧の送り先（ダッシュボードの DB） … 変数 `JARVIS_SUPABASE_URL`・`JARVIS_SUPABASE_SERVICE_ROLE_KEY`（`scripts/jarvis_subscriptions_push.py`。値は非公開 env）
- 年会費・カード退会の操作 … 取り消せないので、相手本人の了承がある時だけ手で（`scripts/jarvis_vpass_pp_cancel.py` の変数は `config/personal.example.env` の Vpass の節）
- 報告先の Slack … 相手のチャンネルに直す（作った人の通知先を使わない）

## 入れる物の一覧

- Python 環境（`pyyaml`）。Python の場所は変数 `JARVIS_PYTHON_MAC`（無ければ `~/selenium_env/venv/bin/python`）
- 課金・サブスクの一覧 `config/subscriptions.yaml` と、状態の置き場 `.jarvis_state/`（月次確認の記録）
- ダッシュボードの DB（`subscription_services` の表）
- 月次の起動（launchd か GHA。本線は GHA か launchd）
