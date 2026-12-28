# 購入後クリエイティブ係

- **AIオートメーション（FlowForge）**: [flow_d4e_RNt_JmLxU7eqAEB2laAX](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_d4e_RNt_JmLxU7eqAEB2laAX)

| 項目 | 内容 |
|---|---|
| ID | 515 |
| 役割 | 空室の募集で使う写真と紹介文の足りない所を点検して、撮影の指示を作る |
| 報告 | 直しがある時 #report、読めない・書けない時 #ops |
| 状態 | 運用（2026-12-26〜・定時なし・手で呼ぶ） |
| 点検 | 下の「空室の下書きの後」（手順は CLAUDE.md §6b） |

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

空室の下書き（`start`／rental-visuals の手順）ができた後は、続けて素材の点検を1回呼ぶ（515・定時なし。直しがあれば facts の新しい版に記録して `#report`）:

```bash
cd ~/git-repos && ~/selenium_env/venv/bin/python scripts/jarvis_post_purchase_creative_trial_515.py run --apply --post
```

下書きの「要確認」と飾りの確認（工程3。facts は一番新しい版を指定する）:

```bash
cd ~/git-repos && ~/selenium_env/venv/bin/python scripts/vacancy_flyer.py check --facts 募集チラシ/facts/facts_号室_日付.json
```

見張り（毎日 8:10・18:10 に管理会社の解約通知メールを読む。AI なし・画面の操作なし）の登録。main にマージして `~/git-repos` を追従してから。plist は雛形 `launchd/com.matsunoma.jarvis.vacancy-notice-515.plist.template` の `__REPO__`・`__HOME__` を、このスクリプトが実際の場所に置き換えて作る:

```bash
bash ~/git-repos/launchd/install_vacancy_notice_515_launchd.sh --yes
```

登録せずに、出来上がる plist を見るだけ:

```bash
bash ~/git-repos/launchd/install_vacancy_notice_515_launchd.sh
```

見張りのログ（最後の行の `exit=` は 0＝新しい当たり・1＝なし・2＝読めない）:

```bash
tail -20 ~/Library/Logs/jarvis_515/vacancy_notice.out.log
```

見張りの手動の1回（当たりだけ #ai-hub に1行）:

```bash
~/git-repos/launchd/vacancy_notice_515_runner.sh
```

見張りを外す（plist も消す。ログと状態は残る）:

```bash
bash ~/git-repos/launchd/install_vacancy_notice_515_launchd.sh --uninstall
```
