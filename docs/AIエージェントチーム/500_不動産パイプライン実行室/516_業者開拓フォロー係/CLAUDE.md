# 業者開拓フォロー係

ID: **516**。部門: 不動産パイプライン実行室（500）。  
Grok S系（**S2 / S4 / S9**）の **見守り係**（枯渇検知・Drive補給・sync_meta・Slack）。  
**開拓の実行（検索・文案・送信）は Grok／番頭さん。516 は二重実行しない。**  
**S2 の送り手は番頭さん（VM）だけ（2026-12-13 松野さん #ops・000 大佐指示）**: ホーク（Grok）は S2 を送らない（二重送信防止）。S2 のバッチ・送信再開が届いたらホークは触らず番頭さんへ渡す。**S9（管理会社）の送り手も番頭さんだけ（2026-12-18 松野さん決定・大佐経由）**: ホークは S9 を送らない。`s9_precheck`・S9 送信再開もホークは触らず番頭さんへ。S4（修繕）の担当は変えない（ホーク）。Slack で S2・S9 を頼む時は番頭さん `<@U0CM0MLFBGT>` をメンションする。  
**送信の線引き（2026-10-15）**: 承認済み**定型**テンプレは都度許可不要。**非定型**は松野が一度必ず見る。
**S2 の対象地域（2026-11-15 ボス回答）**: 愛知・岐阜・三重が優先。滋賀も対象に入れてよい（W46-r6 滋賀21社は 11/16 から日3社で再開）。バッチ補給は愛知・岐阜・三重を先に置く。出典: Slack #consult スレ（11/15・317 FB対応 20261116）。

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/516](https://jarvis-dashboard-amber.vercel.app/agent-team/516)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- FlowForge は移行期間の参考・読むだけ: [flow_dCheumorewDolXnfpksSuWKu](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_dCheumorewDolXnfpksSuWKu)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

- **FlowForge（移行期間の参考・読むだけ）**: [flow_dCheumorewDolXnfpksSuWKu](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_dCheumorewDolXnfpksSuWKu)
- 一覧・進捗: [`15_FlowForge全体系_進捗_20261010.md`](../../15_FlowForge全体系_進捗_20261010.md)
- 設計の流れ図: [`flow.md`](./flow.md)
- **本線コマンド**: `scripts/jarvis_vendor_outreach_stall_runner.py`（FlowForge はこれを呼ぶ。UI手作業の二重化をしない）

## 1. 役割

- やること:
  - **S2/S4/S9** キュー枯渇・`--next` 未着の検知と **自律 refill**（outbox `s2_batch` / `s4_queue` / `s9_precheck`）
  - inbox の「週次キュー再生成」等依頼の消化（archive）
  - 部長日報 `--mark` 反映後の **各 vendor_sync**／`sync_meta` 更新確認
  - **週次** Slack `#report`（healthy 時のみ・Grokサポート見守りタイトル・レーン擬似表）
  - 連携障害・枯渇は **即時** Slack `#ops`（日次見回りは毎日継続）
  - 要ボス（返信方針）だけ `#consult`／Todoist（業者専用レーンは作らない）
  - **定期情報確認（nurture）**: 初回コンタクト済み社の **約60日** due。Phase2 は定型送信（`template.approved` 後・1日最大3社）
  - **業者返信 Slack**: `#consult` の草案カード件数を見守り（送信判断は松野）。正本 `docs/KURASHIFT_業者返信_Slack操作_20261019.md`
- やらないこと: 対外送信の無断実行／Grok調査の丸写し再実装／秘密の再掲／探索の再スクレイプ／nurture の非定型・`approved: false` での送信／業者返信草案の無断改変／**一般メール要対応（MA・116）**

## 2. 動き出す合図

- [x] 人が頼む — 「業者開拓フォローして」→ `…stall_runner.py --apply --lane all --force-refill`（必要なら `--daily-report`）
- [x] 時間 — **GHA 毎日16:00**（S2 は土日も送るので土日も見る・2026-12-29〜。`kurashift-vendor-outreach-stall.yml`・見守り／`--skip-refill`）／Mac **朝** soft-fail・**夕方** `--evening`（補給保険）
- [x] 何かが届いたら — `jarvis_bucho_inbox_poll` 成功後フック（再生成依頼・`--next` 依頼 MD）
- [x] 印が記録されたら — Supabase `kurashift_vendor_marks` の未反映行を Mac の 15 分ポーリング（`launchd/bucho_inbox_poll_runner.sh`）で `scripts/jarvis_kurashift_vendor_marks_apply.py --apply` が業者表へ反映（AI なし）。書き方: [`印の記録_書き方_Supabase_20261202.md`](./印の記録_書き方_Supabase_20261202.md)
- [x] S9 を送る前に担当を取る（2026-12-07〜・アイテム328）— 送り手（2026-12-18〜 番頭さんだけ）は `vendor_send_inventory` → `vendor_claim_take` → 送る → `vendor_mark_add`（Supabase RPC・各自の `x-claim-token`）。同じ会社の有効な担当は1つだけ、期限切れ・結果不明は在庫に戻らない（人が `vendor_claim_resolve`）。手順: [`S9_担当確保と印の追加_手順_20261207.md`](./S9_担当確保と印の追加_手順_20261207.md)
- [x] 変化・失敗を見回ったら:
  - `needs_refill`（送信可能件数が日次枠未満）
  - `no_marks` / stale（最終 contacted から2日以上・本日 mark なし。S2 は土日・休日も数える暦日、S9 は平日。2026-12-29〜）
  - Mac／Drive ブリッジ未接続（outbox 不可）

- 同じ社の再依頼ループ止め（2026-11-06・11-30・12-13 改定）: 同じ社を **2日** 渡し、**最後に渡してから24時間**たっても mark が無ければ保留 → `#consult` に1回、次の社へ。S2 は停滞時に週途中の追加バッチ（`2026-Wxx-r2`）
  - 保留の判定はバッチ／送信再開を書く**前**。2回渡した社は猶予中も保留中も再投入しない（最終から14日）。渡したのと同じ実行では保留にしない
  - **出し直しで候補を減らさない（2026-12-13）**: S2 のバッチ（翌週分・追加バッチ `-r2`）から外すのは、送った社（`--mark` あり＝台帳の status が変わる）と保留中の社だけ。渡したが送られなかった社（mark なし）は候補に戻し、先頭に置く。以前の「過去28日に渡した社は一律に除外」はやめた
  - **束に補欠（2026-12-18 4者協議の決まり1）**: 1日の上限は「送れた数」（skip・失敗は数えない）で、束ごとでなく日ごとに全部の束を合わせて数える。候補は上限の2倍（上限6なら12社）を渡し、送れた数が上限に届いたら止める。S2 の週次バッチは1日分12社×7日分を積む。送信再開（S4・S9）も上限の2倍
  - **保留の出口（決まり2）**: 送り手か松野さんが #consult で「送って」と答えた社は、Mac で `jarvis_vendor_outreach_stall_runner.py --apply --release-hold <id,id> --release-by 番頭さん`（または 松野さん）。渡した回数と相談済みの記録を消し、次の実行で**先頭**に入れる（14日待ちに頼らない）。ほかの理由で束を出す時はその先頭に乗せる。印だけで束を出すのは**1日1回・今日まだ束を渡していない日だけ**（印の取り込みは翌朝なので、当日2本目は上限超え・二重送信になる）。S2 は今のバッチを置き換えない「保留の出口・追加分」（答えた社だけ）、S4・S9 は送信再開で、今日送った数を上限から引く。追加分を渡した日は S2 の追加バッチ（-r）を翌日に回し、週替わりのバッチでもその日の追加分の社は外す（--mark 前の二重送信を防ぐ）。受け付けるのは保留中か #consult に出した社だけ・レーン違いはエラー（何も戻さない）。束に入れられない社（送った・外した／重複の疑い／S9 で電話だけ／電話だけ（全レーン・12/23〜）／14日たっても入らない）の印は消して `release_dropped` に理由を残す。台帳を読めない時は消さない
  - **保留の宛先（決まり3）**: 理由を書く人は台帳の「最後に送った人」。最後に送った日の社の印の note から読む（「Banto代行」「番頭」→番頭さん、「hawk」「ホーク」「Grok」→ホーク）。名が無ければレーンの既定。`#consult` の「Grokは」の決め打ちはやめた。**送り手が決まっているレーン（S2・S9＝番頭さん・12/18〜）は台帳によらず番頭さん**、台帳から読むのは S4（既定ホーク）
  - **フォームの止まり（決まり5）**: `--mark` の note で判定（contacted/replied 以外）。「営業お断り」等 → skip。「ロボット確認」「reCAPTCHA」「Googleサインイン」等 → **メールの宛先がある社だけ** skip にせず候補に残し、台帳の channel を email に変えて note に「経路:メールへ（フォーム止まり: …）」。宛先が無い社は skip のまま（**電話の道はやめた**・2026-12-23 松野さん決定）。どちらもその社は送れた数に数えず、束の次の社（補欠）で埋めて上限まで進める。**channel=phone の社（12/23 より前の印・台帳の電話だけの社）は読み側で skip 扱い**（`effective_channel`／`is_phone_only`・台帳は書き換えない）: メールの宛先があれば email で渡し、無ければ S2 の候補（`next_pending`）・S9 の送れる相手・保留の出口から外す。旧タグ「経路:メール・電話へ」も `route_note` として渡す。channel は印の反映（`MARK_COLUMNS`）で Supabase に保存し、束では `route_note` として送り手に渡す。「営業お断りの記載なし」のような打ち消しは営業お断りに数えない。迂回はしない
  - **未実行（2026-12-25）**: 確認ダイアログが通らない・完了画面が出ない社は `--status pending --note "未実行 YYYY-MM-DD 確認ダイアログ"`（日付は試した日）。1日目は候補のまま、別の日にもう一度未実行なら台帳が自動で skip にし、次の社で埋める。メール・電話には回さない。送り済み・見送り済みの社は候補に戻さない。S9 で担当を取っていた時は先に `vendor_claim_release`、送れたか分からない時は従来どおり `result_unknown`
  - **同じ束を重ねない（2026-12-25）**: `re/` に残る同じ種類の最新の版と中身（社の並び・経路・今日の上限・S2 は週）が同じなら、新しい MD を足さない。前の版は動かさない（処理後に `90_archive` へ移すのは受け手）。渡した回数とクールダウンは従来どおり数えるので、2日で保留→次の社へ進む
  - **保留は人の判断待ちにしない（2026-11-18 方針・12-13 文面を揃えた）**: `#consult`・`#ops` に「判断待ち」「次: 人判断のみ」と出さない。送り手（S2 は番頭さん）が社ごとに「社名・何が気になるか・どうすれば送れるか」を1行書き、理由が無ければ次の再依頼で送る。「安全確認を通らなかった」だけは不可
  - 台帳の `google.com/url?q=` 包みは出力時に外す（台帳は書き換えない・`scripts/jarvis_vendor_url_lib.py`）
  - 接触済みの社と同じドメインの `discovered` 社は「重複の疑い」としてバッチ／送信再開に入れない（実行ログに id、`sync_meta` に件数。フォーム作成サービス・SNS・ポータルの共用ホストは対象外）
- 停滞の色（2026-11-09）: 🟢回っている／🟡遅れ気味（週次まとめのみ）／🔴松野さんの判断・対応が要る（#ops に通知）。基準は `HEALTH_RULES`（runner）。立ち上げ後の最初の7日間（state `green_signal_until`）だけ、🟢でも毎日 #report に状態を出す。期間後は🔴のときだけ #ops、週次まとめも🟡🔴があるときだけ（「便りがないのが良い便り」）。S2 は週1〜2回のまとめ送信が普通なので「毎日」では見ない。

無効化: `.jarvis_state/vendor_outreach_stall.json` の `"disabled": true` または `JARVIS_VENDOR_OUTREACH_STALL_DISABLE=1`

## 3. 実行権限

| 方法 | 使う？ | 内容 |
|---|---|---|
| チャット・検索 | ○ | 状況説明・要フォロー要約 |
| CLI | ○ | stall runner／各 vendor_list／vendor_sync／bucho_mail_apply（ゲート遵守） |
| ブラウザ | △ | KURASHIFT vendors / repair-vendors / mgmt-vendors |
| 画面操作 | × | 送信は人／ホーク（S4）／番頭さん（S2・S9） |

**人が確かめる**: 対外送信・金・削除。

## 4. 報告先

| 種別 | 行き先 |
|---|---|
| 完了報告（週次・healthy） | Slack `#report`（`--evening` 枠内の週次ゲート） |
| 連携障害・枯渇 | Slack `#ops`（即時） |
| 要判断（返信方針） | Slack `#consult` ＋ Todoist（要ボスのみ） |

| レーン | 担当（Slackに必ず書く） | UI |
|---|---|---|
| S2 | 地場の管理会社・仲介への紹介依頼 | https://jarvis-trade-desk.vercel.app/realestate/vendors |
| S4 | 修繕業者の開拓・見積依頼 | https://jarvis-trade-desk.vercel.app/realestate/repair-vendors |
| S9 | 管理会社の事前確認・開拓 | https://jarvis-trade-desk.vercel.app/realestate/mgmt-vendors |

**Slack UI（必須 · 2026-10-22）**: `#ops` / `#report` で S2・S4・S9 の現状を書くとき、状態だけでなく **上記の担当**を添える。  
例: `・S2地場紹介／地場の管理会社・仲介への紹介依頼: 正常`  
ヘルパー: `build_ops_status_block` / `format_lane_heading`（`jarvis_vendor_outreach_stall_runner.py`）

### Slack 書き出し（FRIDAY／Jarvis 共通）

| ch | いつ |
|---|---|
| `#report` | 完了・定型・生存確認 |
| `#consult` | 要判断。末尾「次の担当」3行必須 |
| `#ops` | 障害・失敗・枠切れ |

`#consult` 末尾: `次: Grokで続行 | 大佐に依頼 | 人判断のみ` ＋ `担当メモ` ＋ `橋渡し`  
（516 の保留の相談は例外: `次: <送り手>が理由を書く／無ければ送信`。S2 の送り手は番頭さん）  
正本: [`38_Slack書き出し_FRIDAY_Jarvis_20261018.md`](../../38_Slack書き出し_FRIDAY_Jarvis_20261018.md) · [`36_`](../../36_Slack_consult手渡し_次の担当_20261018.md)

## 4b. 購入の返信は #物件購入 のスレッドで（2026-12-29・アイテム740。まだ動かしていない）

物件の買い進めの返信（516 の業者返信・511 の催促・案件のメールのスレッドに入った 116 のメール）は、#consult ではなく #物件購入 に、1物件＝1スレッドで出す（松野さん 12/29）。

- **動く条件**: 環境変数 `SLACK_CHANNEL_PURCHASE` がある時だけ。**空なら今までどおり全部 #consult**（止める手段）。Mac の `.env.jarvis_private` と GHA Secret の両方に、同じ日に入れる
- **入れる前にそろえる物**: ①アプリ Jarvis AI Team を #物件購入 に招待（松野さん）②鍵の番号の扱いの判断（松野さん）③#物件購入 に手で立てた親の登録（113 の `--relink`・PR4）。③の前に入れると、同じ物件の親がもう1本立つ
- **出す係**: Mac の係だけ（`jarvis_mail_action_dio.py worker`・5分ごと・8〜21時）。中身は `scripts/jarvis_purchase_route.py`。#consult へ出す側は同じ関数を見て、係が持つ物を出さない。係が12時間動いていなければ #consult に戻る
- **行き先**: 物件が1つに決まる → 物件のスレッド。決まらない → 「業者：○○」のスレッド（候補があれば［この物件］［どれでもない］）。1通に2物件以上 → 原文は業者のスレッドに1回、各物件に抜き書きとリンク。見分けの決まりは `scripts/jarvis_purchase_thread.py`
- **出せない時**: 途中で止まった・Slack が断った・席が3回空かない → #consult へ1回。そのあと新チャンネルには出さない
- **ボタン**: ［#consult へ戻す］［#物件購入 へ移す］。［この物件］で選ぶと、同じメールの続きは次からもその物件に出る
- **伏せる物**: HTML は文字だけにし、引用と署名を外してから、鍵の番号・パスワード・口座・カード番号を伏せる。返信案も同じ。案を伏せた時は［この草案で送信］を出さない。添付は載せない
- **突き合わせ**: 毎朝 `jarvis_purchase_route.py reconcile --notify`。受信＝物件購入＋管理会社＋consult＋対象外 にならない時・2か所に出た時だけ #ops
- **変えない物**: 開拓の保留（送る前の判断）・114 の候補 Yes/No・後回しの再掲は #consult のまま

## 5. 成果物

| 成果物 | 置き場 |
|---|---|
| 週次バッチ／キュー kickoff | `【with Grok bot】/outbox_to_teams/re/`（`s2_batch` / `s4_queue` / `s9_precheck`）。**S2 は番頭さんが送るが、置き場は Grok 用 Drive 箱のまま（2026-12-13 時点）**。番頭さん（VM）がこの箱を読めるかは未確認（57_ では「ホーク専用」）。読めない間はホークが中を見ずに番頭さんへ渡す。置き場の変更は大佐・松野さんの判断待ち |
| stall state | `.jarvis_state/vendor_outreach_stall.json`（`lanes.s2|s4|s9`） |
| UI サマリ | `sync_meta`: `vendor_outreach_stall` / `_s4` / `_s9` |
| 台帳の正本 | S2/S9: Supabase `kurashift_re_vendors` · `kurashift_re_mgmt_vendors`（`JARVIS_VENDOR_LEDGER_BACKEND=supabase` 必須）。S2/S9 の YAML 台帳は廃止（2026-12-09）。S4: `kurashift_repair_vendor_list.yaml`（gitignore）。手順: [`台帳Supabase正本_段階2_切替とYAML廃止手順_20261203.md`](./台帳Supabase正本_段階2_切替とYAML廃止手順_20261203.md) |
| 定期情報（nurture） | 設計 `docs/KURASHIFT_業者開拓_定期情報確認_20261019.md` · 設定 `config/kurashift_vendor_nurture.yaml` · due `scripts/jarvis_vendor_nurture_due.py` · state `.jarvis_state/vendor_nurture_due.json` |

### 定期情報確認（nurture · Phase2）

| 項目 | 正 |
|---|---|
| 対象 | 初回 `contacted_at` あり（S2 地場） |
| due | `max(contacted_at, nurture_last_sent_at)` から **60日以上** |
| 定型 | `config/kurashift_vendor_nurture.yaml`（`approved: true` 後のみ送信） |
| 反響 | `nurture_last_reply_*` **最新のみ**（Phase3 triage） |
| 516 の今 | due／soon 把握・週次 `#report`。送信は Grok（approved 後） |
| Grok S2 | outbox キュー → 定型送信 → `--mark`。非定型は松野確認 |
| 停止 | `disabled` / `JARVIS_VENDOR_NURTURE_DISABLE=1` / `approved: false` |

## 6. 手順（正）

```bash
cd ~/git-repos && set -a && source .env.jarvis_private && set +a

# 朝・inbox 相乗り相当（補給＋sync_meta＋必要時 #ops）
~/selenium_env/venv/bin/python scripts/jarvis_vendor_outreach_stall_runner.py --apply --lane all

# 夕方見回り（#report は週次ゲート・healthy 時のみ）
~/selenium_env/venv/bin/python scripts/jarvis_vendor_outreach_stall_runner.py --apply --evening --lane all

# 強制 refill（レーン指定）
~/selenium_env/venv/bin/python scripts/jarvis_vendor_outreach_stall_runner.py --apply --lane s4 --force-refill

# 定期情報 due / preview / next / mark / queue
~/selenium_env/venv/bin/python scripts/jarvis_vendor_nurture_due.py --dry-run
~/selenium_env/venv/bin/python scripts/jarvis_vendor_nurture_due.py --preview --vendor-name '〇〇' --list-region chubu
~/selenium_env/venv/bin/python scripts/jarvis_vendor_nurture_due.py --next 3
# ~/selenium_env/venv/bin/python scripts/jarvis_vendor_nurture_due.py --mark chubu-001
# ~/selenium_env/venv/bin/python scripts/jarvis_vendor_nurture_due.py --queue-outbox

# KURASHIFT ジョブ（任意）
# job_type=re_vendor_stall_check  payload: { "lane": "all", "daily_report": true }
```

詳細: `docs/運用コマンド一覧.md`「業者開拓閉ループ」節／「定期情報確認」。

## 7. 改善ログ

| 日付 | 内容 |
|---|---|
| 2026-10-09 | Phase C スタブ作成（ID 516） |
| 2026-10-15 | 閉ループ設計実装。stall runner・合図・日次 Slack・設計中へ |
| 2026-10-15 | S4/S9 を同型追加（`--lane` · sync_meta 分割 · UI stall 行） |
| 2026-10-15 | Phase D: `--apply --lane all --evening`・sync_meta・#report/#ops。B1 手渡しフォルダ |
| 2026-10-15 | Phase1〜3 伴走確認。一度運用へ上げたが、格上げ条件確定で **運用確認** に戻す（週1健全×2週） |
| 2026-10-15 | Slack本文先頭 `[516]`。格上げ正本: `docs/promote-to-ops.md` |
| 2026-10-15 | Slack: Grokサポート見守りタイトル・週次 #report／即時 #ops。KURASHIFT kicker 揃え |
| 2026-10-19 | 定期情報確認（nurture）Phase1: due 抽出・設定・設計正本 |
| 2026-10-19 | nurture Phase2: 定型全文・preview／next／mark／queue-outbox（approved 後に送信） |
| 2026-10-19 | 業者返信 Slack 操作（#consult 草案＋送信／編集／返信なし）。見守りのみ |
| 2026-10-19 | 一般メール要対応（MA）は **116** と明記（VR と分離） |
| 2026-10-22 | 送信停滞再発: PR #101（send_resume）が main 未マージだったため再適用。`stale_marks` を ops クールダウンから分離＋本日分 kick 自動投入 |
| 2026-10-22 | S2: 日報で送信済みなのに mark 欠落 → Jarvis が `--mark` 後追いで stall=ok。S9 は本日送信待ち。`--mark` の日付は **JST**（UTC 前日ずれ防止） |
| 2026-10-22 | **禁止**: Grok が対外メール送信中に Jarvis CDP でコンポーザ／クリップボードを触る（ナカジツ誤送）。kick は outbox＋Slack のみ |
| 2026-10-22 | Slack UI: S2/S4/S9 現状行に **担当役割**を必ず添える（#ops FB） |
| 2026-11-06 | **S2・S9 停滞の再発防止**。原因: ①S9 福島土地（新テンプレ初回でボス了承待ち）を6時間ごとに通算47回再依頼し、他の社に進めなかった ②S2 は Grok がバッチの箱からしか送らないのに、箱が空（W45 day3〜）でも「送信再開」を出し続け、しかも W40 で処理済みの chubu-083〜085 を毎回先頭で渡していた（skip は --mark されないので台帳は pending のまま）。対策: 渡した社を `lanes.*.offers` に記録し、**2日渡して mark なし→保留**（#consult に1回だけ・14日後に1回再挑戦）して次の社へ／S2 は停滞時に **追加バッチ（`-r2`）**、過去28日に渡した社は除外・フォーム先頭／S9 候補で電話のみの台帳行にメールが見つかれば経路を更新 |
| 2026-11-09 | **停滞判定を緑・黄・赤に変更**。実績（S2 は週1〜2回のまとめ送信で週9件ほど、S9 は約2週に1回、S4 は送信なし）に対し「最終 contacted から平日2日で停滞」が厳しすぎ、毎回「止まっている」通知になっていた。レーン別の目安: S2＝直近7日5件以上かつ最終から平日5日以内が🟢、超えると🟡、平日8日以上か候補不足で🔴／S9＝平日10日以内🟢、15日以上🔴／S4＝送信では見ない。#ops に出すのは🔴だけ（同じ状態は72時間に1回）。🟡は週次まとめ。週次 #report は色に関わらず出す。色の書き方は scripts/jarvis_slack_signal.py（先頭行「判定: 🟢 …」） | Claude |
| 2026-11-18 | **定型は了承なしで送る（松野さん判断 2026-11-17 #consult 516スレ・次回基準）**。本人の言葉:「業者開拓は定型フォームなので了承なしで送ってください。何回も送るとか誤字脱字等、懸念事項があれば止めて具体的に私に聞いてください」「『止まってます』以上の内容がつながってやりとりできるように」。対応: 送信再開 MD に方針と「止めた社は社名・何が気になるか・どうすれば送れるかを部長日報に1行ずつ」を明記／保留の #consult は「次: 人判断のみ」をやめ、Grok がスレに社ごとの止めた理由を書く・理由が無ければ次の送信再開で送る形に変更。Grok 側（Drive の手順）の了承待ち条件の書き換えは Jarvis 経由（Todoist）。317 FB 対応 20261118-2310 | Claude |
| 2026-11-25 | 日報メールの `--mark` 取込（PR #668）: `mgmt-`（S9）は管理会社台帳、`repair-` は修繕台帳、他は RE 台帳へ振り分け。送信日は note の日付→メール日付（JST）。失敗行（台帳に無い id 等）があるメールは処理済みにせず次回再取込、3回続けて失敗で #ops に1回通知。同じ id・日付の再取込は冪等 |
| 2026-11-30 | **保留ロジック修正**。週次バッチで渡した社が同じ実行で保留になり、バッチは「送れ」・#consult は「保留」で食い違った（W49: 21社中11社）。保留判定を書き込み前に移し、最後に渡してから24時間の猶予を追加（S9 の直しは 11/28 松野さん了承）。あわせて、Gmail の包み URL を出力時に外し、接触済みと同じドメインの `discovered` 社を「重複の疑い」として外す | Claude |
| 2026-12-02 | **台帳の Supabase 正本化・段階1**（松野さん了承 12/2）。印の記録表 `kurashift_vendor_marks`（anon は INSERT のみ・書き込みトークン必須）と反映プログラム `jarvis_kurashift_vendor_marks_apply.py` を追加。移行期間は YAML にも同じ印を当て、既存 sync で上書きされないようにする。YAML が無い所では当てずに残す。番頭さん向け手順は `印の記録_書き方_Supabase_20261202.md`。段階2（約18本の読み先切替・YAML/B64 Secret 廃止）は未着手 | Claude |
| 2026-12-03 | **段階2**（松野さん了承）。`load_list`/`save_list` が env `JARVIS_VENDOR_LEDGER_BACKEND=supabase` で業者表を読む・差分だけ書く（約18本が一括で切替）。`--mark`/`--apply-marks` は記録表へ INSERT（source=orca、日報メールは hawk）してすぐ反映。YAML→表 sync と re/mgmt の B64 追従は止める。GHA 見守りも表から読む（リポ変数）。YAML にしかなかった列（list_no 等）と `ledger_extra`・設定表を追加。移し替え・照合 `jarvis_vendor_ledger_migrate.py`。YAML・B64 の廃止は手順書まで（削除は大佐了承後） | Claude |
| 2026-12-07 | **S9 の会社単位の担当確保と印の追加だけの口**（アイテム328・4者協議 12/7・松野さん了承「足してよい（試験まで進める）」）。`kurashift_vendor_claims`（held か result_unknown は会社ごとに1行・期限既定3時間・期限切れは結果不明で在庫に戻さない）と RPC（在庫・担当を取る/返す・印を足す、service_role だけの片付け）。ホーク用・番頭用の鍵を別に持つ（`kurashift_private.vendor_claim_tokens`）。result_unknown は印の表へ入れず `--apply-marks` の規則は変えない。PR #909 の物件調査と同じ作り | Claude |
| 2026-12-13 | **S2 の送り手を番頭さん（VM）に固定**（松野さん 2026-12-13 #ops・000 大佐指示・次回基準）。ホークは S2 を送らない（二重送信防止）、S4・S9 は変えない。対応: ①S2 のバッチ・送信再開 MD の先頭に「番頭さんだけが送る・ホークは送らず番頭さんへ」②`#ops`・`#consult` の S2 の文面を番頭さん `<@U0CM0MLFBGT>` 宛てに ③出し直しで候補が痩せる原因＝「過去28日に渡した社」を mark の有無に関係なく除外していた（候補は pending／discovered だけなので、外れていたのは送られずに戻った社だけ）→ 外すのは保留中の社だけにし、戻った社は先頭へ ④保留の `#ops` の「判断待ち（…）→ #consult で送る／外すを判断」をやめ、送り手が社ごとの理由1行・無ければ送信に揃えた。テスト `scripts/tests/test_vendor_stall_s2_banto_20261213.py`。バッチの置き場（Grok 用 Drive 箱）は変えていない | Claude |
| 2026-12-18 | **業者開拓フォローの直し（4者協議 12/18 決まり1〜5・大佐了承）**。事実: 12/8 以降 S2 は1日0〜1社（束が3社のまま・フォーム成功1/3）、答えた保留5社が戻らない、S9 の保留の宛先が Grok 決め打ち。対応: ①上限は送れた数・候補は2倍（補欠）、ホーク向け指示の「スキップ分を別店で埋めない」を「キュー内の次の社で埋める」に ②`--release-hold` で「送って」の社を次の束の先頭へ ③保留の理由を書く人を台帳の最後の送り手から ④Phase 2 の上限を5→6（`PHASE_DAILY_LIMIT`）、台帳設定 re の `daily_outreach_limit` を 6 へ（mgmt は 1 のまま） ⑤営業お断り＝skip、ロボット確認・Googleサインイン＝メール・電話へ回す印。テスト `scripts/tests/test_vendor_outreach_fix_20261218.py`。Grok 側 Instructions への貼り直し（`config/grok_*_paste.md`）は Jarvis 経由 | Claude |
| 2026-12-18 | **S9（管理会社）の送り手も番頭さんに固定**（松野さん 12/18 決定・大佐経由・次回基準）。ホークは S9 を送らない。対応: ①runner の S9 の既定の送り手を番頭さん ②保留の理由を書く人も番頭さん ③`#ops`・`#consult`・`s9_precheck`・S9 送信再開の文面を番頭さん宛て（メンション）・「ホークは送らず番頭さんへ」 ④このフォルダの CLAUDE／flow／README ⑤Grok 向け貼り付け文（`config/grok_mgmt_vendor_bot_grok_paste.md`・部長・S2）から S9 の送信指示を外した。62_ の当番表は大佐が別 PR。S4 は変えない | Claude |
| 2026-12-09 | **段階3: S2/S9 の YAML 台帳と B64 Secret を廃止**（松野さん了承 12/8）。最後の写しは非公開リポのブランチ `archive/kurashift-vendor-ledger-20261209`。GHA の env 2行を削除、env 無しの保存は止める。**廃止済み（2026-12-09）**: Mac の改名と Secret 削除は松野さんが実行し、後の確認も成功。修繕（S4）は従来どおり | Claude |
| 2026-12-22 | **S2 stale_marks の誤赤を止める**（続く赤の決まり②: 見張りの判定ずれは赤にしない・500 隊長指示）。事実: 12/22 00:01 に「送信が止まっています」の赤が出たが、前日の送信は 9:30 のパックに `--mark` 行があり、台帳への反映が翌朝の日報メール取込（`jarvis_grok_bucho_mail_apply.py`）まで遅れていただけ。直し: `stale_marks_reason`／`health_rating` の数え終わりを「取込で反映済みの日」（`.jarvis_state/grok_bucho_mail_apply.json` の `last_run_at` の JST 日付の前日）までにする。取込待ちの間は 🟡（stall_status は ok、meta に `mark_import_pending`）、追加バッチも出さない。取込の状態が読めない・36時間より古い（取込が止まっている）ときは従来どおり。取込済みの日までで目安を超えれば従来どおり 🔴。テスト `scripts/tests/test_vendor_stall_mark_import_lag_20261222.py` | Claude |
| 2026-12-29 | **GHA の見守りも取込の時刻を見る**（300 ラス隊長の赤確認）。事実: 12/29 02:22 JST の GHA 見守り（平日16:00の予定が遅れて実行）が「送信が止まっています（最終12/24）」の 🔴 を #ops に出した。12/28 の S2 は6社が送信済みで、番頭さんの `--mark` 5行も日報メールにあり、12/29 05:03 の取込で台帳へ全部入った（取り違え・社名キーの揺れ・11/25 の S9 の件の再発ではない）。GHA は Mac の `.jarvis_state/grok_bucho_mail_apply.json` を持たず、12/22 の取込待ちの判定が効いていなかった。加えて GHA は UTC の日付で数えていた。直し: 取込（`jarvis_grok_bucho_mail_apply.py`）が時刻を `sync_meta` の `vendor_mark_import` に置き、`mark_import_cutoff` はローカルのファイルと sync_meta の新しい方を使う。読めなければ従来どおり。GHA の見守りは `TZ=Asia/Tokyo`。テスト `scripts/tests/test_vendor_stall_mark_import_shared_20261229.py` | Claude |
| 2026-12-26 | **S2 の束を使い切ったら次の束を出す**（アイテム541 再確認・大佐 12/26）。事実: 12/22 の追加バッチは27社（1日の候補12社で約2.25日分）で、12/24 に送り手の「未試行0社」→12/25 は S2 0社。台帳の未送信は42社あるので queue_ready は足りて見え、印の取込待ちで停滞判定も保留、週替わり前のため次の束が出なかった（PR #1371 の重複止めは S9 の版にだけ効いていて無関係）。対応: 渡した社数を state `last_batch_size` に残し、渡した日を1日目として ceil(社数/1日の候補数) 日たったら追加バッチ（`s2_batch_spent`・7日分ある束は週替わりに任せる・記録の無い旧版は判定しない）。12/28（月）は週替わりで W53 が出る（読み取りの試算で84社）。テスト `scripts/tests/test_vendor_stall_s2_batch_spent_20261226.py`。 |
| 2026-12-23 | **電話の道をやめる**（松野さん決定 12/23 #consult・000大佐経由・次回基準）。決まり5のロボット確認・Googleサインインの行き先を「メール・電話」から「メール（宛先がある社だけ）／無ければ skip」に。channel=phone は読み側で skip 扱い（S2 候補・S9 送れる相手・保留の出口から外す。台帳は書き換えない）。束の文面（`FORM_BLOCK_RULES`）・Grok 貼り付け指示も同じ。skip の分は補欠（上限の2倍）の次の社で埋める前提は変えない。点検の直し: 束 JSON も channel を effective に（電話＋メール宛先 → email）・電話だけの扱いは S2/S9 だけ（S4 は従来どおり）・送り済みの社（contacted_at・precheck_sent_at あり）へのロボット確認・サインインの印は status・記録を変えない（営業お断りの skip は送り済みでも通し、送った記録は残す）・重複の疑いはメール宛先のドメインも見る（フリーメール・中部の ISP はサブドメインも除く）・送り手に渡す channel の読み替えは S2/S9 だけ（S4 は従来どおり）。テスト `scripts/tests/test_vendor_outreach_fix_20261218.py`。 |
| 2026-12-23 | **保留の相談（#consult）を 🟡 にする**（続く赤の決まり①④・アイテム589）。事実: /kpi/red の「516 S2」の赤 20回のうち 15回は #consult の保留の相談で、本文に判定行が無く #consult の既定で 🔴 になっていた（12/8〜12/23 ほぼ毎晩）。保留は束が次の社へ進み、理由が無ければ送る前提なので「今日手を打たないと損が出る」赤ではない。直し: `build_held_consult` の2行目に `判定: 🟡 保留の理由待ち（送り手）` を明示。#ops の「送信が止まっています」は従来どおり 🔴（12/22 の取込待ちの誤赤は 12/22 の直しで止めた）。テスト `scripts/tests/test_vendor_stall_held_consult_yellow_20261223.py` | Claude |
| 2026-12-25 | **同じ束の重複止めと、2日続けて未実行の社の skip**（アイテム541・大佐指示）。事実: S9 送信再開が6時間ごとに同じ中身で積まれた／S2 の1社が確認ダイアログで未送信のまま何度も先頭に出た（台帳に未実行の印が無かった）。決まりは §2「未実行」「同じ束を重ねない」。テスト `scripts/tests/test_vendor_stall_dedupe_unexecuted_20261225.py` | Claude |
| 2026-12-29 | **S2 は土日も送り、見張りも土日を数える**（松野さん 12/29 夜の決定・大佐経由。「土日は止める」案は取らない）。直し: ①束の文面（`grok_weekly_kickoff`）に「土日・祝日も平日と同じく本日分を送る」「土日を含めて毎日続きから送る」の2行、#ops 確認の目安を「2日（土日も数える）」に。②`stall_runner` の止まりの日数は S2 だけ暦日（`EVERY_DAY_LANES`・`lane_gap_days`）。S9 は平日のまま。理由文は S2 が「◯日」、S9 が「平日◯日」。閾値の数（S2 黄5・赤8・上書き2）は変えていない。取込待ち（12/22）の数え終わりも同じ暦日で数える。③GHA の見守りを毎日 16:00 に。Mac の朝・夕は元から毎日。年末年始（12/29〜1/5）の停止は扱いを変えない（12/30 確認: そういう決まりは無かった。下の 12/30 の行）。日報（`jarvis_vendor_outreach_daily_report.py`）の「休日（土日）」「前営業日」は今回は未変更。テスト `scripts/tests/test_vendor_stall_s2_weekend_20261229.py` | Claude |
| 2026-12-30 | **S9 は平日の朝に本日分を渡す**（300 ラス隊長の赤確認）。事実: S9 は週次バッチが無く、本日分の受け渡しファイル（`outbox_to_teams/re/` の `YYYY-MM-DD_HHMM_S9送信再開_本日分.md`、S2 と同じ置き場）は止まり判定（平日2日）の後にしか出ていなかった。12/27〜29 は渡した記録もファイルも無く、送り手の「本日分が未着」は事実。12/29 は取込待ちの判定で止まりも保留になり、12/30 05:03 に初めて出た（同じ実行で赤）。日報は S9 も「渡してから7日は束あり」と見ていたので「束あり」と食い違った。直し: (1) `s9_daily_handoff_due` で、平日・送れる候補あり・今日まだ渡していない（offers・送信再開・保留の出口のどれも今日でない）・今日の上限まで未送信なら、朝の実行で本日分を渡す（GHA は渡さない）。土日は渡さない（S9 は平日だけ）。(2) 日報の S9 の「束あり」は渡した日だけ。無い日は「束未着（本日分の受け渡しなし）」。(3) 「年末年始の停止（12/29〜1/5）」は台帳・docs・コードのどこにも無い決まりで、12/29 の指示文の言い回しをコメントに写した誤り。コメントを直した。テスト `scripts/tests/test_vendor_stall_s9_daily_handoff_20261230.py` | Claude |

## 品質ゲート　空の草案だけ送信ボタンを外す（2026-12-19 アイテム252・松野さん決定）

送信操作付きカードで元草案が空白ならNG。件数は非空の草案数。**NG の時だけ、カードから「この草案で送信」を外し、NG を1行で示す**（カード自体・編集して送信・返信なし・他の行は出す）。OK・要確認は従来どおり。
実行日ごとの記録は `~/.jarvis_state/quality_gate/516/YYYY-MM-DD.jsonl`。1行＝判定1回、再試行も1回として数える。各行に規則ID・状態・件数を記録する。dry-runは対象外。
`config/quality_gate.yaml` の `vendor_reply_send_card` の mode は `enforce`（止める形）。記録だけに戻す時は `observe`、休止は `"off"`。

## 日報（アイテム524・2026-12-16）

毎朝の日報（S2/S9 の送った先・未送信の理由・持ち越し）は `scripts/jarvis_vendor_outreach_daily_report.py`（読むだけ）。詳細・電話記録の第2段案は `日報_業者開拓_第1段と電話記録の案_20261216.md`。出力は社名入りなので `~/.jarvis_reports/vendor_outreach_daily/`（リポに入れない）。
2026-12-27〜（松野さんの通話からの要望）: 冒頭に「0. まとめ」（持ち越しの新規／継続／解消・だれ待ちの内訳と次の一手・S2 の残りの見通し）。送信は日ごとに「送信／束未着／休日（土日）／失敗（skip の理由別）／台帳未反映（印の取込待ちを含む）」に書き分け、平日の S2 で束があるのに0社の日は「止まりの疑い」と出す。だれ待ちは台帳のメモの書き方で分ける（返事から30日超＝長期停滞、判断・回答の中身＝本人判断待ち、こちらが最後に返した＝相手待ち、受け取っただけ＝AI作業待ち）。前日比は出力先の `carry_YYYY-MM-DD.json`（社の id だけ）で数える。

2026-12-29〜（S2 は土日も送る決定に合わせる）: S2 の土日は送る日として扱い、「休日」と書かない。束がある土日の送信0は平日と同じく「止まりの疑い」。S2 の「前日」は土日を飛ばさない（月曜の前日＝日曜）。S9 は平日だけ送る日のままで、土日は「休み（S9 は平日のみ）」、前の日は「前営業日」。日ごとの表の列は「送る日か」（送る日／送る日（土日）／休み（平日のみ））。残りの見通しは S2 を暦日で数える（「約◯日」・毎日6社の場合の終わる日）。持ち越しの新規（前回の控えなし）も S2 は前日、S9 は前営業日から。月曜の日報で前日（前営業日）の送信が今週の外になり 0社と出ていたのも直した。テスト `scripts/tests/test_vendor_outreach_daily_weekend_20261229.py`。

## 人に渡す時に変える所

値はここに書かない（本物は `.env.jarvis_private` か GHA Secret。変数の名前の見本は `config/personal.example.env`、書き方の手本は `docs/人に渡せる作り_書き方の手本_20261212.md`）。

- 業者の一覧 … 見本 `config/kurashift_re_vendor_list.example.yaml`・`config/kurashift_repair_vendor_list.example.yaml`・`config/kurashift_mgmt_vendor_list.example.yaml` から、相手の一覧を作る（実物はリポに置かない）
- 送信元・署名の名前 … 変数 `OWNER_EMAIL`・`PERSONAL_NAME`
- 定期の便りの文面と間隔 … `config/kurashift_vendor_nurture.yaml`（`approved: true` にするまで送らない）
- 停滞の色の基準 … `scripts/jarvis_vendor_outreach_stall_runner.py` の `HEALTH_RULES`
- 日報の出力先 … 変数 `JARVIS_VENDOR_DAILY_OUT`（社名が入るのでリポの外）
- 品質の止め方 … `config/quality_gate.yaml`
- 停止 … 変数 `JARVIS_VENDOR_OUTREACH_STALL_DISABLE`・`JARVIS_VENDOR_NURTURE_DISABLE`
- launchd のラベル名 … install スクリプトと plist に作った人の名前が入る。相手の名前に直す

## 入れる物の一覧

- Mac の Python 環境（runner の既定は `~/selenium_env/venv/bin/python`）と `supabase`・`pyyaml`
- Supabase（`JARVIS_SUPABASE_URL`・`JARVIS_SUPABASE_SERVICE_ROLE_KEY`）の業者の台帳と印の表（`kurashift_vendor_marks`）
- 業者を探して送る外のボット（Grok。貼り付ける指示は `config/grok_vendor_outreach_bot_grok_paste.md` など）
- GHA の定時: `.github/workflows/kurashift-vendor-outreach-stall.yml`（毎日 16:00）
- launchd: `launchd/install_bucho_inbox_poll_launchd.sh`（15分おき）・`scripts/install_vendor_outreach_daily_report_launchd.sh`（毎朝の日報）
- Slack の Bot と Webhook、日報の画像を作る Chrome（変数 `JARVIS_CHROME`）
