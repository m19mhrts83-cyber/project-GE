# 物件一次判定係

ID: **114**。Grok S1 調査後の **進行ゲート（3レーン振分）**。  
調査本文の再発明はしない。問合せ送信は **511**。

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/114](https://jarvis-dashboard-amber.vercel.app/agent-team/114)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- FlowForge は移行期間の参考・読むだけ: [flow_O1OMOoN2vkVf9SKLD9T_mvBy](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_O1OMOoN2vkVf9SKLD9T_mvBy)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

- **FlowForge（移行期間の参考・読むだけ）**: [flow_O1OMOoN2vkVf9SKLD9T_mvBy](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_O1OMOoN2vkVf9SKLD9T_mvBy)
- **実行本線**: Mac CLI／launchd（Cursor 不要）— [`flow.md`](./flow.md)
- 正本: [`23_物件進行ゲート_Grok調査_20261012.md`](../../23_物件進行ゲート_Grok調査_20261012.md)
- 上限時: [`24_Jarvis上限時_物件進行ゲート_次善策_20261012.md`](../../24_Jarvis上限時_物件進行ゲート_次善策_20261012.md)
- CLI: `scripts/jarvis_property_gate_114.py` · `jarvis_property_gate_degraded.py`

## 1. 役割

- やること:
  - deals／`[Grok調査]` 要約からレーン **A / B / C** を振る
  - B → Slack `#consult` カード（位置づけ明記・要点箇条書き・詳細HTML表・Yes/No URL。コードブロック表は使わない）
  - C → `#ai-hub` の1スレッド（その日の親1通＋返信5行まで、または固定スレッド）。`#report` には出さない（2026-12-11〜 大佐の決定・松野さん了承。設定・戻しは `scripts/jarvis_report_quiet_100.py` の「差し替え」行）
  - A → `#report` 1行。自動送信の条件がそろえば 511 の送信キューへ（GHA Tier3 定時の候補もここを通る）
  - `source=orca`（117 の代行分）は必ず B（511 の送信前で止める）
  - B を出す前に **最低限の調べ**（元メール・掲載の公開ページ・既存の調査・洪水/土砂・同じ相手とのやり取り）をしてカードに載せる。取れなかった物は「何を試して取れなかったか」を書き、材料不足なら紹介元へ聞く下書き（未送信）を付ける。物件ではないメール（自分の問合せの受付控え等）は B に上げず C。表は [`flow.md`](./flow.md) の P1〜P10、コードは `scripts/jarvis_property_gate_precheck.py`（2026-12-13）
  - handoff 誤ラベルを `awaiting_first_inquiry` へ heal
- やらないこと: 対外送信・ログインが要るページの読取り・了承なしの close。物件の本調査（S1）はホーク／117 の仕事で、114 の調べはカードに最低限を載せるための公開情報の読取りだけ
- **ふるい線（2026-12-05 松野さん決定・2週間の試し）**: 全部に合う→A（511 キュー・`#report` 1行）、1つ外れ→B（`#consult`）、2つ以上→C。1棟もの・土地値など不明・試し期間外→B。値は `config/kurashift_re_inquiry_auto.yaml` の `inquiry_sieve` 1か所、表は [`flow.md`](./flow.md)。自動分は日3・週10、印は `trial_id`。1回目の試し（`sieve-trial-1`・2026-12-06〜12-19）は自動送信 0通。**12/21 松野さん決定で2週間延長**（印 `sieve-trial-2`・**2026-12-22〜2027-01-04**。開始日は設定の `trial.start`）。見直しは `--trial-regret <deal_id> --reason …` で印を付け、`--trial-summary`（前の試しは `--trial-summary sieve-trial-1`）で数える
- **ふるいの材料の読み方（2026-12-21）**: 項目（調査の各欄・列）が先。無い時だけ調査の件名・理由1行・本文の冒頭から 表面利回り・価格・種別・浸水深・土地値率（路線価の倍だけ）を拾う。幅は厳しい側。線の値は変えない。114 の調べ（`gate_precheck`）と地価公示の目安は使わない。件数は `--sieve-stats`（読むだけ）。拾い方の表と直す前後の件数は [`flow.md`](./flow.md) の「材料の読み方」
- 送信経路は 114→511 の1本（2026-12-05）。1日上限は 511 側で全経路まとめて数える。全停止は `config/kurashift_re_inquiry_auto.yaml` の `inquiry_send_stop: true`（または `JARVIS_INQUIRY_SEND_STOP=1`）。経路一覧は [`flow.md`](./flow.md)

## 2. 動き出す合図

- [x] 何かが届いたら（Grok 取込後・朝バンドル／昼 noon）
- [x] 時間（毎日 11:15 launchd）
- [x] 人が頼む（`--deal-id` / `--scan` / `degraded.py`）

## 3. 実行権限

| 方法 | 使う？ | 内容 |
|---|---|---|
| CLI | ○ | `gate_114` / `degraded` |
| launchd | ○ | `property-gate-114` 11:15 |
| Slack Webhook | ○ | `#consult` / `#report` |
| ブラウザ | × | |
| Cursor 会話 | △ | あってもよいが必須ではない |

## 4. 報告先

| 種別 | 行き先 |
|---|---|
| B 要判断 | Slack `#consult` |
| A/C | Slack `#report` |

### Slack 書き出し（FRIDAY／Jarvis 共通）

| ch | いつ |
|---|---|
| `#report` | 完了・定型・生存確認 |
| `#consult` | 要判断。末尾「次の担当」3行必須 |
| `#ops` | 障害・失敗・枠切れ |

`#consult` 末尾: `次: Grokで続行 | Jarvisに依頼 | 人判断のみ` ＋ `担当メモ` ＋ `橋渡し`  
正本: [`38_Slack書き出し_FRIDAY_Jarvis_20261018.md`](../../38_Slack書き出し_FRIDAY_Jarvis_20261018.md) · [`36_`](../../36_Slack_consult手渡し_次の担当_20261018.md)

## 5–6. 成果物・手順

- 依頼・完了条件: [`TASK.md`](./TASK.md)
- 検証: [`tests/checklist.md`](./tests/checklist.md)
- 規格: [`30_共通Agentフォルダ規格_BCP`](../../30_共通Agentフォルダ規格_BCP_20261017.md)

```bash
cd ~/git-repos && set -a && source .env.jarvis_private && set +a
~/selenium_env/venv/bin/python scripts/jarvis_property_gate_degraded.py
~/selenium_env/venv/bin/python scripts/jarvis_property_gate_114.py --scan --post
~/selenium_env/venv/bin/python scripts/jarvis_property_gate_114.py --deal-id UUID --post
```

ログ: このフォルダ `logs/` · Mac `~/Library/Logs/jarvis_property_gate/`

## 7. 改善ログ

| 日付 | 変更 |
|---|---|
| 2026-10-09 | 候補フォルダ作成 |
| 2026-10-12 | 進行ゲート具体化（3レーン・Slack）。状態＝運用確認中 |
| 2026-10-12 | **作業フロー更新**: launchd／degraded 本線・上限時手順を `flow.md` に反映 |
| 2026-10-21 | Slack件名: `AIチーム` を外し、`114・物件一次判定`＋A/B/Cレーンの意味（自動進行／要人判断／報告のみ）を明記 |
| 2026-10-13 | Slack Bカード: コードブロック表廃止→箇条書き＋詳細HTML。カード先頭に位置づけ（Grok S1／114／511）を明記。表示名「114 物件一次判定」 |
| 2026-10-13 | Bカードに **土地値の評価**／**利回りの評価** を独立節として詳述（基準・クリア/惜しい/未達）。先頭に判断軸1行。詳細HTMLも同軸カード |
| 2026-10-17 | 共通フォルダ規格パイロット: TASK.md / config / input / output / tests / scripts |
| 2026-10-30 | Slackの物件判断からTodoist判断チケットが抜ける穴を確認。`slack-fb-daily` が当日 `#consult` の要ボス／Jarvis依頼を重複確認し、判断用Todoistへ落とす取りこぼし保険を追加 |
| 2026-12-05 | 送信経路を 114→511 の1本に（Tier3 定時の直接送信を廃止・114 振分へ）。上限は 511 側で集計。source=orca は必ず B。全停止 `inquiry_send_stop` 追加 |
| 2026-12-05 | 送信経路を 114→511 の1本に（#835）。ふるい線と2週間の試し（自動分 日3・週10・trial_id）を追加 |
| 2026-12-08 | 夜の点検に追加（松野さん決定）: Orca「111 夜のまとめ」21:10 の precheck が 114 も見る（`scripts/jarvis_night_precheck_114_116.py`）。異常＝今日の 11:15 ログが無い／0バイト／`KURASHIFT_RESULT` が ok でない・無い／Traceback／最後の「次善策」まで出ていない、launchd の last exit code≠0、GHA `kurashift-re-daily-inquiry` の今日の失敗・直近30時間に成功0回（schedule は1日4回の予定だが遅延・欠落が多いので回数は数えない）。正常の晩は AI を起こさない |
| 2026-12-13 | Bカード前の「最低限の調べ」を追加（松野さん依頼）。原因は、カードがホークの調査欄しか読まず元メールの中身を見ていなかったこと・117 の「全部不明」の結果もそのまま B に出ていたこと・自分の問合せの受付控えが物件として流れてきたこと。設定は `b_precheck`。材料不足を B に上げない案（`hold_when_insufficient`）は未採用 |
| 2026-12-15 | Bカードの崩れ4つを直した（松野さん了承・12/15 の定時の5件で見つかった物）。件名（新着物件の型）から読む・数字だけの利回りも同じ値で全欄に出す／複数物件のまとめメールは B に出さず C の内訳「まとめメール」（分けない）／同じ物件の前の判断（見送り・問合せ済み）を題名の下で目立たせる（振分は変えない）／HTML のメールは文字にしてから読む。表は `flow.md` |
| 2026-12-16 | 見送り済みの同じ物件が業者の返信でまた来た時（12/15 の定時で見つかった物・アイテム481の続き）は、C に回さず Bカードのまま出し、題名の下に「⚠️ 同じ物件は ○/○ に見送り済み（誰の判断）」と記録にある理由を1行出す（松野さんの決定）。判断ページも見出しの下に同じ印。照合があいまいなら印を付けない。表は `flow.md` の P9b |
| 2026-12-17 | Bカードと判断ページに足りない材料4つを足した（松野さん 12/17「全部」・アイテム481）。①掲載ページの URL を元メールから選んで載せる（前は HTML の宣言の URL を拾って掲載ページを読めていなかった）②戸数・間取り・延床・入居状況（現況・現況賃料÷満室想定）③土地面積を読み、路線価×面積。路線価が無ければ試した所と「土地値＝価格になる路線価の目安」④想定利回りは 想定家賃×戸数 かレントロールの合計で出す。戸数不明なら「戸数不明のため出さない」。S3 の調べが別の物件の物なら使わない。表は `flow.md` の P2・P3・P7・P8 |
| 2026-12-18 | 路線価を住所から引く調べを足した（松野さん 12/18「作る」・アイテム481）。コードは `scripts/jarvis_property_gate_land_price.py`、設定は `config/kurashift_re_inquiry_auto.yaml` の `b_precheck.land_price`（見る県・年・距離・掛け目。【差し替え】の印あり）。**前面道路の路線価そのものは自動で取れない**ので、①国税庁の町名の索引で 路線価地域／倍率地域 を判定し図・倍率表の場所を載せる ②最寄りの地価公示・地価調査 ×0.8 を「路線価の目安」として出す。目安は本物の路線価として扱わない（土地値の欄・判定・ふるい線に入れない）。使わない物：全国地価マップの自動操作・鍵の要る API・有料データ。毎年の手入れは不要（国税庁は最新の年分を自動で選び、地価公示は今年の版が無ければ前年の版）。表は `flow.md` の P7b |
| 2026-12-18 | 路線価図・評価倍率表の画像読み取りと、倍率地域の評価額の問い合わせを足した（松野さん 12/18 の続き・アイテム481）。コードは `scripts/jarvis_property_gate_land_price_image.py` と `scripts/jarvis_pdf_ocr.swift`（Mac に入っている文字読み取り。AI・有料 API なし。Mac だけで動き、初回に1度組み立てる。置き場は `land_price.cache_dir`）。設定は `b_precheck.land_price.image`。①倍率地域：倍率表から宅地の倍率を読み（2回読んで同じ値だけ）、「土地値＝固定資産税評価額×◯倍。評価額は紹介元へ確認」と出す。紹介元へ聞く項目に固定資産税評価額を足し、材料が揃っていても下書きを付ける。**送らない**（送るのは松野さんの了承後・1通ごと）②路線価地域：図の道路の数字を読む。物件の地番の文字が同じ町の所にあれば近い道路を候補に、無ければ町の近くの道路の幅を出す。**前面道路まで当たる物は少ない**（図に緯度経度が無く、地番の文字はまばら。隣の町の同じ地番に当てない確かめあり）。読んだ値は「画像から読み取り・要確認」で、土地値の欄・判定・ふるい線に入れない。表は `flow.md` の P7c |
| 2026-12-21 | 試しの延長と材料直し（松野さん決定）。1回目の試しは自動送信 0通。本番の候補を読むだけで数えると、ふるい線まで届いた物の半分強が新しい書式の調査で、利回り・浸水・土地値が項目に入っておらず不明だった。ふるいが調査の件名・理由1行・本文の冒頭から拾うように直した（`scripts/jarvis_inquiry_sieve.py`。線の値は変えない）。直しても自動で送る物は 0 のまま（ほとんどが「戸建 500万円以下」に外れ）。印を `sieve-trial-2` に、期間は 2026-12-22〜2027-01-04。`--sieve-stats`・`--trial-summary <印>` を追加 |
| 2026-12-24 | Bカードと判断ページに「取引態様」の欄を足した（松野さん 12/24「元付は足せるといいですね。元付との調整のほうが確度高い」・アイテム481）。元メール・掲載ページの「取引態様」の欄から 売主／専任媒介／専属専任媒介／一般媒介／仲介（区分不明）／未記載 を読み、専任・専属専任・売主は「元付（確度高）」、一般・仲介は「元付を探す」。未記載は何を見て取れなかったかを書く。カードは判断軸・ハザードの下に1行（振分・ふるい線は変えない）。表は `flow.md` の P3b |
| 2026-12-27 | 自分の問合せの受付控え（自動返信）を問合せ候補にしない（アイテム630の続き）。原因は「お問い合わせをいただき誠に〜」の言い回しを見落とし、117 代行分は必ず B の決まりで #consult に出たこと。Web フォームの問合せは Gmail の送信に残らないので、受付控え＝問合せ済みの証拠として扱う。①メール自体が受付控え ②同じ会社・同じ物件（掲載URL、または町名＋番地か価格）の受付控えが やり取り台帳か取込済みメールにある → C「受付控えあり・再問合せしない」。保留リマインドからも外し、511 は積まず、催促もしない。会社だけ同じ時は外さない。戻し方: 全体は `JARVIS_RECEIPT_GUARD_DISABLE=1`、1件は `summary_json.owner_requeue`。ダッシュボードの Yes ボタン（出し終わったカード）は止めない |

## 人に渡す時に変える所（物件問合せのふるい）

書き方の手本: [`docs/人に渡せる作り_書き方の手本_20261212.md`](../../../人に渡せる作り_書き方の手本_20261212.md)。値はここに書かない（本物は `.env.jarvis_private`。変数の名前は [`config/personal.example.env`](../../../../config/personal.example.env)）。

- 設定ファイル `config/kurashift_re_inquiry_auto.yaml` … 「ふるい線」の数値・開始日（`【差し替え】` と書いた所）を相手の基準に直す。判定だけで書き込みはしない
- 変数 `INQUIRY_GROK_HANDOFF_TO`（無ければ `PERSONAL_EMAIL`）… 調査を渡す先のアドレス
- 変数 `JARVIS_INQUIRY_SEND_STOP` … `1` で自動送信を止める
- 入力の物件カード … 相手の物件紹介メール（KURASHIFT 形式の取込）に合わせる。形が違えば取込側の読み取りを直す
- 未確認: KURASHIFT 以外の紹介元での動作

## 入れる物の一覧

- Python 3.11 と `pyyaml`
- 物件紹介メールの取込（Gmail の OAuth。入れ方は 111・116 の同じ節）
- Grok Bot（調査の受け渡し先）・Muse（判断ページ）
- 動作確認: `python3 scripts/jarvis_inquiry_sieve.py --help`
