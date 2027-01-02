# メール要対応係（116）

管理者／パートナーの **要返信・要処置メール** を Slack `#consult` で捌く係。  
ボタン: **返信する／見送り／Todoist追加**。空室対策のメールには **ディオに依頼**（003 が返信案）。業者返信（VR）は **516**。

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/116](https://jarvis-dashboard-amber.vercel.app/agent-team/116)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

- **FlowForge（移行期間の参考・読むだけ）**: 未作成。当面の正は [`flow.md`](./flow.md)（v2・618 形式の20工程、2026-11-15 松野さん了承）
- 一覧・進捗: [`15_FlowForge全体系_進捗_20261010.md`](../../15_FlowForge全体系_進捗_20261010.md)
- 設計正本: [`Jarvis_メール要対応_Slack操作_20261019.md`](../../../Jarvis_メール要対応_Slack操作_20261019.md)

## 1. 役割

- やること:
  - `triage_items` pending → **スコア上位5**を `#consult` へ。**本線は短索引**、**カード（要旨＋ボタン）はスレ**（Bot時。Webhookは本線に短カード）
  - 見送り連続学習の監視／unmute 案内
  - 障害・枠切れは `#ops`
  - **スター付きメールの起票（入口の一つ・工程03、2026-11-15 松野さん決定）**: 松野さんが自分でスターを付けたメール（人が選んだもの）を Todoist に起票する。道具は Claude 予定タスク「スター付きメール→Todoist起票」（平日 8:38 JST・`trig_01Da1EyELbZPFbYJheDT2BtU`）。Gmail ラベル `Todoist済`／Todoist ラベル `スター起票`。報告は #report に1通（11/22 まで毎回、以後は🟡🔴のみ）
  - スター付き・`Todoist済` のメールはカードに出さず、「後回し」でも二重に起票しない（突き合わせの鍵は Gmail スレッドID。116 の Todoist 説明欄 `gmail_thread=<id>`）
- やらないこと:
  - 了承なしの Gmail 送信（ボタン＝了承）
  - 業者返信 VR（`re-vendor-*`）の処理（**516**）
  - 111 のパートナー `#report` 差分報告
  - 211 の管理会社定型下書き本線
  - GenMail MD 入口の代替（レーン推定のみ同系）

## 2. 動き出す合図（確定 2026-10-19・T1〜T5 すべて）

- [x] **T1 時間＋朝バンドル**: `jarvis_morning_mac_refresh` soft-fail で `--from-triage --limit 5`
- [x] **T2 時間（昼）**: 平日 12:30 JST GHA `jarvis-mail-action-noon.yml`
- [x] **T3 イベント**: `jarvis_night_triage` 成功後に相乗り投稿
- [x] **T4 人が頼む**: 「メール要対応出して」→ `jarvis_mail_action_slack_post.py --from-triage`
- [x] **T5 変化・失敗を見回る**: 朝バンドルで `--health --notify-ops`（異常時のみ `#ops`）

## 3. 実行権限

| 方法 | 使う？ | 内容 |
|---|---|---|
| CLI | ○ | `jarvis_mail_action_slack_post.py` / `jarvis_mail_action_mute.py` |
| launchd／朝バンドル | ○ | morning soft-fail（T1・T5） |
| GHA | ○ | noon（T2） |
| Slack Bot／Webhook | ○ | `#consult` 投稿・Interactivity は Dashboard |
| ブラウザ | × | |
| Cursor 会話 | △ | 手動依頼・unmute |

**秘密**: `.env.jarvis_private` のみ。値は MD に書かない。  
**人が確かめる（必須）**: Slack ボタン（返信本文・見送り・Todoist）。お金・外に出す・消す。

## 4. 報告先

| 種別 | 行き先 |
|---|---|
| 要判断カード | Slack `#consult`（本線） |
| 障害・健全性異常 | Slack `#ops` |
| 完了・生存 | **2026-12-11〜 0件の1行は出さない**（2026-12-11〜 大佐の決定・松野さん了承。設定・戻しは `scripts/jarvis_report_quiet_100.py` の「差し替え」行）。1件以上は従来どおり #consult のカード。以下は旧の出し方（戻した時）: 朝の回（mac_morning_refresh）でカード0件の日だけ `#report` に🟢1行（例: 要対応0件（流し読み・業者返信の数））、1日1回まで（松野さん 2026-11-27）。カードがある日は従来どおり1行は足さない。昼・夕の回は出さない。止まったのか0件なのかを見分けるため。`--morning` / `--dry-run` で文を確認 |
| スター起票（工程03） | `#report` に1通（11/22 まで毎回、以後🟡🔴のみ） |
| 判断ログ（工程16） | 平日21:00 の unseen 記録のあと `#report` に1通（今日出したカード数・今日たまった判断の内訳・7日合計。カードを出したのに0件なら🟡）。11/22 まで、立ち上がり確認・松野さん 11/15 |

書き出し例: `【ops】116 メール要対応 — 健全性`

### Slack 書き出し（FRIDAY／Jarvis 共通）

| ch | いつ |
|---|---|
| `#consult` | 要返信カード。末尾「次の担当」はボタンUIのため省略可 |
| `#ops` | 投稿失敗・pending過多・mute過多 |

正本: [`38_`](../../38_Slack書き出し_FRIDAY_Jarvis_20261018.md)

## 5–6. 成果物・手順

```bash
cd ~/git-repos && set -a && source .env.jarvis_private && set +a
~/selenium_env/venv/bin/python scripts/jarvis_mail_action_slack_post.py --from-triage --dry-run
~/selenium_env/venv/bin/python scripts/jarvis_mail_action_slack_post.py --from-triage
~/selenium_env/venv/bin/python scripts/jarvis_mail_action_mute.py --list
~/selenium_env/venv/bin/python scripts/jarvis_mail_action_mute.py --unmute 'from:addr@example.com'
~/selenium_env/venv/bin/python scripts/jarvis_mail_action_mute.py --health --notify-ops
```

停止: `JARVIS_MAIL_ACTION_SLACK_DISABLE=1`

## 返信の下書き（estate／m19m・2026-12-20）

Orca の Gmail コネクタは admin の箱しか見ないので、estate・m19m 宛のメールへの返信は下のコマンドで作る。

- 返信の下書きはこのコマンドで作る。差出人は **元メールの宛先のアカウント**（`--account estate|m19m`）。違う箱だと元メールが見つからないか、宛先が合わない注意が出る
- 件名は `Re:` を自動で付け、元メールのスレッドに入れる（threadId・In-Reply-To・References）
- **送るのは松野さんの1通ごとの了承後**。了承の無い `--i-confirm-send` はしない。了承は1通ごと（まとめての了承で何通も送らない）
- noreply・自動通知の宛先には下書きも作らない。admin の token では下書きも送信もしない（止まる）
- 動作確認は `--dry-run` か、自分宛ての下書きを作って消すところまで

```bash
cd ~/git-repos && set -a && source .env.jarvis_private && set +a
PY=~/selenium_env/venv/bin/python
# 1) 下書きを作る（送らない）。差出人＝元メールの宛先のアカウント（estate か m19m）
$PY scripts/jarvis_cloud_gmail_send.py --account estate \
  --reply-to-message <Gmail message id か Message-ID> --body-file 本文.txt --draft
#    元メールを検索で指す時（1件に絞れないと止まる）
$PY scripts/jarvis_cloud_gmail_send.py --account m19m \
  --reply-search 'from:<相手> subject:<件名> newer_than:7d' --body-file 本文.txt --draft
#    → draft_id と Gmail で開くリンクが出る。先に --dry-run で中身だけ見てもよい
# 2) 松野さんがその1通を了承した後だけ、下書きをそのまま送る
$PY scripts/jarvis_cloud_gmail_send.py --account estate --send-draft <draft_id>                    # 中身を出すだけ
$PY scripts/jarvis_cloud_gmail_send.py --account estate --send-draft <draft_id> --i-confirm-send   # 送る
```

## 管理会社・仲介の受信は #管理会社 のスレッドで（2026-12-29・アイテム738）

管理会社・仲介からのメールは、#consult ではなく専用の非公開チャンネル #管理会社 の会社ごとのスレッドに出し、受信 → 返信案 → 了承 → 送信済み をそこで済ませる（松野さん 12/29）。

- **動く条件**: 環境変数 `SLACK_CHANNEL_MGMT`（チャンネル ID）がある時だけ。Mac の `.env.jarvis_private` と GHA Secret の両方に入れる。**空にすれば今までどおり全部 #consult**（止める手段）。Mac だけ・GHA だけに入れると二重に出るか、出し先がそろわない
- **見分け**: 管理会社台帳のアドレス・ドメイン（フリーメールはアドレスの完全一致だけ）、登録済みのメールのスレッド、人がボタンで決めた差出人。空室などの言葉では見分けない。迷う物は #consult
- **流れ**: 取込（2時間ごと・変えない）→ Mac の係（`jarvis_mail_action_dio.py worker`・5分ごと・8〜21時）が原文を会社のスレッドへ → ボタンを待たずに 003 ディオへ渡す（12/29 松野さん決定）→ 案と［送る／直す／見送る］が同じスレッドに出る → 送るのは［送る］を押した1通だけ
- **原文**: #管理会社 だけは相手の原文をそのまま載せる（電話番号・鍵の番号・入居者情報も伏せない。理由は「非公開なので」）。パスワード・認証コード・口座番号・カード番号は「【伏せ：…】」にする。長い物は切らずに分けて出す
- **#consult へ倒す時**: 原文がそろっていない／取り込みから24時間を過ぎた／係が12時間動いていない（Mac が止まっている等）／投稿に3回失敗した／台帳を読めない
- **誤判定を直す**: ［#consult へ戻す］［#管理会社 へ移す］。押した差出人は次からもそちらに出る
- **受信の下に［見送り］は無い**: 2回で差出人を隠す学習が入り、次の返信が届かなくなるため。閉じるのは［回答不要・回答済み］か、案の［見送る］
- **二重送信を防ぐ**: ［送る］の直前に estate・admin の送信済みを見て、もう返信していれば送らずに「送信済み」にする（確かめられない時も送らない）。係も5分ごとに見て、ボタンを外す。ボットが直接送る前は `sent-check` で確かめる（0=まだ／3=返信済み）
- **覚える所**: `sync_meta` の `mail_action_mgmt_threads`（会社 → スレッド）・`mail_action_mgmt_senders`（人の決定）。会社名・アドレスが入るのでリポ・ログには出さない
- 試運転: 最初の5件は #consult に控えを1行出す（原文・会社名なし。yaml の `mgmt.trial_notices`）

```bash
$PY scripts/jarvis_mail_action_dio.py mgmt-preview --days 30                          # 出し分けの件数だけ（書かない）
$PY scripts/jarvis_mail_action_dio.py mgmt-thread --from-email <差出人> --thread-ts <ts>  # 今ある会社のスレッドを使わせる
$PY scripts/jarvis_mail_action_dio.py sent-check --triage-id <id>                     # もう返信済みか（読むだけ）
```

## ディオに依頼（空室対策のメール・2026-12-23）

空室対策のやり取り（管理会社・客付け会社との相談メール）は、カードの［🎨 ディオに依頼］から 003 ディオ（Orca のボット・空室対策の専門）へ渡し、返信案を作ってもらう（松野さん 12/23 依頼・アイテム593）。

- **出る所**: メール（kind=mail）で、件名か本文の先頭に空室対策の言葉がある物だけ。言葉・止め方・渡す先は `config/mail_action_dio.yaml` の1か所。迷う物にも出す（押すかは松野さん）。チャット・URL ボタンの回には出さない
- **流れ**: 押す → ダッシュボードが `triage_items.payload.dio` を `queued` に（カードは残り、ほかのボタンもそのまま使える）→ Mac の係（launchd・5分ごと・動くのは 8〜21時だけ `scripts/jarvis_mail_action_dio.py worker --once`。12/23 松野さん決定）が `orca orchestration send --to 'bot:…' --type handoff` でディオへ → ディオが `propose` で Gmail の下書き＋**同じスレッド**に案と［送る／直す／見送る］→ 松野さんが選ぶ
- **送るのは［送る］→ 確認ダイアログ「送信する」を押した1通だけ**。自動では送らない。送信は 116 の［返信する］と同じ経路（ダッシュボード）で、Slack に見せた文をそのまま送る。送った後、同じ文の Gmail の下書きは消す
- **［直す］**: 一言を書く窓 → その一言を付けてディオへ戻す（`revise_queued`）。新しい案が出たら前の案のボタンは外れ、前の下書きは消える。**［見送る］**: 案を閉じるだけ（Gmail の下書きは残す・元のカードはそのまま）
- **出さない物（12/24 絞り込み）**: 件名に「調査」「物件情報」などがある物（買う側の物件の話・調査の報告）、差出人のアドレスが無い物（ボットの報告）、業者返信（`re-vendor-*`・516 の持ち物）。言葉は yaml の `topic.exclude_subject_keywords`・`require_sender`
- **ボタンの無い古いカードを出し直す**: `scripts/jarvis_mail_action_slack_post.py --id <triage id> --thread-ts <#consult のスレッドの ts>`。同じ行（triage）のまま新しいカードをそのスレッドに出し、前のカードは「出し直しました」の1行に差し替える（生きたカードを2枚にしない）。先に `--dry-run`
- **係の間隔**: 5分ごと・昼だけ（8:00〜20:59。yaml の `worker.active_hours`）。夜に押した依頼は翌朝8時の最初の回で渡る。押してから渡るまで最長5分。時間外の回はログに「時間外のため何もしない」を1行残す。手で確かめる時は `worker --once --force`
- **案を出す場所**: 既定はカードと同じスレッド（#consult）。管理会社とのやり取りを1つのチャンネルに集める運用（1社1案件1スレッド・12/23 松野さん決定）へ寄せる時は、yaml の `proposal.thread_channel` にそのチャンネル ID を入れる。するとディオが `propose --thread-ts <その会社・案件のスレッドの ts>` で案と［送る／直す／見送る］をそのスレッドに出せ、送った後に「送信済み 日時・経路」の1行も同じスレッドに出る（元のカードも「送信しました」に変わる）。会社 → スレッドの対応表は無いので、スレッドは担当（ディオ）が指定する。指定が無い時はカードのスレッド。そのチャンネルに Slack アプリ（Bot）が入っていることが前提（未確認）
- 古い案のメッセージのボタンでは送れない（いちばん新しい案だけ）。松野さんが押していないメールには `propose` できない
- Gmail で下書きを直した分は Slack の［送る］では送られない（Slack の文が了承の対象）。Gmail で直した時は Gmail から本人が送り、カードは「回答不要・回答済み」
- 係は launchd から動くので、Orca には差出人の名前を `--from` で渡す（yaml の `handoff.sender_handle`。空にすると launchd からは渡せない）。渡せなかった時の理由は `~/Library/Logs/jarvis_mail_action_dio/worker.err.log` と `payload.dio.error` に1行残る
- **［送る］の直前の守り（1/3〜）**: 見送り済み・対応済みの要対応は送らない／宛先は元メールの差出人だけ／案を作った後に同じ宛先（アドレス・会社のドメイン。gmail.com などの共用メールはアドレスだけ）への送信・相手からの新着・元スレッドの増えがあれば止めて理由を残す／estate・admin のどちらかが読めなければ「確かめられない」で止める。案より前に別スレッドで送った物は見ない（案を作る側が見る）。スレッドに付かない案は確認の窓に一言出るだけで止めない
- 渡して6時間たっても案が無い時は、スレッドに1回だけ知らせる。ディオが作れない時は `decline` で理由がスレッドに出る
- 状態: `queued`（押した）→ `handed`（渡した）→ `proposed`（案が出た）→ `sent`／`dismissed`／`revise_queued`（→ `handed` へ）／`failed`
- 停止: `JARVIS_MAIL_ACTION_DIO=0`（Mac の `.env.jarvis_private` と GHA。ボタンが出ない・係も動かない）か yaml の `enabled: false`。係だけ止めるなら `launchctl bootout "gui/$(id -u)/com.matsunoma.jarvis.mail-action-dio"`
- 係の心拍は `sync_meta.mail_action_dio_worker_at`、ログは `~/Library/Logs/jarvis_mail_action_dio/worker.*.log`（件名・本文・相手の名前は出さない）
- Mac が寝ている・Orca が閉じている間は渡らない（起きた時に渡る）。その間もカードの［返信する］は使える

```bash
cd ~/git-repos && set -a && source .env.jarvis_private && set +a
PY=~/selenium_env/venv/bin/python
sh launchd/install_mail_action_dio_launchd.sh                                   # 係を入れる（初回だけ。5分ごと・8〜21時）
$PY scripts/jarvis_mail_action_dio.py worker --once --dry-run --force           # 拾う候補と渡す文を見るだけ（時間外でも）
$PY scripts/jarvis_mail_action_dio.py show --triage-id <id>                     # 元メールと依頼の状態
$PY scripts/jarvis_mail_action_dio.py propose --triage-id <id> --body-file 案.txt --note '考え方を一言' --dry-run
$PY scripts/jarvis_mail_action_dio.py decline --triage-id <id> --reason '作れない理由'
```

## 7. 改善ログ

| 日付 | 変更 |
| 2027-01-03 | ［ディオに依頼］の［送る］の直前に守りを足した（松野さん決定・アイテム593）。(1) 要対応が見送り済み・対応済みなら送らない (2) 案の宛先が元メールの差出人と違えば送らない（差出人が記録に無い時も送らない） (3) 案を作った後に、同じ宛先（アドレス・会社のドメイン）へこちらから送った物、相手からの新着、元のスレッドに増えた物があれば止め、理由を案のメッセージと `payload.dio.send_blocked` に残す（ボタンは残るので［直す］［見送る］で進める）。estate・admin の両方を読み、読めない箱があれば「確かめられない」で止める (4) 受信した箱と差出の箱が違いスレッドに付かない案は、止めずに確認の窓へ一言（`proposal.unthreaded`）。品質係（300）の確認は入れていない。場所: `lib/maDioSlack.ts`・`lib/maDioRequest.ts`・`lib/gmail/sentReplyFromEnv.ts`・`scripts/jarvis_mail_action_dio.py` |
| 2026-12-29 | 案件のメールのスレッドに入った受信は、`SLACK_CHANNEL_PURCHASE` がある時だけ #物件購入 の物件のスレッドへ（アイテム740）。順番は 購入 → 管理会社 → #consult。空なら今までどおり。決まりは 516 の CLAUDE.md の 4b |
| 2026-12-29 | 管理会社・仲介の受信を #管理会社 の会社ごとのスレッドに出し、ボタンを待たずにディオへ渡すようにした（松野さん決定・アイテム738）。［送る］の直前に返信済みかを確かめる。`SLACK_CHANNEL_MGMT` が空なら今までどおり |
| 2026-12-25 | ［ディオに依頼］が 12/25 朝から渡らなかった（係が毎回 send_failed・終了1）のを直した。原因: launchd から呼ぶ `orca orchestration send` は呼び出し元のターミナルが無く、差出人を決められずに断られていた（`no_active_sender_terminal`）。直し: 差出人の名前を `--from` で渡す（yaml の `handoff.sender_handle`）。渡せなかった時は orca の返した理由の1行をログと `payload.dio.error` に残す |
| 2026-12-24 | ［ディオに依頼］の見分けを絞った（件名の「調査」「物件情報」等・差出人なし・業者返信には出さない）。ボタンの無い古いカードを同じ行のまま出し直す `--id … --thread-ts …` を足した。係は時間外の回をログに1行残す |
| 2027-01-01 | 運営事務局の回答（読むだけ）と「この内容で募集」の了承メールを赤から外す（上の「続く赤の決まり」の追記） |
| 2026-12-31 | 赤が0件に戻ったら 🟢 を1回・了承だけの返信メールを赤から外す・未提示の枠を要対応だけで埋める（KPI アイテム589、上の「続く赤の決まり」の追記） |
| 2027-01-02 | Dashboard の判断デスク・KPI「期日切れと確認待ちの溜まり」の確認待ちも、AIナビの承認依頼の自動通知を数えないようにそろえた（`lib/deskWorthy.ts`／Loopware `lib/deskCore.ts`。パートナーの行・カードに出した行でも外す。人が返信した `Re:` は残す・KPI アイテム589） |
| 2026-12-31 | 赤の判定ずれを直した: お礼・了承だけのチャットは要返信にしない・ファイルだけは参考の件数・AIナビの承認依頼の自動通知は 002 の持ち物（上の「続く赤の決まり」の追記） |
| 2026-12-23 | 空室対策のメールに［🎨 ディオに依頼］を足した（松野さん依頼・アイテム593）。カード → `payload.dio` → Mac の係 → Orca の 003 ディオ → 同じスレッドに案と［送る／直す／見送る］。送るのは松野さんが［送る］を押した1通だけ。設定は `config/mail_action_dio.yaml`、手順は上の「ディオに依頼」 |
| 2026-12-23 | 要対応カードの拾い漏れを直した（`scripts/jarvis_mail_action_slack_post.py`）: 新しい60件の pool だけ見ていたため、流し読みが多いと一度もカードに出していない古い要対応が pool から落ち、聞かないまま週次の赤に残っていた。未提示（`slack_ma_posted_at` 無し・「待つ」でない）の mail/chat を古い順に最大20件足す。★Journal の関心で上げた物（`intent_promoted_at`）は送信者名の販促語で落とさない。枠5件とスコア順は変えない（KPI アイテム589・週次の片付け） |
| 2026-12-25 | 判断待ちの日数をカードの初めて出した日から数える（`slack_ma_first_posted_at`）・`[Grok調査]` の受け渡しを人のメールから外す（KPI アイテム589） |
| 2026-12-24 | 業者返信の見分けに業者台帳（アドレス・会社ドメイン、声をかけてから60日の内）を足した。差出人がアドレス表示の管理会社の返信が赤に残っていた（KPI アイテム589） |
| 2026-12-23 | 続く赤の数え方を決まり②⑤に合わせた: 511 の催促下書きを赤から外す・判断待ち3日超は黄・Supabase から payload を取る（KPI アイテム589、上の「続く赤の決まり」の追記） |
| 2026-12-20 | estate／m19m 宛のメールへの返信下書き: `jarvis_cloud_gmail_send.py` に `--account`・`--reply-to-message`／`--reply-search`・`--draft`・`--send-draft` を足した（こんぶ隊長の作業依頼）。送信は松野さんの1通ごとの了承後に `--send-draft <id> --i-confirm-send`。手順は上の「返信の下書き」 |
| 2026-12-08 | 夜の点検に追加（松野さん決定）: Orca「111 夜のまとめ」21:10 の precheck が 116 も見る（`scripts/jarvis_night_precheck_114_116.py`）。異常＝朝バンドルの今日の区切りに `step:mail_action_slack`／`mail_action_health` の exit=0 が無い、05:00 night_triage（lane=all）の今日の要約が無い、平日なのに GHA `jarvis-mail-action-noon` が今日11時以降に post success で1回も動いていない（朝に走る前日分の遅延便は数えない）・今日の失敗。正常の晩は AI を起こさない |
|---|---|
| 2026-12-02 | iMessage 送信係の「Messages の操作許可が付けられない」対策。原因の見当: 係の Python（uv の python3.11）は識別子のない linker の ad-hoc 署名（`Identifier=-`）で、launchd から osascript を呼ぶと TCC が名前付きの項目を作れず、オートメーションの一覧に出ない・ダイアログも出ないまま60秒待ちになっていた。送信部分を bundle id 付きアプレット `~/Applications/JarvisiMessageSender.app`（`com.matsunoma.jarvis.imessage-sender`・Dock に出ない）に包み、係は `open -g -a` で依頼dir（`~/Library/Application Support/jarvis-imessage-sender/requests/`・700／600・番号と本文はコマンド行に出さない）を渡して結果ファイルを待つ。アプリは deadline（係の待ち時間−5秒）を過ぎた・依頼dirが消えた時は送らない（許可ダイアログを後から押しても遅れて送らない）。作る: `launchd/build_imessage_sender_app.sh`（ソースが同じなら作り直さない。作り直すと ad-hoc 署名が変わり許可は付け直し）。許可確認（送らない）: `scripts/jarvis_imessage_send_worker.py --ping` → 12/2 Orca から `ok accounts=6`（ダイアログなしで通った）。自分宛てテストの宛先 `JARVIS_IMESSAGE_SEND_TEST_TO` は電話番号のほか iMessage のメールアドレスも可（松野さんの iMessage はメールのアカウントだけ。chat.db の自分発信 `message.account` の `E:` から取り `.env.jarvis_private` に追加）。12/2 23:25 `--selftest` ok・chat.db で自分発信と受信の両方を確認 |
| 2026-12-02 | 段階2を本番反映（松野さん了承）: #787 マージ（d2ce86a9）、Supabase に `20261202_chat_send_jobs` 適用（RLS 有効・anon 不可）、Mac に launchd `com.matsunoma.jarvis.imessage-send-worker` を導入（running・心拍 `sync_meta.imessage_send_worker_at`・ログ `~/Library/Logs/jarvis_imessage_send/worker.*.log`）。launchd 経由の自分宛て `--selftest` は osascript が60秒で終わらず未送信（Messages の自動操作許可が未付与とみられる）。許可が出るまで、本番カードで押すと「送れたか不明」になる。許可の対象は係の Python（`~/.local/share/uv/python/cpython-3.11…/bin/python3.11`）→「メッセージ」（システム設定 › プライバシーとセキュリティ › オートメーション） |
| 2026-12-02 | iMessage を Slack から送る（段階2・松野さん希望）。返信案カードに［📤 iMessageで送る］（名簿の phones が1件の時だけ。`JARVIS_IMESSAGE_SEND=0` で出さない）→ Slack の確認ダイアログ「送信する」＝1通ごとの了承 → `chat_send_jobs` に queued（migration `20261202_chat_send_jobs.sql`。同じ要対応は一意索引で1件だけ）→ Mac の係 `scripts/jarvis_imessage_send_worker.py`（launchd `install_imessage_send_worker_launchd.sh`・KeepAlive）が点検（返信済みでない・宛先が名簿の番号・本文が積んだ時と同じ・30分以内）してから osascript で送信 → triage を sent・本文メッセージ削除・カードを「✅ 送信しました」に。自動の再送なし（止まった・時間切れは unknown／expired で人が確認）。`JARVIS_IMESSAGE_SEND_TEST_TO` で自分宛てに差し替え、`--selftest`・`--dry-run`。導入時に Mac で「Messages を制御する」許可が要る（12/2 Orca からの自分宛てテストは許可待ちで60秒タイムアウト・未送信） |
| 2026-12-02 | チャットの返信案を iPhone でコピーできるように（松野さん報告「スマホでは文章コピペできなかった」。長押しでカード全体が見出し・``` つきで丸ごとコピーされ、本文だけを選べなかった）。案ができたら同じスレッドに「案の本文だけ」のプレーンなメッセージ（blocks なし・mrkdwn 無効）を別に出し、作り直しでは前の分を消して出し直す・見送りで消す（場所は `payload.chat_draft_msg`）。iMessage は名簿 `comm_parties.chat_ids.phones` に番号があれば「iMessageで開く」ボタン → 署名つき `/api/g/sms/{id}`（`ma:{id}:sms`）→ `sms:番号&body=案` でメッセージ app を本文入りで開く。送信は本人。番号は Slack に出さない |
| 2026-11-27 | 見送り・Todoist・後回しをパートナー別に引けるように（松野さん了承・大佐 件127）。判断ログ（owner_decisions）に送り手の識別子 `payload.partner_key`（送信元アドレス、無ければパートナー名）を足す（migration `20261127_owner_decisions_partner_key.sql`・過去分は埋めない）。Todoist 登録直後のカードにも任意の理由タグ（調べてから返信／期限がある／人に確認してから／今は手が回らない）を出し、押したものだけ `reason_tags` に残す（理由は AI で補作しない）。Dashboard `/mail/partners`（ログイン必須）でパートナー別に絞り込み。`5.やり取り.md` は変えない |
| 2026-11-15 | スター起票を 116 の入口（工程03）として正式に位置づけ（松野さん決定）。変更直後の1週間（〜11/22）は毎回の結果を #report に🟢で出す（`JARVIS_MAIL_ACTION_GREEN_UNTIL`） |
| 2026-11-15 | 作業フロー v2（618 形式・20工程）を松野さん了承。判断 A＝スター起票の報告は #report に1通（予定タスクの指示を書換済）、B＝スター付き・Todoist済は116に出さない、C＝ルール帳を読めない回は続行＋「ルール未適用」の印・#ops・判断ログ。B・C は [TASK.md](./TASK.md) のとおり実装（PR #426・マージ待ち）。116 のボタン入口は残す。停止: `JARVIS_MAIL_ACTION_STAR_CHECK=0` |
| 2026-11-15 | 役割の境界を明記: スター付きメール（人が選んだもの）の起票はスケジュールタスク「スター付きメール→Todoist起票」の担当、116 は AI が選んだものだけ |
| 2026-11-11 | Chatwork カードの先頭に「Chatworkで返信」URL ボタン（連絡先一覧.yaml の folder＋ルーム名で `#!rid` を引く。決まらなければ Chatwork トップ）。送信はアプリで本人、ここでは開くだけ。受け口は `action_id=mail_action_open_app` を 200 で素通し（Slack FB 11/10） |
| 2026-11-07 | 昼 GHA に `SLACK_SIGNING_SECRET` を渡す（従来は未設定で URL ボタンに落ち、リンク先で再度押す二度手間）。以後アプリ内ボタンで即完了・カード置換 |
| 2026-10-23 | 同一内容の多重投稿防止: gmail_id / 件名キー dedupe、digest を sync_meta 共有、健全性 #ops 6h クールダウン |
| 2026-10-20 | 本線ダイジェスト＝短索引、カードはスレ（Bot）。下書き全文をSlackから外す。見るストレス低減 |
| 2026-10-20 | Bot/Signing 無しは URL ボタン自動フォールバック。Dashboard ログイン後に `/mail/{id}` へ復帰 |
| 2026-10-20 | スコア上位5・ダイジェスト＋抽出要約（Plan A）。本文全文は Dashboard。Slack出した件はGmail既読。見送りでカード削除。ダイジェストは残 pending で更新／残0で削除 |
| 2026-10-19 | 新設（設計中）。T1〜T5 確定。硬化（連続見送り・unmute CLI・Todoist GenMail型） |

## 続く赤の決まり（2026-12-19）

116 の赤は「パートナー・人のメールが平日3日以上止まっている」（`scripts/jarvis_mail_ops_signal.py`）。続く赤は次の決まりで扱う。

1. **更新周期の内は正常**: 平日3日に届かない要対応は赤にしない。周期を過ぎた時だけ赤。
2. **見張りの判定ずれは赤にしない**: 自動返信・一斉配信・他の係の持ち物（業者返信 `re-vendor-*` は 516）が赤に入っていたら、赤として追わず、判定を出した係（116）が基準を直す。
3. **赤には担当・次の手・期限**: 担当＝116、次の手＝返信／見送り／Todoist のどれを誰が決めるか、期限＝日付で書く。
4. **同じ赤は1つに寄せる**: 同じメールの赤は、今あるアイテム1つに寄せる（新しいアイテムを増やさない）。
5. **松野さんの判断待ちが3日を超えたら黄**: 赤から黄に下げ、アイテムで1回だけ聞く。締切が近い物だけ赤のまま。
6. **一覧は KPI が集める**: 続く赤の一覧は KPI `/kpi/red` が自動で集める（[`77_`](../../77_続いている赤_KPI_20261218.md)）。手で書かない。上げる線は赤が出てから6日。

数え方への反映（2026-12-23・`scripts/jarvis_mail_ops_signal.py`）: ② 511 の問合せ催促の下書き（`inquiry-reminder-*`・こちらから出す1通の了承待ち）は赤に入れず「参考」の行に数だけ出す。⑤ カードで松野さんに出した日（`payload.slack_ma_posted_at`）か「待つ」にした日（`payload.loopware_hesitated_at`）から3日を超えた物は黄にし、「参考」の行と週次に数を出す（日数は `JARVIS_MAIL_OPS_OWNER_WAIT_DAYS`）。締切が近い物を赤のまま残す見分けは、締切のデータが無いので未実装。あわせて Supabase から `payload` を取るようにした（それまで取っておらず、payload での業者返信・自動返信の見分けが本番で効いていなかった）。

業者返信の見分けに業者台帳を足した（2026-12-24）: 差出人がアドレスだけで 516 の取込を通らず一般メールで入った返信も、業者台帳（Supabase 正本・`re`・`mgmt`）のアドレスか会社ドメイン（フリーメールはアドレスの一致だけ）に当たり、台帳の「最後に声をかけた日」（`contacted_at`・`precheck_sent_at`）から60日の内に届いた `kind=mail` なら 516 の持ち物として赤から外す（日数は `JARVIS_MAIL_OPS_VENDOR_REPLY_DAYS`）。パートナーと流し読みは外さない。台帳が読めない時は従来どおり id・payload だけで見分ける（赤を隠さない側に倒す）。

判断待ちの日数と受け渡しメール（2026-12-25）: カードを出し直すと `payload.slack_ma_posted_at` が上書きされ、判断待ちの日数が0に戻って赤に戻っていた。`jarvis_mail_action_slack_post.py` が初めて出した日を `slack_ma_first_posted_at` に残し、判定はその古い方から数える（12/25 より前に出し直された物は初めての日が残っていないので、次の出し直しから効く）。件名が `[Grok調査]` で始まるエージェント間の受け渡しは、パートナーのフォルダに入っていても人のメールにしない（通知に数える）。

お礼・了承だけ／ファイルだけのチャットと、AIナビの承認依頼（2026-12-31）:
- **お礼・了承だけ**（「承知しました！ありがとうございます！」「大丈夫ですよ」など）の相手の発言は、要返信の候補にしない。質問・依頼・予定の相談・数字・知らせが混じる物は残す（迷ったら残す）。見分けは `scripts/jarvis_chat_ack.py`（AI なし）。直前（前日まで）に続けて送られた相手の発言に質問・依頼があれば、そちらを候補にする。
- **ファイル・画像だけ**の発言は候補に残すが、赤に入れず「参考」の行の通知の数に入れる。既に入っている古い行も同じ数え方。
- **「【…AIナビ】新規登録の承認をお願いします」の自動通知**は取り込まず、既にある行は通知に数える。人が返信した `Re:` は残す。承認の仕事は 002 神大家AI推進が持つ: 支払い済みに合う人は毎時の取り込みで自動承認し、自動で片付かない分（番号の重複・シートになし・番号かメールが空・スイッチ外）は `scripts/kamiooya_application_runner.py` が Orca の中で 002 へ渡す（増えた時と、残ったまま3日ごと）。
- 30日を超えた物を一律に赤から外す案は採らない。

赤が閉じない・聞かないまま残るのを直した（2026-12-31・KPI アイテム589）:
- **🟢 の戻り**: 止まりも判断待ち（黄）も0件に戻り、KPI の「続いている赤」に 116 が開いている時だけ、同じ見出しで 🟢 を1回 #ops に出す（`jarvis_night_triage_ops_report.py`）。それまで 🟢 を出さず、0件に戻った日があっても赤が続いた扱いになっていた。判断待ちが残る間・Supabase を読めない時・queue が古い時は出さない。
- **了承だけの返信メール**: 引用と短い署名を外して、お礼・了承だけなら通知に数える（`jarvis_chat_ack.is_mail_ack_only`）。日時は、こちらが引用の中で書いた日時と同じ時だけ復唱とみなす。引用の無いメール・電話や URL 入りの署名・質問や依頼が混じる物は要対応のまま（迷ったら残す）。
- **未提示の拾い出し**: カードに一度も出していない古い物を足す枠（20件）を、要対応として数える物だけで埋める（`pick_unshown_backlog`）。業者返信と自動通知が枠を埋め、人の要対応が一度もカードに出ていなかった。

読むだけの回答と、募集の了承メール（2027-01-01・大佐の了承）。見分けは `scripts/jarvis_chat_ack.py`、どちらも通知に数える:
- **運営事務局の回答**: 書き出しが「運営事務局です」で「＞質問 →回答」の形の助言だけのメール（`is_office_answer_only`）。逆質問・依頼・資料の求め・日程の相談が混じる物と、本文が途中で切れている物は要対応のまま。
- **「この内容で募集させていただきます」の了承**: 受けた中身を自分で書いているので、引用が無くても了承とみなす（`is_mail_ack_only`）。罫線で始まり連絡先が続く署名は外して見る。質問・依頼が混じる物は要対応のまま。

### メール要対応の持ち分（2026-12-26 まで）

12/18 朝に38件あった続く赤を、12/26（金）までに0にする。順は 読む→分ける→出す。各件を実ログ・Gmail・パートナーのやり取り記録で見て「返信済み／不要そう／要判断」に分け、仕分け表は公開リポの外（`~/.jarvis_state/116/`）に置く。自動で閉じてよいのは「すでに返信済みで記録上明らか」な物だけで、判断デスクの「返信済みにする」と同じ書き込み（`source=agent_116_replied_check`）で閉じる。松野さんがボタンで決めた物は触らない。要判断は1日5件までを `#consult` のカード（返信する／見送り／Todoist追加）で出す。返信の下書きは作ってよいが、送信は松野さんが1通ずつ了承する。

## 取込の上限と no-reply 例外（2026-11-28 松野さん決定）

- 取得上限は `scripts/jarvis_night_triage_general.py` の `DEFAULT_MAX_THREADS`（200。環境変数 `GENERAL_MAX_THREADS` で上書き可）。pageToken で上限まで取る。
- クエリに `is:unread` を足して母数を未読に絞る（既読は対応済み）。`UNREAD_ONLY = False` か環境変数 `GENERAL_UNREAD_ONLY=0` で従来クエリへ戻せる。
- 先に `format=metadata`（差出人・件名のみ）で自分発信・パートナー・NOISE・購入語を判定し、通ったものだけ full 取得する。
- no-reply 系でも、件名に強い要対応語（未済・エラー・期限・提出・再認証・残高不足・引落・督促・ご対応のお願い など）があれば kind=mail で残す。販促語・配信停止語・「新規登録」を含むものは従来どおり捨てる。
- 取込の最後に1行ログ（候補・取得・上限打ち切り・NOISE除外・no-reply例外）を標準出力へ出す。件名・差出人は出さない。

## 人に渡す時に変える所

書き方の手本: [`docs/人に渡せる作り_書き方の手本_20261212.md`](../../../人に渡せる作り_書き方の手本_20261212.md)。値はここに書かない（本物は `.env.jarvis_private`・GHA Secret）。変数の名前は [`config/personal.example.env`](../../../../config/personal.example.env) の「100室」の段。

- 変数 `JARVIS_M19M_ADDRESS`・`JARVIS_M19M_PEOPLE_DOMAINS` … 相手の自分用 Gmail のアドレスと、人として扱うドメイン（`scripts/jarvis_mail_account.py`）
- 変数 `GMAIL_ADMIN_TOKEN_PATH` … 相手の管理者 Gmail の OAuth トークンの置き場（下の「定数」参照）
- 変数 `YORITOORI_BASE_PATH`・`PARTNER_CONTACTS_PRIVATE_JSON` … パートナー相談フォルダと、パートナーの私的な連絡先（`scripts/jarvis_night_triage.py`）
- 変数 `JARVIS_DASHBOARD_URL` … カードのボタンが開く相手のダッシュボード
- 変数 `SLACK_CONSULT_CHANNEL_ID` … 相手の `#consult`（カードの本線）
- ボタンの署名鍵 `MAIL_ACTION_TOKEN`（または `PROPERTY_GATE_ACTION_TOKEN`）… GHA とダッシュボード（Vercel）で同じ値にする。値は Secret
- Gmail の受信箱 … 受信箱ごとの OAuth トークンで読む。相手の箱の数と名前に合わせる（箱の対応は `scripts/jarvis_mail_account.py`）
- 時刻 … 昼 12:30 平日（`jarvis-mail-action-noon.yml` の cron）、取込 05:00（`install_night_triage_launchd.sh`）、朝は Mac を開いた時（`install_triage_morning_open_launchd.sh`）
- 調整のつまみ（任意）… `JARVIS_MAIL_ACTION_LIMIT`・`JARVIS_MAIL_ACTION_MUTE_THRESHOLD`・`GENERAL_MAX_THREADS`・`GENERAL_UNREAD_ONLY`・`JARVIS_MAIL_ACTION_STAR_CHECK` ほか `JARVIS_MAIL_ACTION_*`
- 変数 `JARVIS_IMESSAGE_SEND_TEST_TO` … iMessage 送信係の自分宛てテストの宛先（読めない値なら送らずに止まる）。待ち時間・置き場は `config/jarvis_imessage_send_worker.example.env`、確かめ方は `scripts/jarvis_imessage_send_worker.py --check-config`
- Slack・Todoist の出口 … 相手のワークスペースの Bot・Webhook・Todoist（`SLACK_BOT_TOKEN`・`SLACK_SIGNING_SECRET`・`SLACK_WEBHOOK_AI_TEAM_CONSULT`／`_REPORT`・`TODOIST_API_TOKEN`）。値は Secret
- スター起票（工程03）… Claude 予定タスク「スター付きメール→Todoist起票」は作った人のアカウントにある。相手は自分のアカウントで作り直し、Gmail ラベル `Todoist済`・Todoist ラベル `スター起票` を用意する
- 設定 `config/mail_action_dio.yaml` … ［ディオに依頼］の渡す先のボット名・呼び名・見分ける言葉・係が動く時間・案を出すチャンネル・既定の差出人（【差し替え】の印の所）。呼び名は `apps/jarvis-dashboard/lib/maDioRequest.ts` の `DIO_NICKNAME` も揃える。launchd のラベルは `launchd/install_mail_action_dio_launchd.sh` の `LABEL`
- まだ変数になっていない所（渡す前に変数へ出すのが残り）:
  - Gmail トークンの既定ファイル名（アカウント別の対応表）… `scripts/jarvis_mail_action_slack_post.py` の先頭の表・`scripts/jarvis_night_triage_general.py` の既定
  - パートナー相談フォルダの Mac 上の既定 … `Path.home()` 以下の CloudStorage フォルダ名が固定（`scripts/jarvis_night_triage.py`・`scripts/jarvis_night_triage_general.py`）
  - Python の場所・launchd のラベル名 … 111 と同じ（`~/selenium_env/venv/bin/python` 既定・各 install スクリプトの `LABEL`）
  - iMessage 送信アプリ … 既定 `~/Applications/JarvisiMessageSender.app`（変数 `JARVIS_IMESSAGE_SENDER_APP` で変えられる）。bundle id は `launchd/build_imessage_sender_app.sh` に固定（作った人の名前が入る）
- 未確認: ダッシュボード（Vercel）側に要る環境変数の全部（`MAIL_ACTION_TOKEN` は `apps/jarvis-dashboard/lib/mailActionSlackAction.ts` で確認済み。Slack・Todoist・Supabase の変数名は未確認）／スター起票の予定タスクがどの Gmail 箱を見ているか

## 入れる物の一覧

- Python 3.11（GHA）／Mac は `~/selenium_env/venv` の Python。足す物: `google-api-python-client`・`google-auth-httplib2`・`google-auth-oauthlib`・`supabase`・`pyyaml`・`requests`
- Google の認可: 管理者 Gmail の OAuth（GHA は Secret `GMAIL_CREDENTIALS_B64`・`GMAIL_ADMIN_TOKEN_B64`。中身の型は書かない）
- Supabase（Secret `JARVIS_SUPABASE_URL`・`JARVIS_SUPABASE_SERVICE_ROLE_KEY`）と表: `triage_items`・`owner_decisions`・`chat_send_jobs`（`apps/jarvis-dashboard/supabase/migrations/` の該当分）
- Slack アプリ（Bot・Signing Secret・Interactivity の受け口は Jarvis Dashboard）と Todoist の API トークン
- GHA の定時: `.github/workflows/jarvis-mail-action-noon.yml`（平日 12:30 JST）・`jarvis-mail-action-unseen.yml`（平日 21:00 JST）・`jarvis-dashboard-gmail-triage.yml`（05:00＋日中便）
- launchd（Mac）: 朝バンドル（`jarvis_morning_mac_refresh`）・`launchd/install_night_triage_launchd.sh`・`launchd/install_imessage_send_worker_launchd.sh`（iMessage を送る時だけ。「メッセージ」の自動操作の許可が要る）
- GHA は二重実行の見張り `_kick-guard.yml` も使う
- Mac の Python 環境: Gmail は `215_kamiooya/C1_cursor/1b_Cursorマニュアル/requirements_gmail.txt`。他は未確認（`--dry-run` で不足を見る）
- 朝バンドルの launchd: `launchd/install_triage_morning_open_launchd.sh`（ログイン時＋120秒おき。T1・T5）
- iMessage 送信アプリ: `launchd/build_imessage_sender_app.sh` で `~/Applications/JarvisiMessageSender.app` を作り、「オートメーション › メッセージ」の許可を付ける（作り直すと付け直し）
- ダッシュボード: `apps/jarvis-dashboard` を Vercel に置き、Slack アプリの Interactivity の Request URL を相手の URL に向ける
- Claude 予定タスク「スター付きメール→Todoist起票」（平日 8:38）を相手の Claude アカウントで作る
- Orca「111 夜のまとめ」21:10 の precheck（`scripts/jarvis_night_precheck_114_116.py`）。Orca が無い環境での代わりは未確認
- ［ディオに依頼］を使う時だけ: Orca と渡す先のボット、`launchd/install_mail_action_dio_launchd.sh`（5分ごと・8〜21時だけ）。Mac に `SLACK_BOT_TOKEN` と estate／m19m の Gmail token が要る
- 停止スイッチ: `JARVIS_MAIL_ACTION_SLACK_DISABLE=1`・`JARVIS_IMESSAGE_SEND=0`・`JARVIS_MAIL_ACTION_DIO=0`
