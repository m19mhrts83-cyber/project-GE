# 仲介返信取込係

ID: **512**。部門: 不動産パイプライン実行室（500）。  
Grok S系の **Mac側検収・適用・停滞見回り**（調査本文の再発明はしない）。候補スタブ。

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/512](https://jarvis-dashboard-amber.vercel.app/agent-team/512)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- FlowForge は移行期間の参考・読むだけ: [flow_guoe9DBEATd6KvkKT_Jki0Kf](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_guoe9DBEATd6KvkKT_Jki0Kf)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

- **FlowForge（移行期間の参考・読むだけ）**: [flow_guoe9DBEATd6KvkKT_Jki0Kf](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_guoe9DBEATd6KvkKT_Jki0Kf)
- 一覧・進捗: [`15_FlowForge全体系_進捗_20261010.md`](../../15_FlowForge全体系_進捗_20261010.md)
- 設計の流れ図（あれば）: [`flow.md`](./flow.md)

## 1. 役割

- やること: 仲介返信・本日分のMac取込
- やらないこと: 対外送信の無断実行／Grok調査の丸写し再実装／秘密の再掲

## 2. 動き出す合図

- [ ] 人が頼む
- [ ] 時間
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

（設計時に埋める。対応Grok: プラン Phase C 表）

### 今動いている返信の取込（2026-12-29・アイテム740）

- **見回る案件**: `--poll-replies` は、返事待ち・返事ありの案件を全部読む（保管済みは除く）。以前は順番の無い200行だけで、大半を見ていなかった
- **スレッドが見つからない時**: 送信の記録と違う箱のことがあるので、estate／admin のもう片方も見る。両方に無い件数は結果の `failed_threads` に出る
- **自動の見送りから外す行**: 自分の問合せへの業者の返信の形（`scripts/jarvis_kurashift_re_reply_shape.py`）は、点数の低さとエリア外では見送りにしない。受付終了と30日放置は今まで通り
- **印**: 取込の時に `summary_json.vendor_reply` を付ける。元の案件が分かる時は別の行にせずつなぐ。分からない時は候補に残す（出し先の決め方は後の段）

## 人に渡す時に変える所

値はここに書かない（本物は `.env.jarvis_private` か GHA Secret。変数の名前の見本は `config/personal.example.env`、書き方の手本は `docs/人に渡せる作り_書き方の手本_20261212.md`）。512 はまだ候補（スタブ）で、今動いているのは GHA の返信取込だけ。

- 返信を読む Gmail … 相手の受信箱にする（admin／estate の2つの箱。認可は `GMAIL_ADMIN_TOKEN_B64`・`GMAIL_ESTATE_TOKEN_B64`）
- 送信元の控えのメール … `GMAIL_ADMIN_EMAIL`・`GMAIL_ESTATE_EMAIL`（返信を取り込む案件の送信記録に使う。未設定なら空のまま）
- 業者返信の下書きの送信元・署名 … `GMAIL_ESTATE_EMAIL`（`config/kurashift_re_vendor_reply_template.yaml` の `{from_email}`。未設定なら下書きを作らない）と、同じファイルの `from_name`・本文の名乗り
- 取込の時刻 … `.github/workflows/kurashift-re-daily-inquiry.yml` の cron（今は1日4回）
- 停止 … repo 変数 `JARVIS_INQUIRY_SEND_STOP`（送信の全停止）と、workflow の無効化（取込も止める）

## 入れる物の一覧

- GHA の定時: `.github/workflows/kurashift-re-daily-inquiry.yml`（`scripts/jarvis_kurashift_re_inquiry.py --poll-replies` が返信を取り込み、添付を保存して既読にする）
- Gmail の認可（Secret `GMAIL_CREDENTIALS_B64`・`GMAIL_ADMIN_TOKEN_B64`・`GMAIL_ESTATE_TOKEN_B64`。中身の型は書かない）
- Supabase（`JARVIS_SUPABASE_URL`・`JARVIS_SUPABASE_SERVICE_ROLE_KEY`）と KURASHIFT の表（`kurashift_re_deals`・`kurashift_re_deal_messages`・`kurashift_re_deal_events`）
- 非公開データの取り出し（Secret `PRIVATE_DATA_DEPLOY_KEY`。業者一覧などを重ねる）
- Python の部品: `google-api-python-client`・`google-auth-httplib2`・`google-auth-oauthlib`・`supabase`・`pyyaml`・`requests`

## 7. 改善ログ

| 日付 | 内容 |
|---|---|
| 2026-10-09 | Phase C スタブ作成（ID 512） |
| 2026-12-28 | 「人に渡す時に変える所」「入れる物の一覧」を足した（アイテム455） |
| 2026-12-29 | 返信の見回りの200行制限を外し、業者の返信が点数で自動の見送りになる穴を直した（アイテム740） |
