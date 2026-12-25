# 購入後クリエイティブ係

- **AIオートメーション（FlowForge）**: [flow_d4e_RNt_JmLxU7eqAEB2laAX](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_d4e_RNt_JmLxU7eqAEB2laAX)

| 項目 | 内容 |
|---|---|
| ID | 515 |
| 役割 | S10–S13（MAP/マイソク等）のDrive・Prompt同期点検 |
| 報告 | #ops |
| 状態 | 候補（2026-12-26 試運転版あり・定時なし） |
| 試運転 | `python3 scripts/jarvis_post_purchase_creative_trial_515.py trial`（手順は CLAUDE.md §6b） |

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/515](https://jarvis-dashboard-amber.vercel.app/agent-team/515)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- FlowForge は移行期間の参考・読むだけ: [flow_d4e_RNt_JmLxU7eqAEB2laAX](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_d4e_RNt_JmLxU7eqAEB2laAX)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->


## 空室 → 募集図面・周辺MAP（2026-12-19〜）

詳しくは [`空室募集図面_フロー_20261219.md`](./空室募集図面_フロー_20261219.md)。物件のデータ・設定は OneDrive（`_道具_空室から募集図面_*/notice_config.json` と物件の `募集チラシ/`）。

一言の入口（「◯◯の△号室が空く」）。物件名は設定の名前か別名。facts の下書き → 図面・MAP の下書きまで（送信・配置はしない）:

```bash
cd ~/git-repos && VACANCY_NOTICE_CONFIG="$(ls ~/Library/CloudStorage/OneDrive-*/*/*/*/_道具_空室から募集図面_*/notice_config.json | tail -1)" ~/selenium_env/venv/bin/python scripts/vacancy_flyer.py start --property 物件名 --room 号室
```

下書きの「要確認」と飾りの確認（工程3）:

```bash
cd ~/git-repos && ~/selenium_env/venv/bin/python scripts/vacancy_flyer.py check --facts 募集チラシ/facts/facts_号室_日付.json
```

見張り（毎日 8:10・18:10）の登録。main にマージして `~/git-repos` を追従してから:

```bash
~/git-repos/launchd/install_vacancy_notice_515_launchd.sh
```

見張りの手動の1回（当たりだけ #ai-hub に1行）:

```bash
~/git-repos/launchd/vacancy_notice_515_runner.sh
```

見張りを外す:

```bash
launchctl bootout gui/$(id -u)/com.matsunoma.jarvis.vacancy-notice-515
```
