# フロー — 物件一次判定係（114）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/114](https://jarvis-dashboard-amber.vercel.app/agent-team/114)と、このフォルダの [`flow.json`](./flow.json)
- FlowForge は移行期間の参考・読むだけ: [flow_O1OMOoN2vkVf9SKLD9T_mvBy](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_O1OMOoN2vkVf9SKLD9T_mvBy)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

- FlowForge（設計図）: [flow_O1OMOoN2vkVf9SKLD9T_mvBy](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_O1OMOoN2vkVf9SKLD9T_mvBy)
- **実行エンジン（本線）**: Mac Python（Cursor 不要）
  - `scripts/jarvis_property_gate_degraded.py`（heal＋scan＋post）
  - `scripts/jarvis_property_gate_114.py`
- **定期**: launchd `property-gate-114` **毎日 11:15**／朝バンドル（Grok取込直後）／昼 Grok取込 runner 末尾
- 正本: [`23_物件進行ゲート_…`](../../23_物件進行ゲート_Grok調査_20261012.md) · 上限時 [`24_…`](../../24_Jarvis上限時_物件進行ゲート_次善策_20261012.md)

## 送信経路は 114→511 の1本（2026-12-05 松野さん依頼）

| # | 経路 | 種別 | 2026-12-05 以降 |
|---|---|---|---|
| 1 | GHA `kurashift-re-daily-inquiry`（1日4回）Step 4 Tier3 | プログラム | **直接送信をやめた**。候補（即死KW除外・1社1日1通）を 114 の振分（`classify_lane`）へ。A→511 キュー、B→Mac の 114 定期が `#consult`、C→報告のみ |
| 2 | 114 A レーン（`--auto-a-send`／Tier3 から） | プログラム | 511 の送信キュー（`enqueue_inquiry_job`, auto）へ |
| 3 | B の Yes（Slack／CLI `jarvis_property_gate_511.py`） | 人→プログラム | 511 の送信キューへ（`--direct` は Mac で即送信） |
| 4 | trade-desk 画面の手動・Tier2 一括 | 人→プログラム | 同じ送信キュー（`re_deal_inquiry_send`）へ積む（既存のまま） |
| 5 | 送信キューの実行: Mac job worker | プログラム | `jarvis_kurashift_re_inquiry.py --send-deal-id`（311 品質ゲートあり） |
| 6 | 送信キューの予備実行: Vercel `/api/inquiry-send-failover`（GHA ping 15分） | プログラム | queued が5分以上残った時だけ |

- **上限**: 511 側（`enqueue_inquiry_job`）で数え、自動分（A・Tier3）だけ止める。人の Yes は止めない。
  - 全経路の1日上限 `daily_send_cap`（5通）: 当日 JST に積まれた送信ジョブを全経路まとめて数える（人の分も数に入る）。
  - ふるい試しの上限: 自動分（`payload.auto`）だけ数えて **1日3通・直近7日で10通**（`inquiry_sieve.trial.auto_daily_cap`／`auto_weekly_cap`）。
- **source=orca（117 の代行分）**: 114 で必ず B。511 も自動分としては受け付けない（`orca_requires_b`）。Yes 待ちで止まる。
- **同時予約**：第一問合せが同じ案件で予約中・進行中なら、DBの部分一意索引が後着の登録を止める。114・Tier3は既存予約として扱い、追加の予約報告を出さない。
- **全停止（止める1行）**: `config/kurashift_re_inquiry_auto.yaml` の `inquiry_send_stop: true`（または env／リポ変数 `JARVIS_INQUIRY_SEND_STOP=1`）。効く所: 511 キュー積み・Tier3・送信本体（`send_inquiry`）・Mac job worker（問合せジョブを queued のまま残す）・GHA ping（Vercel 予備を呼ばない）。Vercel 本体は env だけ見る。設定が読めない時は止める側に倒す。
  - GHA は main の設定を読む。Mac は `~/git-repos` の checkout を読む（main 追従が遅れると効かないので、急ぎは env／リポ変数）。

## ふるい線（2026-12-05 松野さん決定・大佐経由。2週間の試し）

値は `config/kurashift_re_inquiry_auto.yaml` の `inquiry_sieve` 1か所（【差し替え】＝環境ごとに入れる所）。判定コードは `scripts/jarvis_inquiry_sieve.py`。

| # | 条件（初期値） | 外れの扱い | 不明の時 |
|---|---|---|---|
| 1 | 所在：愛知・岐阜・三重 | 外れ1つ | B（提案） |
| 2 | 表面利回り 13%以上 | 外れ1つ | B（提案） |
| 3 | 戸建 500万円以下（区分・土地は外れ） | 外れ1つ | B（提案） |
| 4 | 市街化調整区域でない（記載の言葉で判定） | 外れ1つ | — |
| 5 | 再建築不可でない（記載の言葉で判定） | 外れ1つ | — |
| 6 | 想定浸水深 3m 未満（帯「A〜Bm」の下限・「Xm以上」で読む。距離・標高は読まない） | 外れ1つ | B（提案） |
| 7 | 土地値率（土地値÷価格）100%以上。出せる時だけ判定 | 外れ1つ | B（提案） |

振分（対象は 聞く／第一問合せ待ち／handoff。Grok の 保留・見送り・investigate_only は従来どおり C）:

1. `source=orca`（117 代行分）→ **B**（従来どおり）
2. ポータル送信済 → **A**（送らない・返信待ち）
3. 1棟もの（アパート・マンション等）→ **B**（毎回提案）
4. 外れ2つ以上 → **C**（報告のみ）
5. 外れ1つ → **B**（`#consult` に「惜しい：○○だけ外れ」で Yes/No）
6. 不明あり → **B**（提案。土地値不明など）
7. 全部に合う → To 未解決なら **B**、試し期間外なら **B**、そうでなければ **A**＝511 の送信キューへ（`#report` に1行。上限で積めない時は印を付けず次回へ）

- **試しの期間**: `inquiry_sieve.trial.start`（空＝無効）〜`end`（空なら start から14日）。期間外・設定が読めない時は自動送信しない（A に合っても B）。511 側でも期間外の自動分は積まない（`trial_inactive`）。
- **文面**: 511 の今の型だけ（新しい文面は作らない）。
- **試しの印**: 自動分の送信ジョブに `payload.trial_id`・`reason_code=sieve_pass`・`auto=true`、物件の `summary_json.property_gate` にも `trial_id`。
- **試しの期間（確定）**: **2026-12-06(土)〜12-19(土)**（`trial.start: "2026-12-06"`、`end` は空＝14日間。12/5 松野さん決定）。12/20 以降は自動送信しない（A に合っても B）。
- **自動送信の起動元と時刻**（どれも 114 の振分→511 キューを通る。送信本体は Mac job worker）:
  - Mac launchd `property-gate-114`: 毎日 **11:15**（`jarvis_property_gate_degraded.py` → `--scan --post`）
  - Mac launchd 昼 Grok 取込 runner: 毎日 **11:00** 開始の末尾で同じ degraded（取込後）／朝バンドル（Grok 取込直後）
  - GHA `kurashift-re-daily-inquiry` Step 4（Tier3 候補だけ）: **7:30・12:30・17:30・20:30** JST
  - 送信: Mac job worker（常駐・積まれたらすぐ）。予備は Vercel（GHA ping 15分ごと・5分以上 queued の時だけ）
  - Mac は `~/git-repos` の checkout を読むので、マージ後に main を pull して初めて開始日が効く（GHA は main をそのまま読む）
- **2週間後の見直し**（こんぶ隊長）:
  - 印を付ける: `scripts/jarvis_property_gate_114.py --trial-regret <deal_id> --reason "<本人の言葉そのまま>" --by "100こんぶ隊長"`（`--dry-run` で書かずに確認、外す時は `--trial-regret-undo <deal_id>`）。試しの自動送信分（`property_gate.trial_id` あり）にだけ付く。`summary_json.property_gate` の `trial_regret`・理由・付けた人・時刻だけ直し、送信の状態には触れない
  - 数える: `scripts/jarvis_property_gate_114.py --trial-summary`（読むだけ）→ 積んだ数（状態別）・送信済みの物件数・返事の数と率・「送らなければよかった」の数と deal_id

## Bカード前の最低限の調べ（2026-12-13 松野さん依頼）

Bカードが「未記載・未調査・材料不足」ばかりで判断できない、という指摘への直し。B になった物を `#consult` に出す直前に、114 の中のプログラムが下の順で調べる。実行時に AI は呼ばない。追加の有料 API なし。対外送信なし（下書きまで）。**ふるい線と振分の決まりは変えない**（カードに載せる材料を足すだけ。調べで取れた値は deals の列やふるいが読む欄には書かず、`summary_json.gate_precheck` にだけ残す）。

コード: `scripts/jarvis_property_gate_precheck.py`／設定: `config/kurashift_re_inquiry_auto.yaml` の `b_precheck`（`enabled: false` で元のカードに戻る）

| # | 種別 | 道具 | 作業 | 取れなかった時 |
|---|---|---|---|---|
| P1 | プログラム | 題名・取込済みの冒頭 | 物件の紹介か見る。自分が送った問合せフォームの受付控え・問合せ依頼の控え・「紹介できる物件はない」返信は物件ではない。件名に「（5件）」のような件数がある新着・値下げの**まとめメール**は1物件として扱わない（12/15） | 物件でない → **B に上げず C**（内訳「物件ではない」）。まとめメール → **C**（内訳「まとめメール」。中の物件に分けることはしない。1件ずつ届く新着メールの方で判定する）。迷う物は物件として進める |
| P2 | プログラム＋外部サービス | Gmail（Mac の接続） | 元メールの全文から、見出し付きの 所在・価格・利回り・構造・築年・面積・間取り・賃料 を読む。HTML のメールは `<br>` などを消して文字にしてから読む（表の形＝見出しの次の行が値、にも対応）。件名が「新着物件：所在／駅／価格 利回り」の型なら件名からも読む（12/15）。**戸数（総戸数・全○室・1LDK×4戸）・延床・入居状況（現況・入居状況）・満室想定と現況の年間賃料**も読む。HTML だけのメールはリンク先（href）も残して掲載URLを探す（12/17） | 全文が読めなければ取込済みの冒頭500字で読み、その旨を載せる |
| P3 | プログラム＋外部サービス | 掲載URL（公開ページを1回） | 元メールのリンクから**物件の掲載ページ**を選び（HTML の宣言・配信停止・会員・トップ等は選ばない。`utm_` は外す）、カードの調べ欄と判断ページの「掲載URL」に載せる。ページから同じ項目を読む。ポータルの「物件情報の見方」（項目の説明）より後ろは読まない（12/17） | ログインが要るページは読まず「ログインが必要」と載せる |
| P4 | プログラム | deals の行 | ホーク（Grok S1）／117 の調査を重ねる | 値が「不明」の項目は値にせず、117 が書いた理由を「試して取れなかった物」に載せる |
| P5 | 外部サービス | 国土地理院の住所検索（無料） | 所在が町名以上の時だけ座標にする | 市区までなら「地点を決められない」と載せる |
| P6 | 外部サービス | 重ねるハザードマップの元データ（無料） | 洪水（想定最大の浸水深の帯）と土砂（土石流・急傾斜地・地すべりの警戒区域）を、地点と周辺で読む | 読めなかった時は「該当なし」と書かず「要確認」。町名の代表点なので番地で要再確認と明記 |
| P7 | プログラム | 元メール・掲載・既存の調査の路線価 × 土地面積（メール・掲載から読む） | 土地値の概算と土地値率 | 路線価が無ければ「どこを見て無かったか」と、**土地値＝価格になる路線価の目安**（価格÷土地面積。1棟ものは150%の目安も）を載せる（路線価図・全国地価マップは地図画像で自動で読めない）（12/17） |
| P8 | プログラム | メール・掲載の利回り、賃料×12÷価格 | 表面利回り。**想定利回り**は 想定家賃（1室）×戸数×12 か レントロールの合計（満室想定の年収）÷価格。戸建は1戸（12/17） | 戸数が分からず合計も無ければ「戸数不明のため出さない」。S3 の調べが別の物件（町名・番地が違う）なら使わず、その旨を載せる |
| P9 | プログラム＋外部サービス | deals・やり取り台帳（comm hub）・Gmail | 同じ相手の過去の物件メール（件数・問合せ済み・見送り）、台帳、Gmail の通数と直近を1〜3行 | 探した場所ごとに「0件」「未確認」を載せる。神大家DBは 114 から引く口が無く未確認 |
| P9b | プログラム | deals・やり取り台帳 | **同じ物件の前の判断**を探す（町名の全体＋番地、または町名の全体＋価格が同じ別の行）。見送り・問合せ済みが見つかれば、題名のすぐ下に「⚠️ 同じ物件は ○/○ に見送り済み（誰の判断）」と、記録にある理由を1行出す。判断ページも見出しのすぐ下に同じ印。本人の No＞問合せ済み＞見送り＞ホークの見送りの順で印に使う。見送り候補・保留は印にしない。照合があいまい（町名の頭・価格だけ、番地が食い違う）なら印は付けず「似た物件（同じ物件か確かめられず）」の行だけ。見送り済みでも C に回さず Bカードのまま出す（12/16 松野さんの決定。`hold_when_insufficient` を入れても B のまま） | 町名まで分からなければ探さない。読めなかった時は「見つからず」と書かず「読めなかった」 |
| P10 | プログラム | — | 最低限（所在の町名・価格・種別/構造・築年・利回りか賃料）が揃うか。ふるい線を当てた時の見え方（目安）と案を書く | 揃わない → カードの見出しを「材料不足：まず紹介元へ聞く案」にし、聞く項目の下書き（未送信）を付ける |

- **同じ値を使う（12/15）**: 調べ欄に出した価格・利回り・所在を、カードの概要・ふるい線の目安・判断ページの表でもそのまま使う（`summary_json.gate_precheck.view`。deals の列は変えない）。
- **成功**: 最低限が揃い、出どころ付きでカードに載る。**部分成功**: 一部だけ。取れなかった物と聞く下書きが載る。**失敗**: 調べが落ちた時は元の形のカードを出す（振分・投稿は止めない）。
- **保存先**: 聞く下書きは Mac の `.jarvis_state/property_gate_ask_drafts/<deal_id>.txt`（非公開）。調べの行は deals の `summary_json.gate_precheck`。**画面反映先**: 判断ページ（表で全部見る）に同じ行。保存できたことと画面に出たことは別に確かめる。
- **判断点（本人）**: 聞く下書きを送るか（送るのは人が決めてから。114 は送らない）。材料不足の物を B に上げないか（`hold_when_insufficient`。今は false＝上げる。**未採用の案**）。
- **戻り**: 紹介元の返事や後からの調査で材料が増えたら、同じ P2〜P10 を通して出し直す（`--deal-id … --post --force`）。自動のくり返しはしない。
- 1件の下見（書かない・出さない）: `scripts/jarvis_property_gate_precheck.py --deal-id UUID --card`

```mermaid
flowchart TD
  classify[A/B/C振分] -->|B| P1{P1 物件の紹介か}
  P1 -->|物件ではない| digest["C（報告のみ）"]
  P1 -->|物件| P2[P2 元メール] --> P3[P3 掲載の公開ページ] --> P4[P4 ホーク／117 の調査]
  P4 --> P5[P5 地点] --> P6[P6 洪水・土砂] --> P7[P7 土地値] --> P8[P8 利回り] --> P9[P9 やり取り] --> P10{P10 最低限が揃うか}
  P10 -->|揃う| consult["#consult Bカード（材料つき）"]
  P10 -->|揃わない| ask["#consult Bカード（材料不足・聞く下書きつき）"]
  ask -.->|返事で材料が増えたら出し直す| P2
```

## きっかけ（確定 2026-10-12）

| 種別 | 正 |
|---|---|
| **本線・イベント** | Grok `[Grok調査]` 取込後（朝バンドル／昼 11:00 noon） |
| **本線・時間** | **毎日 11:15 JST** — launchd（取りこぼし） |
| 副・手動 | `--scan --post` / `--deal-id … --post` / `degraded.py` |
| 使わない | Cursor 会話必須にすること／400室ミックス相乗り |

## ゴール・報告

| 項目 | 正 |
|---|---|
| **B 要判断** | Slack **`#consult`**（deal_id・見てほしい3点・Yes/No URL） |
| **A 自動** | ふるい合格（試し期間中）→ **511 の送信キュー**。積めた時だけ Slack **`#report`** に1行（上限・試し期間・全停止・orca は 511 側でも判定） |
| **C 報告のみ** | Slack **`#report`** 日次ダイジェスト（1日1通） |
| **出さない** | 対外メール送信・Web再調査 |
| **ログ** | 社員フォルダ `logs/` ／ Mac `~/Library/Logs/jarvis_property_gate/` |

## 型（5ステップ）

1. **起動** — 取込後／11:15／手動  
2. **修復** — `kurashift_handoff` 誤ラベル `awaiting_grok` → `awaiting_first_inquiry`（`--heal-handoff`）  
3. **取得** — deals の score・聞く価値・inquiry_action・inquiry_status・To（要約フィールドのみ）  
4. **振分** — ふるい線で **A** 自動／**B** 要人（惜しい・1棟・不明）／**C** 報告のみ（`source=orca` は必ず **B**）  
5. **報告** — B→`#consult`、A/C→`#report`。**送信はしない**（Yes 後は **511**）

```mermaid
flowchart TD
  ingest[Grok取込or11:15] --> heal[heal-handoff]
  tier3["GHA Tier3 候補（1日4回）"] --> classify
  heal --> classify[A/B/C振分 source=orcaは必ずB]
  classify -->|A ふるい合格・試し期間中| agent511
  agent511 -->|積めた時| reportA["#report 1行"]
  classify -->|B 惜しい1つ外れ・1棟・不明| consult
  consult["#consult Yes/Noカード"]
  classify -->|C 2つ以上外れ| digest["#report ダイジェスト"]
  consult --> yesno[松野 Yes/No]
  yesno -->|Yes| agent511["511 送信キュー（上限・全停止）"]
  agent511 --> worker["Mac job worker（予備: Vercel）"]
```

## 最小実装

```bash
cd ~/git-repos && set -a && source .env.jarvis_private && set +a
# 上限時・定常と同じ一発
~/selenium_env/venv/bin/python scripts/jarvis_property_gate_degraded.py
# 部品
~/selenium_env/venv/bin/python scripts/jarvis_property_gate_114.py --heal-handoff
~/selenium_env/venv/bin/python scripts/jarvis_property_gate_114.py --scan --post
```

設置: `~/git-repos/launchd/install_property_gate_114_launchd.sh`  
無効: `JARVIS_PROPERTY_GATE_DISABLE=1`（114／511 の振分ごと止める）  
問合せ送信だけ全部止める: `config/kurashift_re_inquiry_auto.yaml` の `inquiry_send_stop: true`（または `JARVIS_INQUIRY_SEND_STOP=1`）

## 改善ログ（フロー側）

| 日付 | 変更 |
|---|---|
| 2026-10-09 | 型だけ記載 |
| 2026-10-12 | A/B/C・Slack・CLI 具体化 |
| 2026-10-12 | **本線を launchd／朝バンドル／degraded に確定**（Jarvis上限でも可） |
| 2026-10-12 | FlowForge キャンバスを heal→A/B/C→Slack に同期（設計図） |
| 2026-12-05 | 送信経路を 114→511 の1本に。Tier3 定時の直接送信をやめ 114 振分へ。1日上限は 511 側で全経路まとめて数える。source=orca は必ず B。全停止 `inquiry_send_stop` を追加 |
| 2026-12-05 | ふるい線（所在・表面13%以上・戸建500万以下・調整区域/再建築不可/浸水3m以上でない・土地値）で A/B/C。1つ外れ→B、2つ→C、1棟・不明→B。2週間の試し（開始日は空＝無効で出し、マージ後に確認して入れる）。自動分は日3・週10、試しの印 trial_id |
| 2026-12-05 | 試しの開始日を 2026-12-06 に（12/19 まで）。「送らなければよかった」の印を付けるコマンド `--trial-regret` と `--trial-summary` の返事の率・regret 件数 |
| 2026-12-13 | Bカードの前に「最低限の調べ」P1〜P10 を足した（元メール・掲載ページ・既存の調査・洪水/土砂・やり取り・案・聞く下書き）。物件ではないメールは B に上げず C |
| 2026-12-15 | カードの崩れ4つを直した（松野さん了承）: 件名から所在・駅・価格・利回りを読み同じ値を全部の欄で使う／まとめメールは C／同じ物件の前の判断をカードの頭に出す（P9b）／HTML の改行を消してから載せる |
| 2026-12-17 | 足りない材料4つを足した（松野さん「全部」・アイテム481）: 掲載URL（P3）／戸数・間取り・延床・入居状況（P2・P3）／土地面積と路線価×面積、無ければ目安（P7）／想定利回りを戸数×家賃かレントロールの合計で（P8。戸数不明なら出さない・別の物件の S3 は使わない） |
| 2026-12-16 | 見送り済みの同じ物件が業者の返信でまた来た時の印（アイテム481の続き・松野さんの決定）: Bカードのまま出し、題名の下に「⚠️ ○/○ に見送り済み」と理由1行。判断ページにも同じ印。照合があいまいなら印を付けない（P9b） |
