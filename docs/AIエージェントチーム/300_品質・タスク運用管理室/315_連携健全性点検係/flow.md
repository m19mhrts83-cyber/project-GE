# フロー — 連携健全性点検係（315）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/315](https://jarvis-dashboard-amber.vercel.app/agent-team/315)と、このフォルダの [`flow.json`](./flow.json)
- FlowForge は移行期間の参考・読むだけ: [flow_S5g_i7CCiE0P6RKIp2_MkMTA](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_S5g_i7CCiE0P6RKIp2_MkMTA)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

- FlowForge（設計図）: [flow_S5g_i7CCiE0P6RKIp2_MkMTA](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_S5g_i7CCiE0P6RKIp2_MkMTA)
- **一目の流れ図**: [`docs/flow-overview.html`](./docs/flow-overview.html)（**Gmail token 含む3系統**）
- **実行エンジン（本線）**: GitHub Actions `ops-health-315.yml`
- **Mac補完**: launchd 日曜 21:45 `--remediate-once`
- 実装CLI: `scripts/jarvis_ops_health_315.py`

## 点検対象（3系統・2026-10-15）

| # | 系統 | 誰がいつ | 異常時 |
|---|---|---|---|
| 1 | **WeStudy / GHA** | GHA 日曜21:00（本線） | 再実行は人（#consult） |
| 2 | **LINE オプチャ** | Mac 日曜21:45 | 既知復旧1回 → ダメなら人 |
| 3 | **Gmail OAuth token** | Mac 日曜21:45（token JSON） | **再同意は人のみ**（`reauth_estate_gmail_send.py` 等） |

```mermaid
flowchart LR
  subgraph gha [日曜21:00 GHA]
    W[WeStudy点検]
    Skip[オプチャ/Gmailはスキップ]
  end
  subgraph mac [日曜21:45 Mac]
    W2[WeStudy再確認]
    OC[オプチャ＋1回トライ]
    GM[Gmail tokenヘルス]
  end
  gha -->|#ops| Ops[Slack #ops]
  mac -->|#ops| Ops
  mac -->|未解決・再同意要| Con[Slack #consult]
  Con --> Human[人がブラウザ/QR]
```

## きっかけ（確定 2026-10-11）

| 種別 | 正 |
|---|---|
| **本線・時間** | **毎週日曜 21:00 JST** — GHA cron（UTC 日曜 12:00） |
| **Mac補完・時間** | **毎週日曜 21:45 JST** — launchd `--remediate-once`（Gmail含む） |
| 副・イベント | WeStudy 週次 GHA の Fail 通知が来たら（手動可） |
| 副・手動 | `workflow_dispatch` または Mac で CLI |
| 使わない | 旧 launchd 日曜 09:15／パートナー確認を復旧の必須経路にすること |

## ゴール・報告（具体）

| 項目 | 正 |
|---|---|
| **報告先** | Slack **`#ops`**（Webhook `SLACK_WEBHOOK_AI_TEAM_OPS`） |
| **要判断** | Slack **`#consult`**（1回トライ後も未解決／Gmail再同意要） |
| **出さない** | `#report`／「チャットに報告」 |
| **1通の中身** | 判定・WeStudy・オプチャ・**Gmail token**・トライ結果（Mac時）・フローURL |
| **ログ** | 社員フォルダ `logs/` ／ Mac `~/Library/Logs/jarvis_ops_health_315/` |

## 型

1. **起動** — GHA 日曜21:00 → `#ops`（WeStudy検知。GmailはMacへ）
2. **1回トライ** — Mac 日曜21:45 → オプチャ既知復旧1回 ＋ **Gmail点検** → 再点検
3. **Slack `#ops`** — OK／修正済／未解決
4. **未解決** — `#consult`（Gmailは是正コマンド付き）

## 最小実装

```bash
cd ~/git-repos && set -a && source .env.jarvis_private && set +a
~/selenium_env/venv/bin/python scripts/jarvis_ops_health_315.py --cloud --post --mark-checked
~/selenium_env/venv/bin/python scripts/jarvis_ops_health_315.py --remediate-once --post --mark-checked
```

## 改善ログ（フロー側）

| 日付 | 変更 |
|---|---|
| 2026-10-09 | 型だけ記載 |
| 2026-10-11 | CLI 実装・#ops 報告1通まで |
| 2026-10-11 | **本線を GHA 日曜21:00 に確定** |
| 2026-10-11 | Mac 21:45 `--remediate-once`（検知→1回トライ→結果） |
| 2026-10-15 | Gmail token ヘルスを Mac 点検に追加（cloud はスキップ） |
| 2026-10-15 | `docs/flow-overview.html` で3系統を可視化 |

## 315-A 実装照合（2026-11-22）

確定FlowForge（9ノード）の工程対応と差分は [315a-alignment](docs/315a-alignment.md)。GHA履歴→Square（常駐watchの状態ファイル自動判定）→CHRLINE health（.venv子プロセス）の順で収集する。Macの既知復旧1回とGmail点検を維持し、点検後の状態を報告する。途中の人の承認ノードは置かず、未解決事項の#consult連携を維持する。
