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

- やること: KURASHIFT で内見候補以上の案件を #deal-active に1案件1スレッドで載せる・段階変更で書き換える・14日動きなしを月曜朝に「どうしますか？」で聞く・休眠表示・松野さんが閉じた案件を7日後に削除（#deal-active だけ。#物件購入 では「クローズ」表示で残す）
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

## 6b. 停滞の見回り（2026-12-21 試運転 → 同日 本番の形を決定）

流れ図 n01〜n08 の番号・順序・接続は変えていない。2026-12-21 松野さん（#ai-hub）の3問の答え:

| 問 | 答え | 入れた所 |
|---|---|---|
| Q1 優先度の線（n04） | B: **14日動きなし＝中・21日以上＝高**。内見日を過ぎた物は中（21日以上なら高）。次回確認日の超過だけ＝低 | `jarvis_deal_stall_113.py` の `MID_DAYS`・`HIGH_DAYS` |
| Q2 記録の置き場（n07） | 松野さんの案: **Supabase の表で管理し、Jarvis ダッシュボードで見る** | 表 `public.deal_stall_113_runs`（`apps/jarvis-dashboard/supabase/migrations/20261221_deal_stall_113_runs.sql`）・画面 `/deal-stall-113` |
| Q3 知らせ方（n01・n08） | A: **月曜カードに寄せる**。見回りはカードの頭の1行だけ・新しい定時は作らない・失敗は `#ops` | `kurashift_deal_active_113.py`（月曜の回で `monday_head` を呼ぶ）・GHA `deal-active-113.yml` の失敗の段 |

判断ログ: `owner_decisions`（surface=slack・employee=113・target アイテム520）。理由は本人が書いていないので空欄。

```bash
cd ~/git-repos && set -a && source .env.jarvis_private && set +a
python3 scripts/jarvis_deal_stall_113.py run              # 本番を1回: 読んで deal_stall_113_runs に1行（Slack なし）
python3 scripts/jarvis_deal_stall_113.py trial            # 試運転: 読むだけ（表にも書かない）
python3 scripts/jarvis_deal_stall_113.py trial --sample   # 架空の見本
python3 -m unittest scripts/tests/test_deal_stall_113.py  # テスト（架空データのみ）
```

| 工程 | 本番でやること |
|---|---|
| n01 | 既存の GHA `deal-active-113.yml`（毎朝 07:30）の**月曜の回**で起動。手動は `run`。停止スイッチ `JARVIS_DEAL_STALL_113_DISABLE` |
| n02 | `kurashift_re_deals`（と動いた日の元）を**読むだけ**。読めなければ failed（停滞0件と扱わない） |
| n03・n04 | 14日動きなし・次回確認日超過・内見日超過を停滞に。優先度は上の Q1 |
| n05 | 定型文（AI なし） |
| n06 | 人の判断は既存の「どうしますか？」ボタン |
| n07 | `deal_stall_113_runs` に1回1行（件数・段階・日数・案件 id だけ。物件名・取引先・金額は入れない。名前は画面で引く）。dry-run・見本は書かない |
| n08 | 月曜カードの頭に `見回り: 停滞 N件（高／中／低）…｜一覧` の1行。聞く案件0件の週はカードごと出ない。失敗は終了コード 1 → `#ops` |

- 手元の記録: `~/git-repos/.jarvis_state/113/`（`runs/`・`daily_log.jsonl`・`latest.json`）。
- 本番の表は**マイグレーション未適用**（大佐の点検の後に当てる）。表ができる前に月曜の回が走ると記録が書けず `#ops` に失敗が出るので、PR のマージは表を作った後。
- 昇格（製作中→運用中）は `employee_buildout.py mark --id 113 --stage operational`（表を作り、初回の月曜を確かめてから・本人了承後）。

## 6c. 物件購入のスレッドの台帳（アイテム740・`SLACK_CHANNEL_PURCHASE` を入れるまで動かない）

物件購入の話を「1物件＝1スレッド」にするための部品。`scripts/jarvis_purchase_thread.py`。113・516 などが後の段で同じ物を呼ぶ。

- **同じ物件とみなす順**: メールのスレッド → `duplicate_of` → 掲載 URL → 番地まで同じ住所＋同じ値段。1つに決まった時だけ自動
- **人に聞く時**: 業者＋値段＋地名、町名だけ、2つ以上に当たる時。業者のスレッドに候補を添える
- **覚える所**: `sync_meta` の `purchase_thread:<代表の案件>` と `purchase_msg:<メールの要約>:<スレッド>`。表は足さない
- **二重を防ぐ**: 親を立てる前に席を新規追加で取る。席だけあって親が無い物は、自動で立て直さず知らせる
- **鍵の番号**: 扱いが決まるまで伏せる。鍵の言葉の近くの数字を伏せ、漢数字や英字で伏せきれない恐れがある時は本文を出さない
- **止める手段**: `SLACK_CHANNEL_PURCHASE` が空の間は、台帳にも書けない
- **試し見**: `python scripts/jarvis_purchase_thread.py preview --days 30`（件数だけ。DB にも Slack にも書かない）

### 113 の動き（PR4）

- **既にあるスレッド**: 案件に保存した `channel`＋`ts` の組へ。続き・書き換え・月曜カードも同じ組
- **新しいスレッド**: `SLACK_CHANNEL_PURCHASE` がある時だけ #物件購入 へ、上の席を取って1物件1本。空なら今までどおり #deal-active
- **対象の追加**: 変数がある時だけ「業者の返信が来た案件」（段階は「返事あり」）。見送り・閉じた物件は、返事だけでは開き直さない
- **担当・次の一手・期限**: /deals と同じ星取表の判定（`/api/re/summary?view=board`）を読む。鍵 `KURASHIFT_SUMMARY_TOKEN` が無い・読めない時は段階から出す。期限が無ければ「期限なし」
- **月曜カード**: #deal-active の分は今までの1枚。ほかは物件のスレッドの中に1物件1枚（松野さん宛て）
- **見回りの1行**: #deal-active のカードの頭に付くので、そちらの対象が0件になると Slack には出ない（記録と画面 `/deal-stall-113` は続く）
- **閉じた後**: #deal-active 以外では消さず「クローズ」表示で残す。変数を空に戻しても消さない

**有効にする順番（変数を先に入れない）**

1. Bot を #物件購入 に招待し、鍵の番号の扱いを松野さんが決める
2. 非公開リポの `config/deal_active_113_manual.yaml` の、#物件購入 に手で立てた親の行に `channel` と `ts` を書く
3. Mac で1回 `python scripts/kurashift_deal_active_113.py --relink`（件数の確認）→ `--relink --apply`
4. GHA の Secret に `KURASHIFT_SUMMARY_TOKEN`、最後に `SLACK_CHANNEL_PURCHASE`（GHA と Mac の両方）

- 3 より先に変数を入れると、今ある親とは別に新しい親が立ち、1物件2本になる
- 3 を済ませた物件は、変数が空でも続きが #物件購入 に出る

## 7. 改善ログ

| 日付 | 変更 |
|---|---|
| 2026-10-09 | ビルダー構成に合わせ候補フォルダ作成（ID 113） |
| 2026-11-05 | #deal-active 棚卸し＋KURASHIFT連携を担当に決定。flow.md に4点の型を記入 |
| 2026-11-06 | 実装①: `scripts/kurashift_deal_active_113.py`＋GHA `deal-active-113.yml`（手動・既定ドライラン） |
| 2026-11-07 | 実装②: 月曜の「どうしますか？」カード（続ける／保留／見送り／完了）＋ consult-action の `d113:` 受け口 |
| 2026-11-09 | 実装③: クローズ表示→7日後削除（Bot の投稿のみ）・休眠・手作業スレッドの紐付け（`config/deal_active_113_manual.yaml`） |
| 2026-12-21 | 3問の答え（Q1=B・Q2=Supabase＋ダッシュボード・Q3=A）を反映（§6b）。表 `deal_stall_113_runs`・画面 `/deal-stall-113`・月曜カードの頭の1行・失敗は #ops。flow.json の n01・n04・n07・n08 を確定 |
| 2026-12-21 | 試運転版（dry-run）を追加（§6b）。`scripts/jarvis_deal_stall_113.py`・テスト。読むだけ・送信なし・削除なし・本番の表なし。flow.json の n01〜n08 を埋め、段階を 設計中 → 製作中。定時は未登録 |
| 2026-12-29 | #物件購入 への移行（§6c・アイテム740 PR4）: 保存した channel＋ts で動かす・`--relink`・返事ありを対象に・物件ごとの月曜カード・#deal-active 以外は消さない。変数が空なら今までどおり |
| 2026-12-29 | 物件購入のスレッドの台帳（見分け・席取り・鍵の番号の伏せ・試し見）を足した（§6c・アイテム740）。投稿と定時はまだ |

## 人に渡す時に変える所

書き方の手本: [`docs/人に渡せる作り_書き方の手本_20261212.md`](../../../人に渡せる作り_書き方の手本_20261212.md)。値はここに書かない（本物は `.env.jarvis_private`・GHA Secret）。変数の名前は [`config/personal.example.env`](../../../../config/personal.example.env) の「100室」の段。本体は `scripts/kurashift_deal_active_113.py`（GHA `deal-active-113.yml`）。

- 変数 `DEAL_ACTIVE_CHANNEL` … 写し先の Slack `#deal-active` のチャンネル ID（未設定だとコードの既定＝作った人のチャンネル。下の「まだ変数になっていない所」参照）
- 変数 `SLACK_CHANNEL_PURCHASE` … 新しいスレッドの行き先（#物件購入）。空なら `#deal-active`。入れる順番は §6c
- 変数 `KURASHIFT_SUMMARY_TOKEN` … 星取表を読む鍵（任意）。値は Secret
- 変数 `SLACK_OWNER_USER_ID` … 物件ごとの月曜カードの宛先（任意）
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
