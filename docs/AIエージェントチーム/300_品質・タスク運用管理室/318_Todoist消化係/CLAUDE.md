# Todoist消化係（318・仮）

> **2026-12-05 313 を統合（松野さん決定）**: 毎朝10:30 の runner が 318 の処理の後に 313 閉じ漏れ検知（毎朝・提案だけ）と 313 週の整理（金曜だけ・313 の既存ルールのまま）を回す。313 分だけ止める時は `TODOIST_318_SKIP_313=1`。313 の launchd 2本は外した。金曜の回が失敗・取り逃しになった時は次の朝にやり直す。318 の停止スイッチは 313 分も止める（314・2026-12-05）。

> **2026-12-09 答え待ちの番号選択 DM（アイテム380）**: 毎朝、② の答え待ちを古い順に1件（12/23〜。件数は設定の per_day）、松野さんへ Slack DM（Apple Watch で番号返信）。1件1通・題と「関係」・選択肢 `1 済み/閉じる 2 残す 3 やめる`。DM の前に 313 週の整理の A に当たる済みは先に閉じて報告で知らせる。DM に出した物は /313/bulk・翌日の DM に出さず、7日答えが無ければ保留。答えは owner_decisions → 済み・やめるは GHA reflect が完了（削除しない）、Todoist に【318】コメント。部品 `scripts/jarvis_todoist_318_watch_ask.py`、個別設定（宛先・件数・トークンの環境変数・アイテム番号）は `config/todoist_318_watch_ask.yaml` の【差し替え】だけ。あわせて答えの読み戻し漏れ（期限の無い件は答えても待ちのまま）を毎回直す。**送るのはラス隊長自身の Slack アプリ**（`transport: orca_bot`・12/9 乗せ替え）: 318 は問いを `watch_outbox.json` に置くだけ、ラス隊長の Orca 定時が `scripts/jarvis_todoist_318_watch_send.py send`（`orca slack post`）で送り、ボタンの答えは表 `watch_ask_picks`（bot=318）→ 翌朝の 318 が取り込む。im 権限は不要（`slack_api` に戻す時だけ要る）。数字と経緯は PROGRESS.md の先頭。

> **2027-01-03 週1回のまとめに変更（松野さん決定・アイテム380）**: 毎日の DM をやめ、月曜の朝の回で「同時3件」の答え待ちを古い順に最大8件選ぶ。ラス隊長の定時が `#consult` に1通で送り、番号で聞く（`cadence: weekly`・`weekly` の設定）。返事はスレッドに「1-残す 2-済み」。枠の決まり `auto_close: false` の間は、済み・やめるでも閉じずに【完了確認待ち】を書く。一度聞いた物は次のまとめにも /313/bulk にも出さない。保留は7日。上と下の DM の説明は `cadence: daily` の時の動き。

> **2026-12-17 番号返信に戻す**: 318 の DM は承認リンクを載せず、`→ 番号か言葉で返信（音声でOK）` と問いID（wa-…）を残す。`watch_send.py replies`／`answer` → `watch_ask_picks` の取り込みは継続。作成済みの未送信カードも送信時にリンクを外す。署名鍵は不要。共通 watch_ask 部品と他ボットは変更しない。

> **2026-12-29 「同時3件」の枠の中だけで動く（大佐決定・アイテム759）**: Todoist の取り回しは寿限無に一任。ラベル `同時3件` を付け外しするのは寿限無だけ（318 は読むだけ）。この決定より前の下の記述（「全件から拾う」「先に閉じる」「A を閉じる」）は、ここが上書きする。
> - 枠の中の未完了タスクだけ: ① 拾う（候補・古い物の拾い・①の材料）② 【318】コメント ③ DM で聞く（送る直前にも枠を確かめる）④ 今週の9件への受け渡しと /313/bulk の一覧 ⑤ 金曜の片付け。判定は `jarvis_todoist_318_slot.in_slot` の1つ。
> - **枠の中は毎朝すべて見る（2026-12-29・アイテム763）**: 本人か未割当の物は、期日（先・なし）・追加日（30日以内）・件数の上限（15件・`todoist_318_pick.yaml` の `old_*_per_day`）に関係なく候補に入れる。古い物の拾いと30日ごとの分類し直しは、枠が効いている間はしない。**見ると、作業する・聞く・コメントするは別**: 前回から変化なし・本人の答え待ち・待ち期間中（`recheck_on`）の物は、①の作業・問い・コメントを重ねない。済み検出は見た件にも7日ごとに当てる。報告は「枠N件・見たM件（見ていない: 担当が他の人・時間/コメント上限・コメントが読めず保留）」。担当が他の人の物は見ない。`enabled: false` で元の候補の条件（今日まで・締切3日以内＋古い物の拾い・15件）に戻る。
> - 枠の外の物は `history.json` を消さない。枠に入ったら続きから扱う。松野さんが答えた物の取り込みは枠の外でも今までどおり。
> - ラベルが1件も無ければ「枠0件」で正常終了（全件には戻さない）。Todoist の読取失敗は今までどおり失敗。`退避_20261229` は `同時3件` が無ければ対象外。
> - 枠の外で締切（deadline）が3日以内・超過の物と、繰り返しで次の期日が3日以内の物は、触らずに寿限無へ1日1通で知らせる（同じ締切は1回・繰り返しは7日に1回・0件は送らない）。318 は `slot_notice.json` を置くだけで、送るのは `jarvis_todoist_318_watch_send.py send`。
> - 根拠による自動の close はしない。「【完了確認待ち】」＋根拠のコメントを1回書き、閉じるのは寿限無。松野さん本人の「済み／やめる」は今までどおり反映し、閉じる前に `【完了】本人回答（済み|やめる）・日時 JST・参照 …` を1行書く（書けなければ閉じずに次の回）。
> - 設定は `config/todoist_318_slot.yaml` の【差し替え】だけ。`enabled: false` で枠の絞り込みを戻せる（退避ラベルは除いたまま）。壊れた設定では動かさず失敗にする。

> **2026-12-30 同じことを重ねて聞かない（大佐決定）**: DM で聞く前は、候補を選ぶ時と `watch_send.py send` が送る直前の両方で同じ確認を通す。部品は `scripts/jarvis_todoist_318_ask_once.py`、設定は `config/todoist_318_slot.yaml` の `ask_once`（【差し替え】）。上の DM の記述より、これが優先。
> - **ほかの担当の【質問予定】が生きていれば聞かない**。「【質問予定】」「【YYYY/MM/DD 質問予定】」の両方を拾う。生きている＝後に本人の答え（`【完了】本人回答`・`【本人回答】`・`【318】本人の答え`）が無く、付いてから7日以内（`question_plan_days`）。コメントが読めない時は聞かずに次の回。
> - **318 が聞く時は、先に `【318】【質問予定】…問いID` をコメントしてから DM**。書けなければ送らない。自分の生きた予定があれば重ねない（送り直しの回も同じ）。
> - **質問台帳（[`80_`](../../80_質問の予約照会台帳_20261226.md)）**: タスクのコメントに `質問台帳の鍵: テーマ/対象/型` がある時だけ照会する（318 は鍵を推し量らない。担当・送信権は取らない）。聞いてよい＝聞く／待つ・一覧に無い鍵＝聞かない／前の答えを使う＝聞かずに `【318】台帳の前の答え…` を1回コメント（閉じない）。台帳は試しの段階（`live: false`）なので、鍵が無い・読めない時は【質問予定】の確認だけで進み、件数を報告に出す。
> - **本人の答えはタスクに1行**: 済み・やめるは今までどおり `【完了】本人回答…`。残すは `【本人回答】（残す）・日時 JST・参照 …`、番号にならない言葉の返事は `【本人回答】（言葉の返事: …）・…`。言葉の返事は `replies` が控え、翌朝の 318 が書く（その前に番号が来れば番号が先）。書けなければ次の回に書き直す。317・318 の変化の判定は人のコメントに数えない。「済みらしい」の判定では本人の答えとして数える（後に付いていれば付けない）。
> - 聞かなかった件数と理由は #ai-hub の報告の DM の行に出る。送る直前に聞かなかった分は翌朝の報告に「前回の送る直前に…」で出る。

**作業を始めたら、まず [`PROGRESS.md`](./PROGRESS.md) を読む**（どの Phase まで出来ているか・持ち越しがここにある）。

Todoist の未完了タスクを優先順に拾い、前回から変わっていない件は飛ばし、①AIのみ／②松野さんの判断／③本人操作に仕分ける。
② は `/313/bulk` で判断してもらい（本人回答は翌回に読み戻して再判定）、③ は 312「今週の9件」へ渡す（Phase 2・**載せる／送るはフラグを付けた時だけ**）。
Phase 3 準備として【318】コメント（`--write-comments`）と 10:30 の定時（313 0.5 との排他）を用意し、**2026-11-23 に 10:30 の枠を 313 から 318 へ移管済み**（松野さん了承。launchd 登録・担当 318・フラグ `--publish --send-slack --write-comments --execute-auto`。313 予定タスクは 2・3 段目に差し替え）。
① の自律実行（ノード2-1・2-2）は `--execute-auto` の時だけ。範囲は調査・資料確認・文面下書きまでで、成果物は内部（`work/`）に保存する。
**有効にするかは松野さんが決める**（[`PROGRESS.md`](./PROGRESS.md) の先頭の表）。

- 状態: **運用確認**（2026-12-21 松野さん了承で 設計中→運用確認・owner_decisions 2936。運用への昇格も松野さんの了承後）
- 設計の正本: FlowForge `FLOWFORGE_318_FLOW_URL`（承認済み 15 ノード・11 接続）。各ノードの説明文が仕様。読み方は [`flow.md`](./flow.md)
- 仕様を変えたい時は独断で変えない。300 ラス隊長に相談する
- 実装: `scripts/jarvis_todoist_318_triage.py`（本体）・`scripts/jarvis_todoist_318_handoff.py`（Phase 2 の部品）・`scripts/jarvis_todoist_318_comment.py`（【318】コメント）・`scripts/jarvis_todoist_morning_slot.py`（朝枠の排他）／基準: `config/todoist_318_criteria.yaml`／テスト: `scripts/tests/test_todoist_318_triage.py`・`test_todoist_318_phase2.py`・`test_todoist_318_phase3.py`
- 10:30 の移管: [`移管手順_10時30分.md`](./移管手順_10時30分.md)（止める順番・戻し方。launchd は 2026-11-23 登録済み）
- 関係: 起票は [312](../312_Todoist起票整理係/CLAUDE.md)、済み・やめるの週の整理（金曜）は [313](../313_完了候補確認係/CLAUDE.md)、コメント起動は [317](../317_コメント起動係/CLAUDE.md)
- 判断待ちの #consult は件数1行＋判定行（2026-12-23）: 正常な答え待ちは🟡、実際の締切（deadline）が近い・超過した件だけ🔴（[77_](../../77_続いている赤_KPI_20261218.md)）。予定日（due）や滞留日数では赤にしない。締切の近さは `config/todoist_318_notifications.yaml` の `deadline_soon_days`（【差し替え】・既定3日）。取得・送信失敗などの既存の障害通知は維持。

## 人に渡す時に変える所

- 設定名の見本は [`config/personal.example.env`](../../../../config/personal.example.env)。実値・認証情報は相手の非公開 `.env.jarvis_private` に置き、公開資料へ写さない。
- 以下の実行例は、非公開 env を先に読み込んだシェルで使う。`JARVIS_REPO_DIR` は作業リポの絶対パス、`JARVIS_PYTHON_MAC` は依存を入れた Python の絶対パス、`JARVIS_STATE_DIR` は運用リポの `.jarvis_state` の絶対パスにする。これらは資料のコマンド用で、既存 runner の読込先を変える設定ではない。
- 自動生成の `flow-source` ブロックは現行環境への案内。配布先の案内は生成元で再生成する。手書き部分の `FLOWFORGE_318_FLOW_URL` は移行期間の参照先だけで、フロー編集や新規作成の権限を与えない。名前だけの呼び名は今回の対象外。

- `JARVIS_DASHBOARD_URL`・`FLOWFORGE_318_FLOW_URL` … 相手のダッシュボードと移行期間の参考フロー。
- `SLACK_OWNER_USER_ID` … 相手の DM 宛先。`config/todoist_318_watch_ask.yaml` の `dm_user` へ相手の値を設定する。この YAML は環境変数を自動展開しないため `${...}` をそのまま書かない（値入り設定は非公開で管理）。
- 同 YAML の【差し替え】（送信役・経路・アイテム番号・件数・滞留上限）と `config/todoist_318_criteria.yaml` の採用済み基準を相手の運用へ合わせる。`SLACK_CHANNEL_CONSULT`・`SLACK_CHANNEL_AI_HUB`・`SLACK_CHANNEL_OPS` は見本の変数名で、既存 Webhook の宛先も別途照合する。
- `JARVIS_STATE_DIR` は318・313で同じ運用 state を参照するようにする。朝枠の担当・ロック、履歴・「残す」の記録を保護し、相手の私的データを公開・別人へ複製しない。

- **差し替えが要る変数・設定（スクリプトが実際に読むもの。「差し替え」＝相手の環境で必ず変える所）**:
  - 変数 `TODOIST_API_TOKEN_OWNER`（差し替え）… 相手の Todoist 本人権限トークン（分身トークンでは読まない）。値は Secret
  - 変数 `JARVIS_SUPABASE_URL`・`JARVIS_SUPABASE_SERVICE_ROLE_KEY`（差し替え）… 相手の共有 DB（`owner_decisions`・`sync_meta` の `todoist_318_bulk_queue`・`todoist_318_weekly_handoff`・`watch_ask_picks`）
  - 変数 `SLACK_WEBHOOK_AI_TEAM_CONSULT`・`_REPORT`・`_OPS`（差し替え）… #consult 通知・#ai-hub／#report 報告・停止通知（#ops）の出口。値は Secret
  - 変数 `TODOIST_318_STOP`・`TODOIST_318_SKIP_313`・`TODOIST_318_RUN_FLAGS` … 停止スイッチ・313 分だけ止める・runner に渡す印（`--publish --send-slack --write-comments --execute-auto`）。相手が有効にするものを選ぶ
  - 設定 `config/todoist_318_watch_ask.yaml` の【差し替え】行: `enabled`・`transport`・`sender_bot`（送る Orca ボット名）・`bot_code`・`dm_user`（DM の宛先 Slack ID）・`token_env`・`per_day`・`max_pending`・`hold_after_days`・`item_no`・`agent_label`
  - 設定 `config/todoist_318_criteria.yaml` … 採用済み基準（②にする印・①の作業範囲 `work_scope`）。相手の判断で貯め直す（`decision_id` は松野さんの判断なので引き継がない）
  - 設定 `config/todoist_318_slot.yaml` の【差し替え】行: `enabled`・`slot_label`（枠のラベル名）・`retreat_label`（退避ラベル名）・`auto_close`・`notice.enabled`・`notice.to`（知らせを送る Slack スレッド）・`notice.mention`（宛先）・`notice.deadline_within_days`・`notice.recurring_within_days`・`notice.recurring_repeat_days`
  - 設定 `config/todoist_313_weekly.yaml` … 313 の週の整理の基準（保留語・ボット名の正規表現）。318 の runner が呼ぶ
  - 時刻 … 毎朝 10:30（`launchd/com.matsunoma.jarvis.todoist-318.plist.template`）。相手の生活時間で変える
  - 送り方 … `transport: orca_bot` は相手の Orca ボットの定時が要る。無ければ `slack_api`（`im:write`・`im:history` が要る）
  - まだ変数になっていない所（渡す前に変数へ出すのが残り）:
  - Python の場所 … `launchd/jarvis_todoist_318_runner.sh` の `PY="${HOME}/selenium_env/venv/bin/python"`
  - launchd のラベル名 … `com.matsunoma.jarvis.todoist-318`（`launchd/install_jarvis_todoist_318_launchd.sh`）
  - 状態の置き場 … `.jarvis_state/todoist_318/`（`STOP`・`bulk_queue.json`・`watch_outbox.json`・`work/`）。リポ直下に固定
  - Slack 表示名 … `300 ラス隊長`（`--username`）

## 入れる物の一覧

- Python 3.11 以上、PyYAML、リポの `scripts/`・`config/` と本フォルダ。①の AI 分類を使う時は定額の実行環境を用意する（追加の有料 AI API は使わない）。
- 本人用 Todoist 接続、Supabase（`JARVIS_SUPABASE_URL`・`JARVIS_SUPABASE_SERVICE_ROLE_KEY`）、判断ログ・`sync_meta`・`watch_ask_picks`、Nody（`apps/loopware`）と既存の本人選択反映 workflow。秘密は非公開 env／Secrets に置く。
- 済み検出用の Gmail 認可・Slack 読取・GitHub 読取。接続できない経路を「根拠なし」にしない。DM は送信役の Orca Bot と Slack 接続・返信取込を用意し、`slack_api` の時だけ YAML の `token_env` の認可を使う。
- `launchd/install_jarvis_todoist_318_launchd.sh`・`launchd/jarvis_todoist_318_runner.sh` と朝枠の排他。313の旧定時は止めたまま、[移管手順](./移管手順_10時30分.md)に沿って確認する。送信役の Orca 定時は replies → send の順とし、配布だけでは登録・送信しない。
- `--dry-run` で読取・停止・排他を確認した後、掲載・送信・コメント・①の実行フラグを相手本人が決める。318単独では Todoist を close しない。
- **種類別の入れる物（pip・gh・launchd・GHA・Secret）**:
  - Python 3.11 と `pyyaml`（Mac は `~/selenium_env/venv`）。標準ライブラリ中心。追加の有料 AI API は不要（① は実行中の Claude Code／Codex が作業する）
  - Todoist のトークン・Supabase の鍵・Slack の Webhook（上の「変える所」）
  - launchd（Mac）: `launchd/install_jarvis_todoist_318_launchd.sh`（毎朝 10:30。外す時は `uninstall_jarvis_todoist_318_launchd.sh`）
  - GHA: `todoist-cleanup-bulk.yml`（/313/bulk の材料と reflect）・`todoist-weekly-pick.yml`（③ の受け口）
  - Orca とボット（`orca slack post` で DM を送る。ラス隊長の定時が `jarvis_todoist_318_watch_send.py send`）
  - ループウェア（`apps/loopware`・Vercel の /313/bulk）と Supabase
  - gh（済み検出がマージ済み PR を読む）・Gmail／Slack の読み口（済み検出。読めなければ「読めなかった読み口」と出す）
  - pnpm・op は使わない

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/318](https://jarvis-dashboard-amber.vercel.app/agent-team/318)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- FlowForge は移行期間の参考・読むだけ: [flow_HMy15MUxWiSpw5QgAPYa_8e4](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_HMy15MUxWiSpw5QgAPYa_8e4)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

## 1. 役割

- **やること（Phase 1・いま動くもの）**
  - 開始チェック: 停止スイッチ・排他（ロックファイル）・313 との重なり・Todoist 接続・本人権限
  - 1-1 採用済み基準（`config/todoist_318_criteria.yaml` の `adopted`）と判断履歴（313 の「残す」記録・318 の履歴）を読む。読めなければ安全停止
  - 1-2 対象の抽出と並べ替え（今日まで＋締切が近い・担当が自分か未割当）。読取失敗は0件扱いにせず失敗終了
  - 1-3 前回から変化なしの除外（題・説明・期限・締切・優先度・ラベル・コメント・本人回答・親子の依存）
  - 1-4 3分類と根拠。**②は影響が大きい・お金・対外送信・削除・取り返せない・舵取りの印がある時だけ**。印が無い実務的で戻せる物は①（既定・`config/todoist_318_criteria.yaml` の `R1-DEFAULT-62`＝62_「聞く基準」・2026-11-27）。既定の基準が読めない時は従来どおり②。大規模は印だけ付けて既存タスクのまま
  - 内部ログ（`.jarvis_state/todoist_318/`・git 管理外）に分類根拠・採用基準・判断案・停止理由・次回再評価条件・処理日時と「報告案」を保存
- **やること（Phase 2・既定は案の保存まで）**
  - 本人回答の読み戻し: owner_decisions（surface=`todoist_313`・target_type=`todoist_task`。/313/bulk と旧 20:00 のボタン）の最新を毎回読む。読めなければ安全停止（`--owner-answers skip` を明示した時だけ読まない）
    - 回答だけが変わった件は「回答取込」として聞き直さない。再評価は「日を変える」→その日、「残す」→14日後、ほかの項目が後から変わった時
  - ② → `/313/bulk`: 回答待ちの ② を CleanupCard と同じ形で `sync_meta.todoist_318_bulk_queue` に置く（`--publish` の時だけ）。既存の `jarvis_todoist_cleanup_bulk.py`（GHA 30分ごと）が画面の材料に混ぜる。選んだ結果は既存どおり owner_decisions に残り、完了・削除・日を変えるは既存の reflect が反映する
  - ③ → 312「今週の9件」: `sync_meta.todoist_318_weekly_handoff`（`--publish` の時だけ）。週次ピックが候補に入れ、理由「318: 本人の操作が要る」を付ける（🤖 の件でも入る）
    - 週次側で判断の重さを付ける（2026-11-23）: ③（本人の操作）は「すぐ決まる」の手がかり、大規模（週次へ）は「じっくり」の手がかり（`config/todoist_weekly_weight.yaml`）。じっくりは週1件・火金の枠、すぐ決まるは月→水→金に前倒し
  - 通知・報告の案: `#consult`（新しく待ちに入った件の**件数1行だけ**・2026-12-21〜。答えは DM が主）と `#ai-hub`（終了報告）。`drafts/` に保存。**送るのは `--send-slack` の時だけ**。`#consult` は `--publish` で画面に載っていない時は送らない
  - 313 との分担（2026-11-24〜）: 318＝やり切る・判断を聞く、313＝金曜の「週の整理」（済みました・やめる提案）だけ。313 の毎晩 20:00 片付けは停止
  - 313 との二重質問の防止（同じタスクは片方だけ）: 313 の週の整理が /313/bulk に載せた件（`.jarvis_state/todoist_313_weekly.json` の `b_ids`・8日以内）と、旧 20:00 片付けが36時間以内に出した件は 318 が載せない。318 が載せた件（`bulk_queue.json` の published=true）は 313 の片付けが出さない。313 の状態が読めない時は ② を載せない（部分成功）
- **やること（Phase 3 準備・既定はオフ）**
  - 【318】コメント（`--write-comments` の本実行だけ）: 内部ログと判断履歴を保存できた後、変化があって分類し直した件だけに追記する
    - 中身: 先頭【318】＋処理状態（① 途中／② 要判断／③ 本人作業）・要約・成果物・残作業／必要な判断・末尾 `処理ID: <run_id>`。下書きは毎回 `runs/<run_id>.json` の `comment_draft`
    - 前回と同じ中身は書かない。投稿前に Todoist のコメントを読み、同じ処理ID・同じ中身があれば書かない（読めなければ書かない）
    - 送る前に「送信中」を判断履歴（`comment_318`）へ保存。応答不明は照合待ち → 次の回に処理ID を探してから（見つからなければ同じ処理ID で）再送。4xx は 3 回まで
    - 317 の除外（【318】を処理しない）を毎回確かめ、外れていたら書かない。1 回 25 件まで（`POST_CAP`）
  - 朝枠（10:30）の排他: `.jarvis_state/todoist_morning_owner.json`（無ければ担当 313）と朝枠ロック。`--trigger schedule` は担当が 318 の時だけ動き、313 の作業跡（`/tmp/t313_pending.json` 90 分以内）があれば始めない
  - `--execute-auto` が無い時、① は実行しない。`planned_action`（executed=false・やる予定の内容・上限）を内部ログに残す。AI 見直しの回答に `plan` を書けばそれを使う
- **やること（①自律実行・既定はオフ。`--execute-auto` の時だけ）**
  - 作業範囲は `config/todoist_318_criteria.yaml` の `work_scope`（decision_id 付き）: 調査・資料確認・文面下書き。読めなければ始めない
  - 回し方（追加の有料 AI API なし）: `run --execute-auto` → `work/packet.json`（材料）→ この実行の Claude Code が作業して `work/results.json` → `run --execute-auto --work-results …` で取り込み
  - 2-2 始める前: 停止スイッチ・時間上限（①の作業は60分・`WORK_MAX_MINUTES`）・1回15件なら着手しない／承認待ちは本人の回答まで再実行しない／承認が要る語は②・本人操作は③・大規模は週次へ
  - 2-2 取り込む直前: 範囲外の操作の申告・承認が要る操作の申告は②（成果物は取り込まない）、本人操作は③。内容が変わった・3日より古い・材料に無い結果は使わない。停止スイッチ・時間上限なら残りは材料に残す
  - 成果物は `work/<task_id>/<run_id>/`（＋`progress.json`）。進捗・残作業は判断履歴 `work_318`。Todoist は閉じない。コメントは取り込んだ回だけ（`--write-comments`）
- **やらないこと（Phase 1）**
  - Todoist への書き込み一切（完了・削除・期限変更は今後も作らない。コメントは Phase 3 準備で `--write-comments` の時だけ）
  - Slack 送信（#consult・#ai-hub とも「案」の保存だけ）、`/313/bulk` への登録
  - ① の自律実行（`--execute-auto` の時だけ。コード修正・テスト・PR 作成は将来）、他エージェントへの新規依頼
  - 定期起動の新規登録（10:30 の launchd は 2026-11-23 登録済み。GHA・cloud 予定タスクの追加はしない）。313 の 0.5 は止め、予定タスクを 318 の 2・3 段目に差し替え済み（戻し方は移管手順 §4）
  - 外部送信・削除・支払い・契約・マージ・デプロイ

## 2. 動き出す合図

- [x] 人が頼む（手動実行だけ。Phase 1）
- [ ] 時間（毎朝 10:30。**2026-11-23 登録済み**。雛形 `launchd/com.matsunoma.jarvis.todoist-318.plist.template`・取り決め `jarvis_todoist_morning_slot.py` は用意済み。移管の結果・戻し方は [`移管手順_10時30分.md`](./移管手順_10時30分.md)）

## 3. 実行権限

| 方法 | 使う？ | 内容 |
|---|---|---|
| 外部連携（API） | ○（読むだけ＋コメント追記） | Todoist API v1 を GET。`--write-comments` の時だけ POST /comments（【318】で始まるものだけ）。`TODOIST_API_TOKEN_OWNER`（本人権限）。分身トークンでは読まない |
| CLI | ○ | `scripts/jarvis_todoist_318_triage.py` |
| Slack | × | Phase 1 は送らない |
| 画面操作 | × | |

秘密は `.env.jarvis_private`。値を表示・記録しない。

## 4. 報告

- Phase 1 は **報告案を内部ログ（`runs/<run_id>.json` の `report_draft`）に置くだけ**。件数と ①②③ の内訳だけでタスク名は書かない
- Phase 2 以降の出口（フロー end ノード）: 既存の送信承認ルールで許された時だけ所定 Slack に1通。313 と二重に報告しない

## 5. 使い方（Mac）

```bash
cd "${JARVIS_REPO_DIR}" && set -a && source .env.jarvis_private && set +a
PY="${JARVIS_PYTHON_MAC}"
"$PY" scripts/jarvis_todoist_318_triage.py run --dry-run      # 履歴は更新しない（内部ログは残す）
"$PY" scripts/jarvis_todoist_318_triage.py run                # 履歴も更新（Todoist は読むだけ・載せない・送らない）
"$PY" scripts/jarvis_todoist_318_triage.py run --publish      # ②③を /313/bulk・週次へ載せる（Supabase sync_meta に書く。松野さん了承後）
"$PY" scripts/jarvis_todoist_318_triage.py run --publish --send-slack  # ＋#consult 通知・#ai-hub 報告（松野さん了承後）
"$PY" scripts/jarvis_todoist_318_triage.py run --write-comments   # ＋変化のあった件に【318】コメント（松野さん了承後）
"$PY" scripts/jarvis_todoist_318_triage.py run --execute-auto      # ①: 作業の材料を work/packet.json に出す（松野さん了承後）
"$PY" scripts/jarvis_todoist_318_triage.py run --execute-auto --work-results .jarvis_state/todoist_318/work/results.json  # ①: Claude Code の結果を取り込む
"$PY" scripts/jarvis_todoist_318_triage.py run --trigger schedule  # 定時用（朝枠の担当が 318 の時だけ動く。launchd の runner が使う）
"$PY" scripts/jarvis_todoist_morning_slot.py status            # 朝枠の担当・ロック・313 の作業跡
"$PY" scripts/jarvis_todoist_318_triage.py status             # ロック・停止スイッチ・直近の報告案
"$PY" scripts/jarvis_todoist_318_triage.py unlock --force     # 異常終了で残ったロックを外す（実行中でないと確かめてから）
touch .jarvis_state/todoist_318/STOP                         # 停止スイッチ（消すと解除）。環境変数 TODOIST_318_STOP=1 でも可
```

- 最大 90 分・処理 15 件（`MAX_MINUTES`／`MAX_TASKS`・引数で増やせない）。①の作業に新しく着手するのは 60 分まで（`WORK_MAX_MINUTES`）。コメントを読むのは 1 回 30 件まで（残りは繰越）
- 古い物の拾い（2026-12-23 アイテム590で直し）: 毎回、**期日（期限か締切）があり30日以上動きがない物を3件まで・動きが古い順**に拾う（期限が過ぎて毎日の候補に入っている物も対象。以前は候補を除いたため「期限が先」の物しか残らず0〜1件だった）。拾った物は「変化なし」で飛ばさず分類し直す（本人の「残す」回答の待ち期間中は従来どおり触らない・313 の「残す」も尊重）。一度拾った物は30日は拾い直さない（`last_old_pick`）。期限なしで作成から30日以上の物3件は従来どおり最後に見た日が古い順。件数・日数・間隔は **`config/todoist_318_pick.yaml` の1か所**（読めなければ既定値3・30・30。`load_pick_settings`）。上限15件には数えない。明日朝から期日つきの古い物は1日最大3件（約64件なら約21日で一巡）
- 済み検出（`scripts/jarvis_todoist_318_done.py`・既定オン・`--no-detect-done` で止める・読むだけ・追加のAI APIなし）: 今回見直した件・古い物の拾い・②で回答がなく止まっている物（7日ごと）に、Gmail（自分が送ったメール）・Slack ハブ（各ボットの報告）・GitHub（マージ済みPR）の根拠を探す。題の特徴語の半分以上（最低2つ）が完了の手がかりの近くにある時だけ「済みらしい」。待ちの一覧・318 自身の投稿は根拠にしない。根拠があれば【318】済みらしい コメント（根拠リンクつき・`--write-comments` の時だけ）と、大佐向けの一覧 `.jarvis_state/todoist_318/done_likely.md`／`.json`（題を含むので非公開）を出す。**318 は close しない**（Todoist の close は 62_ の了承事項）。閉じるのは大佐（000・水・土 8:30）で、一覧を見て明らかに終わった物だけ完了にして事後報告、迷う物は松野さん。読み口が使えなかった時は「根拠なし」にせず、報告に「読めなかった読み口」と出す
  - **根拠の条件（2026-12-30）**: 根拠は、タスクの作成日時より後で、人か他のボットの最後のコメントより後の物だけ（318 自身のコメントと 317 の受領の返しは数えない。日付が読めない根拠も数えない）。「夜の総まとめ」などの一覧や「相談です」の依頼は根拠にしない。カタカナ＋番号は1つの名前として数え、名前1つだけの一致では付けない。閉じる確認は寿限無。
  - **2つの印の違い**: 「【318】済みらしい」は題の語が一致しただけの手がかり（弱い。確かめてから閉じる）。「【完了確認待ち】」は 313 の基準で根拠が強い時だけ付く（PR・Issue のマージ／クローズや元タスクの完了がすべて済み・保留の語や後のコメントが無い）。どちらも 318 は閉じない。
  - 根拠の優先順（アイテム590）: **Orca のアイテムの done → GitHub PR のマージ → Slack → 送信メール**の順に最大3件。各根拠に「何に関係するか」の短い文（`relates`。例: `GitHub PR #N がマージ済み: 題`）を付け、【318】済みらしい コメント・`done_likely.md` に出す。Orca は `orca orchestration` の completed を読むだけ（`OrcaSource`）。使えなければ「使えなかった読み口」に残す
- 10:15–11:30 は 313 0.5 の時間帯なので止まる（重ならないと確かめた時だけ `--allow-313-window`）
- worktree から本番の state を読む時は `--state-dir "${JARVIS_STATE_DIR}"`

### AI 分類（この実行の Claude Code で見直す・追加の有料 API なし）

1. `run --dry-run --emit-packet` → `.jarvis_state/todoist_318/packet.json`（題・説明・直近コメント・ルールの結果。非公開の置き場だけ）
2. Claude Code が読んで `answers.json` を書く: `{task_id: {category: "1"|"2"|"3", reason: "…", snapshot_id: packet の値, large: bool}}`
3. `run --ai-answers .jarvis_state/todoist_318/answers.json`
- AI は ②③（実行しない側）へはいつでも動かせる。① にできるのは採用済み②基準に当たらない件だけ。内容が変わって snapshot_id が違う回答は使わない
- ログには `classified_by`（rule / ai(claude_code)）と `rule_category`（ルールの結果）を両方残す

## 6. 判定

| 結果 | いつ |
|---|---|
| success | 対象が「分類済み・変化なしスキップ・313 で残す済・繰越」のどれかに到達し、内部ログを保存できた（0件・上限で繰越も成功） |
| partial | 一部のコメントが読めず保留にした等、未解決のエラーが残った |
| failed | 読取不可・権限不足・排他異常・基準/履歴が読めない・内部ログの保存失敗 |
| stopped | 停止スイッチによる正常停止（別記） |

終了コード: success/stopped=0、partial=1、failed=2。

## 6b. 試運転と流れ図の実物照合（2026-12-21・アイテム520 社員の具体化）

318 は **2026-11-23 から毎朝 10:30 に本番で動いている**（launchd・4フラグ）。社員の具体化では作り直さず、既存の `run --dry-run` を試運転として使い、流れ図 `flow.json` を実装・実ログに合わせて埋めた（新しい実行コード・定時・送信は足していない）。

```bash
cd "${JARVIS_REPO_DIR}" && set -a && source .env.jarvis_private && set +a
S=/tmp/318_trial_state && mkdir -p $S && cp -R .jarvis_state/todoist_318 .jarvis_state/todoist_313_*.json .jarvis_state/todoist_morning_owner.json .jarvis_state/agent_run_locks.json $S/
"${JARVIS_PYTHON_MAC}" scripts/jarvis_todoist_318_triage.py --state-dir $S run --dry-run   # 試運転（本番の state・Todoist・Slack・Supabase に書かない）
python3 -m unittest scripts/tests/test_todoist_318_flow.py                                 # 流れ図と実装の食い違い検査
```

- 試運転で確かめること: run の `mode=dry`・`writes` が todoist／slack／supabase とも 0・`flags` が全部 false・本番の `history.json` が変わらない。DM・#ai-hub は `drafts/` の案だけ。
- 流れ図: n01〜n12 は FlowForge の番号のまま実物で埋めた。実装済みで図に無かった n13 答え待ちDM・n14 済み検出・n15 30日動きなし一覧は**仮置き**、n16 313 定時分は 12/5 決定済み。決まっている事は `decided`（D1〜D4）、本人に聞く事は `unconfirmed`（U1〜U3・U6・U7）。
- 2026-12-21 の松野さんの答えで U2・U3・U6・U7 は決まった（§6c）。運用への昇格は `employee_buildout.py mark --id 318 --stage operational`（本人了承後）。

## 6c. 松野さんの答え（2026-12-21・#ai-hub「8番〜11番はAでいいです。」・owner_decisions 2936〜2939）

| 問い | 答え | 反映 |
|---|---|---|
| U2 段階 | A 運用確認へ | registry・状態マーカー・状態ボード・チーム索引・ダッシュ（agentTeam.json） |
| U3 ② の知らせ方 | A DM が主・#consult は件数1行 | `jarvis_todoist_318_handoff.consult_text` を1行に（題を並べない）。/313/bulk と 312 週次は受け口として残す。送る条件（`--publish`＋`--send-slack`・新規がある時だけ）は変えない |
| U6 n13〜n15 | A 正式な工程に | flow.json の n13 DM・n14 済み検出・n15 30日動きなし一覧を確定 |
| U7 ① の材料 | A ラス隊長の Orca 定時で処理 | 入口 `scripts/jarvis_todoist_318_work.py check`（下） |

### 30日動きなし一覧の置き場と読み方（大佐・水・土 8:30 の点検）

- 置き場: `~/git-repos/.jarvis_state/todoist_318/colonel_stale.json`（題を含むので非公開。リポに入れない）。毎朝 10:30 の 318 が作り直す。
- 形: `run_id`・`new`（今回初めて印）・`continuing`（前回から続く）・`unknown`（読めず今回外した）・`items[]`（`task_id`・`title`・`last_activity_day`・`owner_answer`）。件数は毎朝の #ai-hub の「大佐へ回す（30日動きなし）」の1行と同じ。
- 読み方: `new` を先に見る。`owner_answer` がある物は松野さんの答えに従う（残すなら触らない）。明らかに終わった物は大佐が閉じて事後報告（済み検出の一覧 `done_likely.md` は寿限無が確かめて閉じる）、迷う物は松野さんに聞く（318 の DM に載せるなら次の朝の答え待ちに入る）。318 自身は印付け・コメント・閉じるをしない。
- 読み口: `python3 -c "import json;d=json.load(open('$HOME/git-repos/.jarvis_state/todoist_318/colonel_stale.json'));print(d['new'],d['continuing'],d['unknown'])"`（件数だけ。題を Slack に貼らない）。

### ① の材料をラス隊長の Orca 定時で処理する（U7・登録は大佐）

1. 毎朝 10:30 の 318（`--execute-auto` 付き）が、2-2 を通った ① の件を `.jarvis_state/todoist_318/work/packet.json` に出す（最大15件・3日で古くなり出し直す）。
2. ラス隊長の Orca 定時の precheck が `python3 ~/git-repos/scripts/jarvis_todoist_318_work.py check` を打つ。未処理の材料がある時だけ exit 0（無ければ 1・読めなければ 2。AI を呼ばない・題を出さない）。
3. 起きたラス隊長（Claude Code）は packet の `note` と各 item の `allowed_actions` の範囲（調査・資料確認・文面下書き）だけで作業し、`work/results.json` を書く。対外送信・削除・支払い・契約・マージ・デプロイ・他エージェントへの依頼・コード修正・PR は `requested_operations` に書いて `needs_decision`。
4. 取り込み: `run --execute-auto --work-results .jarvis_state/todoist_318/work/results.json --publish --write-comments`（`--send-slack` は付けない。#ai-hub の報告は朝の回だけ）。2-2 を通った結果だけ `work/<task_id>/<run_id>/` に保存・【318】コメント。②③へ移った物は翌朝の DM／週次へ。

大佐に登録してもらう定時の案（時刻は 313 の時間帯 10:15–11:30 の後）:

```
orca automations create --bot "300品質・タスク_ラス隊長" --name "318 ①の材料の処理" --trigger "0 12 * * *" --runs-in new \
  --precheck "python3 ~/git-repos/scripts/jarvis_todoist_318_work.py check" \
  --prompt "318 の ① の材料を処理する。~/git-repos/.jarvis_state/todoist_318/work/packet.json を読み、note と各 item の allowed_actions の範囲（調査・資料確認・文面下書き）だけで作業して work/results.json を書く。対外送信・削除・支払い・契約・マージ・デプロイ・他エージェントへの依頼・コード修正・PR はしない（要るなら requested_operations に書いて status=needs_decision）。Todoist は閉じない。書いたら cd ~/git-repos && set -a && source .env.jarvis_private && set +a && ~/selenium_env/venv/bin/python scripts/jarvis_todoist_318_triage.py run --execute-auto --work-results .jarvis_state/todoist_318/work/results.json --publish --write-comments を実行し、件数の1行だけ報告する（題は書かない）。"
```

## 7. 改善ログ

| 日付 | 変更 |
|---|---|
| 2027-01-03 | 松野さん決定（アイテム380）: 答え待ちを週1回（月曜）のまとめ1通に変更。送り先は `#consult`、番号のスレッド返信で複数の問いを取り込む。auto_close: false の間は済み・やめるでも閉じない（bulk を付けず【完了確認待ち】）。保留 3日 → 7日（日付で数える）。テスト `WeeklyDigestTest` |
| 2026-12-30 | 大佐決定: 同じことを重ねて聞かない。DM の前にほかの担当の【質問予定】と質問台帳を確かめる／318 は自分の【質問予定】を書いてから送る／残す・言葉の返事は「【本人回答】」を1行。テスト `scripts/tests/test_todoist_318_ask_once.py` |
| 2026-12-30 | 作る前の根拠で終わっていない2件に「済みらしい」が付いた直し: 作成日時と最後の他者コメントより後の根拠だけ／一覧・相談の投稿は除外／カタカナ＋番号は1語／Orca の done は完了時刻を読む／閉じる人の文面を寿限無に |
| 2026-12-29 | 大佐決定（アイテム763）: 枠の中は期日・追加日・件数の上限に関係なく毎朝すべて見る（作業・問い・コメントは変化が無ければ重ねない）。報告に枠の件数と見た件数。枠の絞り込みを切ると元の条件 |
| 2026-12-29 | 大佐決定（アイテム759）: 318 は「同時3件」ラベルの枠の中だけで動く／枠の外の締切・繰り返しは寿限無へ1日1通の知らせ／根拠による自動 close をやめて「【完了確認待ち】」コメントに／本人の「済み・やめる」は閉じる前に「【完了】本人回答…」を1行。設定 `config/todoist_318_slot.yaml`。テスト `scripts/tests/test_todoist_318_slot.py` |
| 2026-12-26 | 314 週次レビュー: 「318 答え待ちDMの送信」の事前チェックが、返事待ちが1件でも残ると10分おきに毎回 AI を起こしていた（6日で100回）。返事を読みに行くのは前回から `reply_check_min_hours`（12時間）以上あいた時だけに。送る問いがある時は今までどおりすぐ送る。1日 18回 → 2回前後の見込み |
| 2026-12-24 | 成果物の印: 印なしは依頼時に1件ずつ聞かず、翌朝の 318 の DM（②の知らせ）にまとめて1回で聞く方針へ。答えが来るまで印なしのまま進め必須とはみなさない。DM に載せる実装は次の段（今回はコード変更なし） |
| 2026-12-21 | 松野さんの答え（U2・U3・U6・U7 すべて A・owner_decisions 2936〜2939）: 設計中→運用確認／#consult は件数1行（答えは DM が主）／n13〜n15 を正式な工程に・30日動きなし一覧は大佐の水・土の点検で使う／① の材料はラス隊長の Orca 定時で処理（入口 `jarvis_todoist_318_work.py check`・登録は大佐）（§6c） |
| 2026-12-21 | 社員の具体化（アイテム520）: 作り直さず、試運転（dry-run・state は写し）を1回・書き込み0を確認。flow.json を実装・実ログに合わせて埋め（16工程・25接続）、仮置き n13〜n15 と未決 U2・U3・U6・U7 を残した。照合テスト `scripts/tests/test_todoist_318_flow.py`（§6b） |
| 2026-12-19 | ラス隊長決定: 未回答DMが10件超の日は新規DMを止め、ログだけに記録。送信72時間で既存の週次リスト（318 weekly_handoff → 312 今週の9件の候補）へ「DM未回答（週次で判断）」として渡す。問いIDを残し再DMしない。送信見送り中・週次移行後も番号返信を取り込み、回答後は週次から外す。設定は watch_ask YAML の max_pending／hold_after_days（差し替え印） |
| 2026-11-22 | FlowForge でフロー設計（たたき台→承認済み 15 ノード） |
| 2026-11-23 | Phase 1 実装（読むだけ・抽出・変化なし除外・3分類・内部ログ・手動実行）。社員フォルダ作成。313 の順位付けの部分一致・同点集中・読取の取りこぼしを直して再利用 |
| 2026-11-23 | Phase 2 実装（②→/313/bulk・③→今週の9件・本人回答の読み戻し・#consult／#ai-hub の案・313 との二重質問防止・317 の【318】除外）。載せる・送るは既定オフ（`--publish`／`--send-slack`）。松野さん「設計書どおりなら都度承認なしで進めてよい」 |
| 2026-11-23 | ①自律実行（ノード2-1・2-2）を既定オフで実装（`--execute-auto`・材料出し → Claude Code → 取り込み・範囲は調査／資料確認／文面下書き・承認が要る操作は②・本人操作は③・大規模は週次）。#586 マージ後、`--publish` の実地確認は 01:17 に済み |
| 2026-11-23 | Phase 3 準備（【318】コメント `--write-comments`・重複確認と応答不明の照合／10:30 の雛形と 313 0.5 との朝枠の排他・移管手順／① のやる予定を記録）。全部既定オフ・launchd 未登録・313 の予定タスクは変えない。止まった回のログで「履歴が消えた」と誤停止する不具合も修正 |
| 2026-11-26 | Slack 表示名は 300 ラス隊長（項目48の方針）。#consult・#ai-hub の投稿に `--username` を渡す（本文・送る条件は変えない） |
| 2026-11-27 | 分類基準を 62_「聞く基準」へ（ラス隊長決定・大佐案 件119の1）: ②は影響が大きい／お金／対外送信／削除／取り返せない／舵取りの印がある時だけ。印が無い物は①（既定 `R1-DEFAULT-62`・decision_id D-20261127-62-ask-criteria）。②語に経営・投資・融資・借入・売却・購入・発注等を追加。①の実行は従来どおり `--execute-auto`・承認が要る語は始める前の確認で②へ。|
| 2026-12-13 | 答え待ちDMの取り込み0件を直す: 鍵の締め（12/13 10:10・STRICT）より前に送ったボタンは押せない → `links_valid_from` より前の答えの無い問いを聞き直す／送った印に投稿の ref を残す／`watch_send.py replies` でスレッドの番号・言葉の返事も同じ表へ |
| 2026-12-09 | 答え待ちDMをボットの道へ（orca_bot・ラス隊長の Orca 定時が orca slack post・答えは watch_ask_picks。jarvis_ai_team の im 権限は不要に） |
| 2026-12-09 | 答え待ちを1日3件ずつ番号選択 DM（アイテム380・大佐の watch-ask の形）／DM 前に 313 の A で済みを先に閉じる／DM 済みは /313/bulk・翌日に重ねない・7日で保留／答えの読み戻し漏れの直し（70件中 消えた24・答え済み27）／#ai-hub 報告の1行目を【318 Todoist消化係：…】状態｜アイテム380｜次 に |
| 2026-12-23 | 松野さん決定「DMのまま1日1件に減らす」: watch_ask の `per_day` 3 → 1（1件の日は題に記号なし）。send 直後と replies の前に、仮の ref（`::post-`）を DM の一覧で本当の ts の ref に置き換える（別の回でも返事を読める） |
| 2026-12-23 | アイテム590（大佐の束ね119の3）: 古い物の拾いを直す。期日ありで30日以上動きなしを1日3件・古い順・期限切れも対象・「変化なし」で飛ばさず分類し直す・30日は拾い直さない／設定を `config/todoist_318_pick.yaml` の1か所に／済み検出の根拠を Orca の done・GitHub マージ優先＋「何に関係するか」の短い文 |
| 2026-11-27 | 件119の2〜5: 1日の上限 5→15 件・1回 60→90 分・①の作業着手は60分まで（定数化）／古い物を毎回拾う（30日以上変化なし3件＋期限なし古い3件）／② で止まっている物は7日ごとに済み検出だけ当て直す／済み検出（Gmail・Slack・GitHub の根拠つき「済みらしい」コメントと大佐向けの一覧。318 は閉じない） |

### 停止通知と大佐への一覧（2026-12-05）

- 本実行で `--send-slack` を付けた回は、`failed` なら #ops に理由と次の再試行時刻を1行で送る。定時 runner は Python の終了コードを返し、非ゼロ（partial を含む）で今回の run JSON に `notify.ops_sent=true` がなければ補完する。停止スイッチと朝枠が313のときは意図した停止（stopped・終了コード0）。#ai-hub の終了報告は従来どおり。
- 本人担当または未割当の未完了タスクを対象に、Todoist 更新日（なければ作成日）と最新コメント日を日本時間で比較する。新しい方が30日以上前なら、history に `stale_for_colonel`・初めて印を付けた日・最終動き日を記録し、非公開の `.jarvis_state/todoist_318/colonel_stale.json` に一覧を保存する。通常の古い物の巡回枠とは別に判定し、defer も対象。Todoist への印付けやコメントは行わない。
- コメントは今回の読取結果、0件の件数、または更新日時・件数が一致する前回の読取結果を利用する。残り枠で確認できないものは「未確認」とし、今回の一覧から外す。再確認後も同じ印が続いていれば継続と数える。dry-run は件数を報告し、本番一覧・履歴を保持する。

## 成果物の印の決まり（2026-12-19 アイテム252・松野さん決定）

- 依頼には「成果物必須」か「成果物不要」の印を付ける。付け方は **Todoist のラベル** か **説明の独立した1行**（上の品質ゲートが読むのと同じ形）。
- 印が無い物は **1件ずつは聞かない**。翌朝の 318 の DM（②の知らせ）に **まとめて1回で** 「必須／不要のどちらか」を聞き、答えをラベルか説明1行で付ける。答えが来るまでは **印なしのまま進め、必須とはみなさない**。材料（packet）には `deliverable_mark`（必須・不要・無し）と、印が無い時の `mark_hint`（1行の促し）が入る。
- **実装の現状（2026-12-24 確認）**: `jarvis_todoist_318_handoff.py`／`watch_ask`／`watch_send` に、印なしの件を DM へ載せる処理は **まだ無い**（`mark_hint` は `jarvis_todoist_318_work.py` の材料に入るだけ）。DM に載せる実装は次の段。それまでは、印なしの件を材料側で把握するだけで、松野さんへ個別には聞かない。
- **印なしを必須とはみなさない**。ゲートは従来どおり「指定なし・両方」を要確認として記録し続ける（observe のまま。止める形にはしない）。

## 品質ゲート　並行判定中（記録だけ）

doneの最終コメント作成時、依頼のラベルまたは説明の独立した1行「成果物必須」「成果物不要」で判定する。両方または指定なしは要確認。必須で保存後に読み戻せた非空の成果物が0件ならNG。件数は読み戻せた成果物数。 既存の処理はそのまま続く。
実行日ごとの記録は `~/.jarvis_state/quality_gate/318/YYYY-MM-DD.jsonl`。1行＝判定1回、再試行も1回として数える。各行に規則ID・状態・件数を記録する。dry-runは対象外。
`config/quality_gate.yaml` の対象出口の mode は `observe`。記録を休止する場合は `"off"` を指定する。
