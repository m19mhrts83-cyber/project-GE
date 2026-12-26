# フロー — 814 Jarvisダッシュボード更新係

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/814](https://jarvis-dashboard-amber.vercel.app/agent-team/814)と、このフォルダの [`flow.json`](./flow.json)
- FlowForge は移行期間の参考・読むだけ: [flow_wkFbA0v6bq3ouq9dmpX-cxc1](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_wkFbA0v6bq3ouq9dmpX-cxc1)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

- 正本: [`flow.json`](./flow.json)（この図はそこから起こした写し。直す時は flow.json）
- 指示書: [`CLAUDE.md`](CLAUDE.md)／ [`TASK.md`](TASK.md)
- 状態: **設計中・試運転あり（2026-12-22 第2稿）**。Q1=B・Q2=A・Q3=A・Q4=A・Q5=A は決定済み、Q6〜Q8 は松野さんの決定待ち。AI は使わない（ルールだけ）

## 1. 現行と案（既存／試運転／案を分ける）

```mermaid
flowchart TD
  n01["n01 起動A launchd 12:30（稼働）"] --> n03["n03 停止スイッチ（稼働）"]
  n02["n02 起動B 外側の番人 GHA 朝（Q1=B・画面と /agent-team を読む）"] -.-> n03
  n03 --> n04["n04 投影更新 push（稼働）"]
  n04 -->|成否どちらも| n05["n05 既存の点検 ログ時刻と push の終了コード（稼働・赤 Q6）"]
  n04 -.ログを読む.-> n06["n06 push ログ点検（試運転）"]
  n06 --> n07["n07 画面別の鮮度（試運転・Q2 決定）"]
  n07 --> n08["n08 /agent-team の鮮度 8日（試運転と番人・Q4 決定）"]
  n08 --> n09["n09 判定 ok/部分/失敗（試運転）"]
  n09 --> n10["n10 記録 trial.log（試運転）"]
  n09 -.拡張は別 PR.-> n11["n11 #ops（既存は n05 から）"]
  n05 -->|48h超・push失敗| n11
  n11 --> n12["n12 人：対応・改修案は #consult"]
  n12 -.人の了承後に再実行.-> n04
  n09 -.出さない・Q5.-> n13["n13 週1 #report（出さないと決定）"]
```

## 2. 工程表（番号・実行者・成功／部分成功／失敗）

| 番号 | 工程 | 種別 | 実行者・道具 | 状態 | 成功／部分／失敗 |
|---|---|---|---|---|---|
| n01 | 起動A（Mac launchd 毎日 12:30） | プログラム | Mac launchd com.matsunoma.jarvis.dashboard-push → launchd/dashboard_push_runner.sh | 稼働 | 成功: runner が最後まで走り「# end exit=0」が出る／部分: —／失敗: Mac が止まっていると起動せずログも出ない（今の点検は気づけない） |
| n02 | 起動B（外側の番人：GHA 毎朝 07:00 JST に画面と /agent-team の鮮度を読む） | プログラム | GitHub Actions jarvis-dashboard-outer-watch-814.yml → jarvis_dashboard_outer_watch_814.py | 稼働前の確認待ち | 成功: 画面も /agent-team も目安内（黙る）／部分: 読めない所がある（#ops）／失敗: Supabase を読めない（#ops。「問題なし」にしない） |
| n03 | 停止スイッチ | プログラム | 環境変数 JARVIS_UI_CYCLE_DISABLE=1（既存）／試運転は JARVIS_DASHBOARD_TRIAL_814_DISABLE=1 | 稼働 | 成功: スイッチが読めて分岐できる／部分: —／失敗: 読めない時は止めずに続ける（既存の動き） |
| n04 | 投影更新（カード引落ウォッチ → situation_watch → push） | プログラム | jarvis_card_debit_watch.py → jarvis_situation_watch.py → jarvis_dashboard_push.py（+ lane_digest・lanes・finance・subscriptions） | 稼働 | 成功: push が exit 0 で、件数 JSON が出る／部分: 一部の子（cards など）が失敗しても push 本体は続く（子の失敗は 0 件として出る）／失敗: push が非0。終了コードを控えて n05 へ進み、最後に同じコードで終わる |
| n05 | 🔴既存の点検（ログの時刻と push の終了コード） | プログラム | scripts/jarvis_ui_cycle_814_815.py --agent both --post（runner の最後） | 稼働 | 成功: push が成功し最新ログが 48h 以内／部分: —／失敗: 0 バイトのログでも時刻が新しければ OK／画面別は見ない／815 と共有／Mac が止まった日は n02 の受け持ち |
| n06 | push ログの点検（0 バイト・終了行なし・抜けた日） | プログラム | scripts/jarvis_dashboard_trial_814.py trial（読むだけ） | 試運転 | 成功: 3日とも完走ログあり／部分: —／失敗: ログのフォルダが読めない→unknown（OK にしない）。0 バイト・終了行なし・抜け日→stale |
| n07 | 画面ごとの鮮度（sync_meta を読み戻す。30h・お金系 48h） | プログラム | jarvis_dashboard_trial_814.py（Supabase を select するだけ・書かない） | 試運転 | 成功: 全画面が目安内／部分: 読めない画面がある（unknown＝OK にしない）／失敗: Supabase を読めない→全画面 unknown |
| n08 | /agent-team の同期の鮮度 | プログラム | jarvis_dashboard_trial_814.py の step_agent_team（試運転と毎朝の番人・読むだけ） | 試運転 | 成功: 8日以内／部分: —／失敗: ファイルが読めない・時刻なし→unknown。8日超→stale（どちらも番人は #ops） |
| n09 | 判定（ok／部分成功／失敗） | プログラム | jarvis_dashboard_trial_814.py judge | 試運転 | 成功: 全て ok／部分: partial（読めない所あり）／失敗: failed（古い・0バイト・抜け日） |
| n10 | 記録（試運転ログ） | プログラム | jarvis_dashboard_trial_814.py save_run | 試運転 | 成功: 書けた／部分: —／失敗: 書けない→終了コード1 |
| n11 | 報告（Slack #ops） | プログラム | jarvis_slack_webhook_post.py（既存の n05 が使う）。試運転は送らない | 稼働 | 成功: OK は投稿しない／部分: —／失敗: Webhook 失敗は runner が「continue」で握りつぶす（本線は止まらない） |
| n12 | 人：異常時の対応・UI 改修案 | 人 | 松野さん（Jarvis／Claude が補助） | 手動 | 成功: 対応できた／部分: —／失敗: — |
| n13 | 週1の生存確認（#report）は出さない（Q5=A） | プログラム | なし（作らない） | 未着手 | 成功: —／部分: —／失敗: — |

保存と画面反映は別: 今の確認は sync_meta の**保存の時刻**まで。画面に出たかは未確認（U2）。

## 3. 既存の穴（2026-10-27 の指摘を 2026-12-22 に実物で照合）

1. **止まったときに黙る**: 点検は push の後ろにあり、push が落ちた日・Mac が寝た日は点検ごと動かなかった → Q1=B（外側の番人＝Mac 停止）・Q3=A（push 失敗でも点検。2026-12-26 に直した）。実例: **12/10 は push が時間切れで落ち、点検も知らせも無かった**。12/20 の 0 バイトのログは後からまとめて空にされた形で、push 失敗の証拠ではない（未確認 U1）。
2. **画面別の鮮度を見ていない**（ログ時刻のみ）→ 試運転 n07。目安は 30h・お金系 48h（Q2=A 決定）。
3. **`/agent-team`**: 10/25 から止まっていたのは古い話。今は GHA 週次同期で更新されている（12/19・約3日前）。814 が8日を目安に読むだけで見る（Q4=A 決定）。
4. **815 と点検を共有**（815 は KURASHIFT を見ていない）→ Q6。

## 4. 4点まとめ

- トリガー: 時刻（Mac 12:30・既存）＋（案）毎朝の外側の番人
- 権限: 読む＝自動／書く＝Supabase への投影（既存）のみ。試運転は書かない。UI改修・対外送信・削除はしない
- 作業内容: 投影更新（既存）→ push ログ・画面別・agent-team の読み戻し点検（試運転）
- 報告: 異常だけ `#ops`（既存）。改修案は `#consult`。週1の生存確認は出さない（Q5=A）

## 5. 未決の問い（1問ずつ・おすすめ1つ）

| ID | 問い | 選択肢 | おすすめ |
|---|---|---|---|
| Q1 | Mac が止まった日に気づく『外側の番人』を置くか（どこに） | A: 置かない（今のまま）<br>B: GHA が毎朝 sync_meta を読み、画面が目安超なら #ops（Mac の外から見る）<br>C: Mac の launchd に第2便を足す（Mac が止まると意味がない） | B（Mac の外から見るのでMac停止にも気づける。既存 heartbeat に相乗りでき、AI 使用量ゼロ。実装は了承後の別 PR） |
| Q2 | 画面ごとの鮮度の目安（時間）はこれでよいか | A: triage・watch・cards は30h、finance・subscriptions は48h<br>B: 全部 48h（今の点検と同じ）<br>C: 画面ごとに松野さんが決める | A（毎日12:30更新なので30h＝1日抜けで検知。お金系は週末の抜けを許して48h）<br>**決定: A（2026-12-25 松野さん）** |
| Q3 | push が失敗した日も点検（と #ops）まで必ず届くようにするか | A: 直す（push の終了コードを点検に渡し、落ちても点検を走らせる）<br>B: 直さない（Q1 の外側の番人に任せる）<br>C: 今のまま | A（B と併用。内側で気づければ、外側の番人は Mac 停止だけを担当できる）<br>**決定: A（2026-12-26 松野さん）** |
| Q4 | /agent-team（実装状況ページ）の鮮度を 814 の担当に入れるか | A: 入れる（8日を目安に読むだけ）<br>B: 入れない<br>C: 別の社員にする | A（読むだけで足りる。同期自体は GHA のまま）<br>**決定: A（2026-12-26 松野さん）** |
| Q5 | 週1回の『生存確認』を #report に出すか | A: 出さない（異常だけ #ops）<br>B: 週1で1行出す | A（外側の番人 Q1 が動いていれば生存確認は不要）<br>**決定: A（2026-12-26 松野さん）** |
| Q6 | 814 と 815 の点検を分けるか | A: 814 は 814 の物だけ見る。815 の中身は 815 を具体化する時に決める<br>B: 当面は共有のまま | A（今回は 814 の読み戻しを足すだけで、815 には触らない） |
| Q7 | TASK.md に混ざっている別件（Obsidian 読取 API・履歴画面の訂正・月別 Journal）の置き場 | A: 別件は TASK.md の末尾に『別件の記録（814 の役目ではない）』として退避。移す先の社員・案件の決定は後<br>B: 別の社員・案件フォルダへ移す（移す先を決めてから別 PR）<br>C: このまま | A（本 PR では中身を消さず分けるだけ。移す先は松野さんが決める） |
| Q8 | 過去に見つけた push ログの穴（例: 12/20 の 0 バイト）を、毎回 failed にし続けるか、『既知（初回検出日つき）』として partial に下げるか | A: 毎回 failed（初回検出日は付けない）<br>B: 初回検出日つきの『既知』として partial にし、新しい穴だけ failed。既知は一覧に出し続け、直近3日の窓を外れたら自然に消える<br>C: 手で『対応済み』にするまで failed | B（既知は消さず日付つきで残すので見落としにくく、新しい異常が埋もれない） |

## 6. 実装の切り出し（決定後の別 PR）

1. Q3=A: runner で push の終了コードを点検に渡し、落ちても点検を走らせる（launchd 登録は変えない）→ **2026-12-26 実装済み**
2. Q2: `jarvis_ui_cycle_814_815.py` の判定を、試運転の画面別読み戻しに置き換える（決まった閾値で）
3. Q1=B: GHA に Mac 最終 push の鮮度チェックを追加し、異常の時だけ `#ops`（Secret の確認が先・U3）
4. Q4=A: `/agent-team` 同期の時刻を判定に含める → **2026-12-26 実装済み**
5. Q6=A: 814 と 815 の点検を分ける（815 は 815 を具体化する時）
