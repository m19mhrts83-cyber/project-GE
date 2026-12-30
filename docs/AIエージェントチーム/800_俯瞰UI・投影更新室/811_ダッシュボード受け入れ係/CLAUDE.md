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

- やること: Jarvis ダッシュボードの本番に出ている画面用データが main の正本と合っているかを点検し、食い違いを記録する（範囲は `/agent-team` の社員一覧と工程表・読むだけ）。2026-12-31 から運用（見張りと記録だけ）。
- やらないこと: 画面や元データを直す・ログイン・送信・削除・本番 DB の変更。更新と鮮度の見張りは 814（Jarvisダッシュボード更新係）の役目。

## 2. 動き出す合図（4種のいずれか）

- [x] 人が頼む
- [x] 時間（スケジュール）: 毎日17:45（Mac の launchd `com.matsunoma.jarvis.dashboard-acceptance-811`。時刻は仮置き＝flow.json の Q1）
- [ ] 何かが届いたら（イベント）:
- [ ] 変化・失敗を見回ったら:

## 3. 実行権限

| 方法 | 使う？ | 内容 |
|---|---|---|
| チャット・検索 | ○ | |
| 外部連携（API/MCP） | ○ | GitHub の配備を読むだけ（gh） |
| CLI | ○ | git・点検スクリプト |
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

- `~/git-repos/.jarvis_state/811/`（run.log・trial.log・runs/・latest.json。リポの外）
- 未決の問い Q1〜Q6: [`flow.md`](./flow.md)

## 6. 作業手順（読むだけ）

```bash
cd ~/git-repos
python3 scripts/jarvis_dashboard_acceptance_811.py run                # 本番の回（定時と同じ。記録だけ）
python3 scripts/jarvis_dashboard_acceptance_811.py trial              # 手の試運転（食い違いで終了コード1）
python3 scripts/jarvis_dashboard_acceptance_811.py trial --no-remote  # 問い合わせない（partial になる）
python3 scripts/jarvis_dashboard_acceptance_811.py trial --sample     # 架空の値
python3 scripts/jarvis_dashboard_acceptance_811.py status
zsh scripts/install_dashboard_acceptance_811_launchd.sh               # 定時の登録（main の checkout から・機械を変える操作）
python3 -m unittest scripts/tests/test_dashboard_acceptance_811.py scripts/tests/test_install_dashboard_acceptance_811_launchd.py
```

- 食い違いは **failed**、読めない所は **partial**（OK にしない）。`trial` は failed で終了コード1。`run` は記録できれば0（食い違いを定時の失敗にしない。知らせは未決）。
- 本番の回で書くのは記録フォルダと git fetch だけ。起票（n07）と Slack（n08）は入れていない（Q1〜Q6 を1問ずつ決めるまで）。送信0・削除0・お金0。
- 停止: `launchctl bootout gui/$(id -u)/com.matsunoma.jarvis.dashboard-acceptance-811`（手の実行は `JARVIS_DASHBOARD_811_DISABLE=1`）。`--apply`・`--post` は無い。
- ログ: `~/Library/Logs/jarvis_dashboard_acceptance_811/`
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
| 2026-12-31 | 運用へ（松野さん了承・範囲は見張りと記録だけ）。`run` と定時（launchd・毎日17:45 仮置き）を追加 |
