> 2026-12-19 に 111（パートナー連絡整理係）へまとめた。正は 111。以下は残してある旧内容。

# LINE同期監視係

ビルダー「物件と連絡の見守り隊」由来の**候補**。手順・権限・報告を埋めてから Flowforge／運用に進む。

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/112](https://jarvis-dashboard-amber.vercel.app/agent-team/112)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- FlowForge は移行期間の参考・読むだけ: [flow_OOxjAupKzLROOX30fZVV6Mzo](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_OOxjAupKzLROOX30fZVV6Mzo)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

- **FlowForge（移行期間の参考・読むだけ）**: [flow_OOxjAupKzLROOX30fZVV6Mzo](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_OOxjAupKzLROOX30fZVV6Mzo)
- 一覧・進捗: [`15_FlowForge全体系_進捗_20261010.md`](../../15_FlowForge全体系_進捗_20261010.md)
- 設計の流れ図（あれば）: [`flow.md`](./flow.md)

## 1. 役割

- やること: （ビルダー上の担当をここに具体化）
- やらないこと: 了承なしの対外送信・秘密の再掲・勝手な完了 close

## 2. 動き出す合図

- 目安: 時間＋異常検知
- [ ] 人が頼む
- [ ] 時間
- [ ] 何かが届いたら
- [ ] 変化・失敗を見回ったら

## 3. 実行権限

| 方法 | 使う？ | 内容 |
|---|---|---|
| チャット・検索 | ○ | |
| 外部連携（API/MCP） | △ | |
| CLI | △ | |
| ブラウザ | △ | |
| 画面操作 | × | 送信・課金は人 |

**人が確かめる**: 外に出す・金・削除。

## 4. 報告先

| 種別 | 行き先 |
|---|---|
| 完了報告 | Slack `#ops` |
| 要判断 | Slack `#consult` |

### Slack 書き出し（FRIDAY／Jarvis 共通）

| ch | いつ |
|---|---|
| `#report` | 完了・定型・生存確認 |
| `#consult` | 要判断。末尾「次の担当」3行必須 |
| `#ops` | 障害・失敗・枠切れ |

`#consult` 末尾: `次: Grokで続行 | Jarvisに依頼 | 人判断のみ` ＋ `担当メモ` ＋ `橋渡し`  
正本: [`38_Slack書き出し_FRIDAY_Jarvis_20261018.md`](../../38_Slack書き出し_FRIDAY_Jarvis_20261018.md) · [`36_`](../../36_Slack_consult手渡し_次の担当_20261018.md)

## 5. 成果物の置き場

- このフォルダ: `logs/`
- 外部正本: （OneDrive / git-repos — 実装時に記入）

## 6. 作業手順（チェックリスト）

1. 対象データを読む
2. 手順どおり処理（未定義なら止めて `#consult`）
3. Slack に報告

## 7. 改善ログ

| 日付 | 変更 |
|---|---|
| 2026-10-09 | ビルダー構成に合わせ候補フォルダ作成（ID 112） |

## 人に渡す時に変える所

書き方の手本: [`docs/人に渡せる作り_書き方の手本_20261212.md`](../../../人に渡せる作り_書き方の手本_20261212.md)。値はここに書かない。変数の名前は [`config/personal.example.env`](../../../../config/personal.example.env) の「100室」の段。112 は候補で、この係のためのスクリプト・launchd・GHA はまだ無い（112 自身が持つ個人の値は無い）。見る対象は今ある LINE 取込（`line_unofficial_poc/`）なので、その設定がそのまま変える所になる。

- 変数 `LINE_UNOFFICIAL_AUTH_DIR` … 相手の LINE 認証（トークン）の置き場（未設定なら `line_unofficial_poc/.line_auth_local`・Git 対象外）
- 変数 `LINE_OPEN_CHAT_ROUTES_YAML` … 相手のオープンチャット → `5.やり取り.md` の経路表（見本 `line_unofficial_poc/open_chat_routes.example.yaml`。未設定なら同じフォルダの `open_chat_routes.yaml`）
- 変数 `LINE_CHRLINE_SQUARE_PROBE_MID`・`LINE_CHRLINE_SQUARE_PROBE_THREAD_MID` … 相手の Square probe に使うオープンチャット・スレッドの mid
- 変数 `YORITOORI_BASE_PATH` … 書き先のパートナー相談フォルダ（111 と同じ）
- 報告先の Slack … `#ops`／`#report` の Webhook（`SLACK_WEBHOOK_AI_TEAM_OPS`／`_REPORT`）。値は Secret
- 未確認: どの記録（ログの場所・Supabase の表）を「受信の記録」として読むか。実装時にこの節へ足す
- まだ変数になっていない所（渡す前に変数へ出すのが残り）:
  - 状態ファイルの置き場 … `Path.home()/git-repos/.jarvis_state/square_probe.json` が固定（`line_unofficial_poc/chrline_yoritoori_inbox_fetch.py`・`chrline_square_probe_phase0.py`）
  - launchd のラベル名 … `line_unofficial_poc/launchd/install_open_chat_launchd.sh` の `WATCH_LABEL`・`HEALTH_LABEL`（作った人の名前が入る。相手の名前に差し替え）

## 入れる物の一覧

- Python と CHRLINE（パッチ版）: `line_unofficial_poc/setup_phase_b_mac.sh` → `requirements.txt`（`PyYAML`・`httpx` ほか）。実行は必ず `./run_patch.sh` 経由
- LINE の認可: 初回だけ対話の QR ログイン（`./run_patch.sh chrline_qr_login_poc.py`）。常駐中は QR 禁止・公式 Mac 版 LINE と同時に使わない
- macOS のフルディスクアクセス: `/bin/zsh` と実行する Python（OneDrive へ書くため。手順は `line_unofficial_poc/launchd/README.md`）
- launchd（Mac）: `line_unofficial_poc/launchd/install_open_chat_launchd.sh`（常駐の watch と日次の healthcheck）・`launchd/install_line_export_poll_launchd.sh`（公式エクスポートの取込）
- launchd（オープンチャット関連）: `launchd/install_openchat_md_db_sync_launchd.sh`・`launchd/install_openchat_thread_rotation_launchd.sh`
- 112 専用に入れる物: まだ無い（候補段階）。新しい定時は作らない（flow.json 工程1。頼まれた時と、上の見張りが失敗した時に動く）
- 未確認: どの見張りの失敗で起こすかが決まるまで、追加の launchd・GHA は書けない
- Slack の Webhook（Secret 名は上の「変える所」）
