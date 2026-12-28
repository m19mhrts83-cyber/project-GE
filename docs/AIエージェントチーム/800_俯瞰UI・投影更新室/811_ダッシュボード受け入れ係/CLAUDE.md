# ダッシュボード受け入れ係

複数ツール（Claude Code / Cursor / Codex / ChatGPT Work 等）から同じフォルダを開いて使う指示書。  
直した運用知見は**このファイルに追記**する（チャットだけの修正にしない）。

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/811](https://jarvis-dashboard-amber.vercel.app/agent-team/811)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- FlowForge は移行期間の参考・読むだけ: [flow_ju7-AkIAiaWd0Wustr5WjV-R](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_ju7-AkIAiaWd0Wustr5WjV-R)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

- **FlowForge（移行期間の参考・読むだけ）**: [flow_ju7-AkIAiaWd0Wustr5WjV-R](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_ju7-AkIAiaWd0Wustr5WjV-R)
- 一覧・進捗: [`15_FlowForge全体系_進捗_20261010.md`](../../15_FlowForge全体系_進捗_20261010.md)
- 設計の流れ図（あれば）: [`flow.md`](./flow.md)

## 1. 役割

- やること: Jarvis ダッシュボードの本番に出ている画面用データが main の正本と合っているかを点検し、食い違いを記録する（今は `/agent-team` の社員一覧と工程表・読むだけの試運転）。
- やらないこと: 画面や元データを直す・ログイン・送信・削除・本番 DB の変更。更新と鮮度の見張りは 814（Jarvisダッシュボード更新係）の役目。

## 2. 動き出す合図（4種のいずれか）

- [x] 人が頼む（今はこれだけ。自動で動かすかは未決＝flow.json の Q1）
- [ ] 時間（スケジュール）: （例: 毎朝9時）
- [ ] 何かが届いたら（イベント）:
- [ ] 変化・失敗を見回ったら:

## 3. 実行権限

| 方法 | 使う？ | 内容 |
|---|---|---|
| チャット・検索 | ○ | |
| 外部連携（API/MCP） | ○ | GitHub の配備を読むだけ（gh） |
| CLI | ○ | git・試運転スクリプト |
| ブラウザ | × | 画面は開かない（Q2 未決） |
| 画面操作 | × | |

**人が確かめる（必須）**: お金・外に出す・消す。食い違いが誤りか仕様の変更か。

## 4. 報告先

| 種別 | 行き先 |
|---|---|
| 完了報告 | Slack `#report` または `#ops`（体による） |
| 要判断・相談 | Slack `#consult` |
| Webhook（秘密） | env キー名のみ記す（URLは書かない）: `SLACK_WEBHOOK_…` |

### Slack 書き出し（FRIDAY／Jarvis 共通）

| ch | いつ |
|---|---|
| `#report` | 完了・定型・生存確認 |
| `#consult` | 要判断。末尾「次の担当」3行必須 |
| `#ops` | 障害・失敗・枠切れ |

`#consult` 末尾: `次: Grokで続行 | Jarvisに依頼 | 人判断のみ` ＋ `担当メモ` ＋ `橋渡し`  
正本: [`38_Slack書き出し_FRIDAY_Jarvis_20261018.md`](../../38_Slack書き出し_FRIDAY_Jarvis_20261018.md) · [`36_`](../../36_Slack_consult手渡し_次の担当_20261018.md)

## 5. 成果物の置き場

- `~/git-repos/.jarvis_state/811/`（trial.log・runs/・latest.json。リポの外）
- 未決の問い Q1〜Q6: [`flow.md`](./flow.md)

## 6. 作業手順（試運転・読むだけ）

```bash
cd ~/git-repos
python3 scripts/jarvis_dashboard_acceptance_811.py trial              # 本番の配備と main を突き合わせる
python3 scripts/jarvis_dashboard_acceptance_811.py trial --no-remote  # 問い合わせない（partial になる）
python3 scripts/jarvis_dashboard_acceptance_811.py trial --sample     # 架空の値
python3 scripts/jarvis_dashboard_acceptance_811.py status
python3 -m unittest scripts/tests/test_dashboard_acceptance_811.py
```

- 食い違いは **failed**（終了コード1）、読めない所は **partial**（OK にしない）。
- 停止: `JARVIS_DASHBOARD_TRIAL_811_DISABLE=1`。`--apply`・`--post` は無い。
- 画面の変更が本番に出ていない時は、main の画面の最新コミットに付いた commit status（`Vercel – jarvis-dashboard`）で分ける（読むだけ）:
  - failure／error → **failed**（`rate limited` は「Vercel の配備回数の上限で止まった」と出す）
  - pending → 60分までは待ち（unknown）、超えたら **failed**
  - status が読めない → 30分までは unknown。30分を超えたら、本番に無いことは確かなので mismatch
- 仮置きの値: 配備待ちの猶予30分（`DEPLOY_GRACE_MIN`）、pending を待つ上限60分（`PENDING_LIMIT_MIN`）。

## 7. 改善ログ

| 日付 | 変更 |
|---|---|
| 2026-12-27 | 読むだけの試運転 `jarvis_dashboard_acceptance_811.py` とテストを追加。flow.json を実物で埋め直し（Q1〜Q6 未決） |
| 2026-12-29 | n02 が配備の失敗（回数の上限）を「配備待ち」と取り違えたのを修正。Vercel の commit status を読んで分ける |
