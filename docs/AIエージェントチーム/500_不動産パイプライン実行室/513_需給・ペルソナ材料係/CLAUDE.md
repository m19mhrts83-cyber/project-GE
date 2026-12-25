# 需給・ペルソナ材料係

ID: **513**。部門: 不動産パイプライン実行室（500）。  
Grok S系の **Mac側検収・適用・停滞見回り**（調査本文の再発明はしない）。候補スタブ。

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/513](https://jarvis-dashboard-amber.vercel.app/agent-team/513)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- FlowForge は移行期間の参考・読むだけ: [flow_dd86n-D2nu5pFF1iiQiqRcoc](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_dd86n-D2nu5pFF1iiQiqRcoc)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

- **FlowForge（移行期間の参考・読むだけ）**: [flow_dd86n-D2nu5pFF1iiQiqRcoc](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_dd86n-D2nu5pFF1iiQiqRcoc)
- 一覧・進捗: [`15_FlowForge全体系_進捗_20261010.md`](../../15_FlowForge全体系_進捗_20261010.md)
- 設計の流れ図（あれば）: [`flow.md`](./flow.md)

## 1. 役割

- やること: S3（需給）・S5（ペルソナ）の材料が届いているか、欠けがないか、案件の台帳へ反映されたかの点検（受け持ちの範囲は未決 Q1）
- やらないこと: 対外送信の無断実行／Grok調査の丸写し再実装／秘密の再掲／台帳への反映（既存 `scripts/jarvis_kurashift_obsidian_pick_sync.py` の役目・Q6）

## 2. 動き出す合図

- [x] 人が頼む — 試運転のコマンド（§6b）
- [ ] 時間（定時は未登録・Q2）
- [ ] 何かが届いたら
- [ ] 変化・失敗を見回ったら:

## 3. 実行権限

| 方法 | 使う？ | 内容 |
|---|---|---|
| チャット・検索 | ○ | |
| CLI | ○ | KURASHIFT／yoritoori 系（ゲート遵守） |
| ブラウザ | △ | |
| 画面操作 | × | 送信は人 |

**人が確かめる**: 対外送信・金・削除。

## 4. 報告先

| 種別 | 行き先 |
|---|---|
| 完了報告 | Slack `#report` |
| 要判断 | Slack `#consult` |

### Slack 書き出し（FRIDAY／Jarvis 共通）

| ch | いつ |
|---|---|
| `#report` | 完了・定型・生存確認 |
| `#consult` | 要判断。末尾「次の担当」3行必須 |
| `#ops` | 障害・失敗・枠切れ |

`#consult` 末尾: `次: Grokで続行 | Jarvisに依頼 | 人判断のみ` ＋ `担当メモ` ＋ `橋渡し`  
正本: [`38_Slack書き出し_FRIDAY_Jarvis_20261018.md`](../../38_Slack書き出し_FRIDAY_Jarvis_20261018.md) · [`36_`](../../36_Slack_consult手渡し_次の担当_20261018.md)

## 5–6. 成果物・手順

工程は [`flow.json`](./flow.json) の n01〜n08。未決は [`未決の一覧_20261226.md`](./未決の一覧_20261226.md)。

### 6b. 試運転（dry-run・読むだけ）

```bash
cd ~/git-repos && set -a && source .env.jarvis_private && set +a
~/selenium_env/venv/bin/python scripts/jarvis_demand_persona_trial_513.py trial
~/selenium_env/venv/bin/python scripts/jarvis_demand_persona_trial_513.py status
python3 scripts/jarvis_demand_persona_trial_513.py trial --sample   # 架空の値
```

- 読む: `☆Real_Estate_Pick` の `*_S3.md`（ローカル）と `kurashift_re_deals`（select だけ）
- 送信・削除・台帳とノートへの書き込み・Drive からの取込はしない
- 記録: `~/.jarvis_state/513/`（runs・daily_log.jsonl・latest.json）
- 停止: `JARVIS_DEMAND_PERSONA_513_DISABLE=1`／戻し方: 定時を登録していないので、実行しないだけ
- 相手の環境で変える所: ノートの場所（`KURASHIFT_PICK_DIR`／`JARVIS_OBSIDIAN_VAULT`）・`JARVIS_SUPABASE_URL`・`JARVIS_SUPABASE_SERVICE_ROLE_KEY`。要る物: Python・`pyyaml`・`supabase`

## 7. 改善ログ

| 日付 | 内容 |
|---|---|
| 2026-10-09 | Phase C スタブ作成（ID 513） |
| 2026-12-26 | 試運転版（dry-run）と flow.json の埋め直し・未決 Q1〜Q9（アイテム520） |
