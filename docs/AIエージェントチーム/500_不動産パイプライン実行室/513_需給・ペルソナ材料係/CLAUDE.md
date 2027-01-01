# 需給・ペルソナ材料係

ID: **513**。部門: 不動産パイプライン実行室（500）。  
Grok S系の調査の **Mac側点検**（調査本文の再発明はしない）。状態: **運用**（2026-12-26 松野さん決定・Q1〜Q9 全部 A。図の本人確認は後追い）。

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

- やること: S3（需給）・S5（ペルソナ）の材料が届いているか、欠けがないか、案件の台帳へ反映されたかの点検（Q1: 点検と反映の確認だけ）。材料の頼み直しはしない（件数を知らせるだけ・Q5）
- やらないこと: 対外送信の無断実行／Grok調査の丸写し再実装／秘密の再掲／台帳への反映（既存 `scripts/jarvis_kurashift_obsidian_pick_sync.py` の役目・Q6。15分ごとの `launchd/bucho_inbox_poll_runner.sh` が取込と反映をする）

## 2. 動き出す合図

- [x] 人が頼む — §6b のコマンド
- [x] 時間 — 平日8:30（launchd・Q2）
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
| 欠け・未反映が前の回より増えた時（Q7） | Slack `#report` |
| 読めない・送れない | Slack `#ops` |
| 要判断 | Slack `#consult` |

### Slack 書き出し（FRIDAY／Jarvis 共通）

| ch | いつ |
|---|---|
| `#report` | 完了・定型・生存確認 |
| `#consult` | 要判断。末尾「次の担当」3行必須 |
| `#ops` | 障害・失敗・枠切れ |

`#consult` 末尾: `次: Grokで続行 | 大佐に依頼 | 人判断のみ` ＋ `担当メモ` ＋ `橋渡し`  
正本: [`38_Slack書き出し_FRIDAY_Jarvis_20261018.md`](../../38_Slack書き出し_FRIDAY_Jarvis_20261018.md) · [`36_`](../../36_Slack_consult手渡し_次の担当_20261018.md)

## 5–6. 成果物・手順

工程は [`flow.json`](./flow.json) の n01〜n08。決定は同じ file の `decisions`（問いの本文は [`未決の一覧_20261226.md`](./未決の一覧_20261226.md)）。

### 6b. 動かし方

```bash
cd ~/git-repos && set -a && source .env.jarvis_private && set +a
~/selenium_env/venv/bin/python scripts/jarvis_demand_persona_trial_513.py run --dry-run   # 送らず確かめる
~/selenium_env/venv/bin/python scripts/jarvis_demand_persona_trial_513.py status
python3 scripts/jarvis_demand_persona_trial_513.py trial --sample   # 架空の値
zsh scripts/install_demand_persona_513_launchd.sh                  # 定時の登録（平日8:30）
```

- 読む: `☆Real_Estate_Pick` の `*_S3.md`（ローカル）と `kurashift_re_deals`（select だけ）
- 削除・台帳とノートへの書き込み・Drive からの取込はしない
- `run` は前の回より増えた時だけ `#report`（案件と欠けの組で比べる。同じ案件は新しいノートだけ）。初回は覚えるだけ
- 記録: `~/.jarvis_state/513/`（runs・daily_log.jsonl・latest.json・baseline.json）／ログ: `~/Library/Logs/jarvis_demand_persona_513/`
- 停止: `JARVIS_DEMAND_PERSONA_513_DISABLE=1`／戻し方: `launchctl bootout gui/$(id -u)/com.matsunoma.jarvis.demand-persona-513`
- 相手の環境で変える所・要る物: 下の「人に渡す時に変える所」「入れる物の一覧」

## 人に渡す時に変える所

値はここに書かない（本物は `.env.jarvis_private`。変数の名前の見本は `config/personal.example.env`、書き方の手本は `docs/人に渡せる作り_書き方の手本_20261212.md`）。

- 材料のノートの場所 … `KURASHIFT_PICK_DIR`（無ければ `JARVIS_OBSIDIAN_VAULT` の下の `☆Real_Estate_Pick`）
- 案件の台帳 … `JARVIS_SUPABASE_URL`・`JARVIS_SUPABASE_SERVICE_ROLE_KEY`（読むだけ）
- 報告の出口 … Slack の Webhook（`scripts/jarvis_slack_webhook_post.py` が読む。`#report`・`#ops`）
- 定時 … 平日8:30（`scripts/install_demand_persona_513_launchd.sh` が作る launchd。時刻は同じファイル）
- 記録の置き場 … `DEMAND513_STATE_DIR`（既定 `~/.jarvis_state/513/`）
- 停止 … `JARVIS_DEMAND_PERSONA_513_DISABLE=1`

## 入れる物の一覧

- Mac の Python 環境（既定は `~/selenium_env/venv/bin/python`）。足す物: `pyyaml`・`supabase`
- 点検の本体: `scripts/jarvis_demand_persona_trial_513.py`（`run`・`status`・`trial --sample`）
- 定時: `scripts/install_demand_persona_513_launchd.sh` と `launchd/demand_persona_513_runner.sh`
  - ランナーの確かめ: `launchd/demand_persona_513_runner.sh --check`（鍵・Webhook の有無、Python と pyyaml・supabase、ノートの置き場と件数。通信・送信・書き込みなし。足りなければ終了コード 1）／`--dry-run`（読むだけで送らない・前回の値も変えない）。設定の見本は `config/demand_persona_513_runner.example.env`、テストは `scripts/tests/test_demand_persona_513_runner.py`。画面（Selenium・ブラウザ）は使わないので画面ロック中でも動く
- 材料の取込と台帳への反映（513 はしない・前提として要る）: `scripts/jarvis_kurashift_obsidian_pick_sync.py` と `launchd/bucho_inbox_poll_runner.sh`（15分ごと）
- Slack の Webhook（`#report`・`#ops`）

## 7. 改善ログ

| 日付 | 内容 |
|---|---|
| 2026-10-09 | Phase C スタブ作成（ID 513） |
| 2026-12-26 | 試運転版（dry-run）と flow.json の埋め直し・未決 Q1〜Q9（アイテム520） |
| 2026-12-26 | Q1〜Q9 確定（全部 A）で運用へ。前回と比べる報告・平日8:30の定時 |
| 2026-12-28 | 「人に渡す時に変える所」「入れる物の一覧」を足した（アイテム455） |
| 2027-01-01 | ランナーの設定（Python・ログ置き場・残す日数）を外へ出し、--check・--dry-run・使い方・テストを足した。.env が無い日は何も動かさず止まる（アイテム570） |
