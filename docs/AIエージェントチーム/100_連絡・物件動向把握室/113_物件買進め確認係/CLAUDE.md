# 物件買進め確認係

Slack `#deal-active` を KURASHIFT の写しとして棚卸しする係（2026-11-05 松野さん承認。2026-12-21 から試運転＝製作中）。詳細は [`flow.md`](./flow.md)。

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/113](https://jarvis-dashboard-amber.vercel.app/agent-team/113)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- FlowForge は移行期間の参考・読むだけ: [flow_RM18Xwo_pNXzMLpYwB9mU-pM](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_RM18Xwo_pNXzMLpYwB9mU-pM)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

- **FlowForge（移行期間の参考・読むだけ）**: [flow_RM18Xwo_pNXzMLpYwB9mU-pM](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_RM18Xwo_pNXzMLpYwB9mU-pM)
- 一覧・進捗: [`15_FlowForge全体系_進捗_20261010.md`](../../15_FlowForge全体系_進捗_20261010.md)
- 設計の流れ図（あれば）: [`flow.md`](./flow.md)

## 1. 役割

- やること: KURASHIFT で内見候補以上の案件を #deal-active に1案件1スレッドで載せる・段階変更で書き換える・14日動きなしを月曜朝に「どうしますか？」で聞く・休眠表示・松野さんが閉じた案件を7日後に削除
- やらないこと: 了承なしの対外送信・秘密の再掲・勝手な完了 close

## 2. 動き出す合図

- 目安: 時間／KURASHIFT進捗
- [x] 人が頼む（「deal-active 整理して」）
- [x] 時間（毎朝の見回り・月曜朝の確認）
- [x] 何かが届いたら（Slack ボタン）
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

## 5. 成果物の置き場

- このフォルダ: `logs/`
- 外部正本: （OneDrive / git-repos — 実装時に記入）

## 6. 作業手順（チェックリスト）

1. 対象データを読む
2. 手順どおり処理（未定義なら止めて `#consult`）
3. Slack に報告

## 6b. 試運転版（2026-12-21・余り枠シリーズ③・dry-run のみ）

流れ図 n01〜n08 の番号・順序・接続は変えず、読むだけで動く所から試運転にした。**本番の定時・Slack・Notion・Supabase への書き込みは何も足していない**（定時の登録・有効化は松野さんの了承後）。既存の `kurashift_deal_active_113.py`（毎朝の #deal-active 写し・月曜カード）には触れず、その関数（対象の判定・動いた日）をそのまま使う。

```bash
cd ~/git-repos && set -a && source .env.jarvis_private && set +a
python3 scripts/jarvis_deal_stall_113.py trial            # KURASHIFT の案件を読むだけ
python3 scripts/jarvis_deal_stall_113.py trial --sample   # 架空の見本で動かす
python3 scripts/jarvis_deal_stall_113.py status           # 直近の要約
python3 -m unittest scripts/tests/test_deal_stall_113.py  # テスト（架空データのみ）
```

| 工程 | 試運転でやること | まだやらない |
|---|---|---|
| n01 | 手動起動・停止スイッチ `JARVIS_DEAL_STALL_113_DISABLE` を読む | 毎日10:00の定時の登録 |
| n02 | `kurashift_re_deals`（と動いた日の元）を Supabase から**読むだけ**。読めなければ failed（停滞0件と扱わない） | 画面のスクレイピング（下書きの Playwright は不採用） |
| n03・n04 | 対象を絞り、14日動きなし・次回確認日超過・内見日超過を停滞に。優先度は日数のルール（高 30日以上／中 21日以上か内見日超過／低） | 閾値の確定（21・30 は仮置き） |
| n05 | 定型文の要約（AI なし）。物件名・地名・金額は出さず件数・段階・伏せた印だけ | AI での整形 |
| n07 | ローカルの記録だけ | Notion／管理 DB への追記 |
| n08 | 報告の型の文字を画面に出す | Slack #report／#ops への投稿 |
| n06 | （人の判断。求めない。回答の受け口は既存の月曜カード） | |

- 記録: `~/git-repos/.jarvis_state/113/`（`runs/<run_id>.json`・`daily_log.jsonl`・`latest.json`）。見本は `latest.json` を上書きしない。
- 報告の型（共通）: 1行目 `【113 物件買進め確認係：…】状態｜件｜次`。試運転の間は Slack に投稿しない。
- 本番へ上げる前に要る物: ①流れ図 U1〜U6 の確認（優先度の線・本番の保存先・既存の月曜カードとの重なり）②定時にするなら launchd/GHA の登録（松野さんの了承後）③昇格は `employee_buildout.py mark --id 113 --stage operational`（本人了承後）。

## 7. 改善ログ

| 日付 | 変更 |
|---|---|
| 2026-10-09 | ビルダー構成に合わせ候補フォルダ作成（ID 113） |
| 2026-11-05 | #deal-active 棚卸し＋KURASHIFT連携を担当に決定。flow.md に4点の型を記入 |
| 2026-11-06 | 実装①: `scripts/kurashift_deal_active_113.py`＋GHA `deal-active-113.yml`（手動・既定ドライラン） |
| 2026-11-07 | 実装②: 月曜の「どうしますか？」カード（続ける／保留／見送り／完了）＋ consult-action の `d113:` 受け口 |
| 2026-11-09 | 実装③: クローズ表示→7日後削除（Bot の投稿のみ）・休眠・手作業スレッドの紐付け（`config/deal_active_113_manual.yaml`） |
| 2026-12-21 | 試運転版（dry-run）を追加（§6b）。`scripts/jarvis_deal_stall_113.py`・テスト。読むだけ・送信なし・削除なし・本番の表なし。flow.json の n01〜n08 を埋め、段階を 設計中 → 製作中。定時は未登録 |

## 人に渡す時に変える所

書き方の手本: [`docs/人に渡せる作り_書き方の手本_20261212.md`](../../../人に渡せる作り_書き方の手本_20261212.md)。値はここに書かない（本物は `.env.jarvis_private`・GHA Secret）。変数の名前は [`config/personal.example.env`](../../../../config/personal.example.env) の「100室」の段。本体は `scripts/kurashift_deal_active_113.py`（GHA `deal-active-113.yml`）。

- 変数 `DEAL_ACTIVE_CHANNEL` … 写し先の Slack `#deal-active` のチャンネル ID（未設定だとコードの既定＝作った人のチャンネル。下の「まだ変数になっていない所」参照）
- 変数 `JARVIS_SUPABASE_URL`・`JARVIS_SUPABASE_SERVICE_ROLE_KEY` … 相手の KURASHIFT（`kurashift_re_deals` ほか）が入った Supabase。値は Secret
- 変数 `SLACK_BOT_TOKEN` … 相手のワークスペースの Bot（投稿・書き換え・削除・スレッド読み）。値は Secret
- ボタンの署名鍵 `DEAL_ACTIVE_113_ACTION_TOKEN`（無ければ `PROPERTY_GATE_ACTION_TOKEN`）… GHA とダッシュボード（Vercel の `/api/slack/consult-action`）で同じ値にする。値は Secret
- 手で立てたスレッドの紐付け … 実値（`#deal-active` の投稿の ts と案件の手掛かり）は公開リポに置かず、非公開リポ project-GE-private の `config/deal_active_113_manual.yaml` が正本（2026-12-21・アイテム578）。公開側は見本 `config/deal_active_113_manual.example.yaml`（`threads: []`）だけ。置き場は変数 `DEAL_ACTIVE_MANUAL_PATH`（無ければ checkout → 非公開リポの同じ相対パス、どちらも無ければ空で続ける）。GHA は非公開リポを読めないので、`link_manual` で使うときだけ Secret `DEAL_ACTIVE_113_MANUAL_YAML` に中身を入れる（未登録なら空で何もしない。毎朝の定時は `--link-manual` を使わないので影響なし）。相手には見本で渡し、相手のスレッドで書く
- 時刻 … 毎朝 07:30 JST（`deal-active-113.yml` の cron）。月曜だけ「どうしますか？」カード
- まだ変数になっていない所（渡す前に変数へ出すのが残り）:
  - `#deal-active` の既定のチャンネル ID … 定数 `DEAL_ACTIVE_CHANNEL`（GHA の env に `DEAL_ACTIVE_CHANNEL` が無いので、今は既定が効く。相手の GHA には変数を足す）
  - 案件一覧の画面の URL … 定数 `DEALS_UI`（作った人の KURASHIFT 画面）
  - 投稿の名前と顔 … `AGENT_USERNAME` と `apps/jarvis-dashboard/data/slackCaptainFaces.json`（`chat:write.customize` が無い Bot なら効かない）
- 未確認: ダッシュボード（Vercel）側に要る変数の全部（署名鍵は `apps/jarvis-dashboard/lib/dealActive113Core.ts` の `D113_SECRET_NAMES` で確認済み。ボタンの受け口は Slack の署名確認に `SLACK_SIGNING_SECRET` も要る＝`app/api/slack/consult-action/route.ts`）
- 未確認: flow.md の「日次の要約を `#report`」「失敗を `#ops`」は `scripts/kurashift_deal_active_113.py` に見当たらない（投稿先は `#deal-active` だけ。GHA の失敗の知らせの行き先も未確認）

## 入れる物の一覧

- Python 3.11（GHA）。足す物: `supabase`・`pyyaml`（GHA の pip 行と同じ）
- GHA の定時: `.github/workflows/deal-active-113.yml`（毎朝 07:30 JST・手動起動は既定ドライラン）と Secret `JARVIS_SUPABASE_URL`・`JARVIS_SUPABASE_SERVICE_ROLE_KEY`・`SLACK_BOT_TOKEN`・`DEAL_ACTIVE_113_ACTION_TOKEN`（または `PROPERTY_GATE_ACTION_TOKEN`）
- Supabase の表: KURASHIFT の `kurashift_re_deals`（`summary_json.slack_deal_active` に ts を持つ）・`deal_events`・台帳 `comm_items`／`comm_links`
- Slack アプリ: Bot を `#deal-active` に入れる。Interactivity の Request URL を相手のダッシュボードの `/api/slack/consult-action` に向ける（ボタンの受け口）
- ダッシュボード: `apps/jarvis-dashboard` を Vercel に置き、署名鍵を同じ値で入れる。Slack アプリの `SLACK_SIGNING_SECRET` も Vercel に入れる
- Mac では使わない（launchd なし）。手元で動かす時は `.env.jarvis_private` を読み込んでから `python scripts/kurashift_deal_active_113.py`（既定ドライラン）
