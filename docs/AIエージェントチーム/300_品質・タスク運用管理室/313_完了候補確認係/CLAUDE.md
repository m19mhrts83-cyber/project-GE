# Todoistタスク処置（313）

> **2026-12-05 318へ統合（松野さん決定）**: 313 の定時（金曜20:00 週の整理・毎日19:30 閉じ漏れ検知）は止め、318 の毎朝10:30 の runner（`launchd/jarvis_todoist_318_runner.sh`）が回す（週の整理＝金曜の朝・閉じ漏れ＝毎朝）。このフォルダ・スクリプト・手動の `--weekly --undo` は残す。

> **2026-12-29 週の整理は「同時3件」の枠の中だけ・自動で閉じない（大佐決定・アイテム759）**: 318 の runner が呼ぶ週の整理（`jarvis_todoist_313_weekly.py`）は、ラベル `同時3件` の未完了タスクだけを見る。A「済みました」は閉じず、`【完了確認待ち】`＋根拠のコメントを1回書く（閉じるのは寿限無）。設定は [`config/todoist_318_slot.yaml`](../../../../config/todoist_318_slot.yaml)（`auto_close`・`enabled`）。下の「A は先に閉じる」はこの決定が上書きする。/313/bulk の松野さんの「済み／やめる」は反映し、閉じる前に `【完了】本人回答…` を1行書く。毎朝の閉じ漏れ検知は変えていない。

**作業を始めたら、まず [`PROGRESS.md`](./PROGRESS.md) を読む**（続き・運用格上げがここにある）。

ビルダー「物件と連絡の見守り隊」由来。Todoist の完了候補を仕分けし、**確認のみは自動クローズ**、**要判断だけ人に残す**。  
**Todoist完了の本線は313**（起票は312）。作業フロー正本: [`flow.md`](./flow.md)

### ループウェア（2026-11-07〜）

- 意図: **外で済んだ作業**と Todoist カードを紐づけ、根拠コメント付きで消し込み／残件のいつ・優先を決める
- 設計: [`docs/ループウェア_出口設計_20261107.md`](./docs/ループウェア_出口設計_20261107.md)
- Slack: 「313 片付け」**3択**（済んだ／いつ・優先／やめる）。要判断は済んだに載せない
- UI: **`apps/loopware` `/313`**（直す・一覧）。ダッシュ新ルートなし
- ログ: `owner_decisions`＋Todoistコメント。改善→プロンプト**と**プログラム
- iPhone: **Chrome**

## 人に渡す時に変える所

- 設定名の見本は [`config/personal.example.env`](../../../../config/personal.example.env)。実値・認証情報は相手の非公開 `.env.jarvis_private` に置き、公開資料へ写さない。
- 以下の実行例は、非公開 env を先に読み込んだシェルで使う。`JARVIS_REPO_DIR` は作業リポの絶対パス、`JARVIS_PYTHON_MAC` は依存を入れた Python の絶対パス、`JARVIS_STATE_DIR` は運用リポの `.jarvis_state` の絶対パスにする。これらは資料のコマンド用で、既存 runner の読込先を変える設定ではない。
- 自動生成の `flow-source` ブロックは現行環境への案内。配布先の案内は生成元で再生成する。手書き部分の `FLOWFORGE_313_FLOW_URL` は移行期間の参照先だけで、フロー編集や新規作成の権限を与えない。名前だけの呼び名は今回の対象外。

- `JARVIS_DASHBOARD_URL` … 相手のダッシュボードの公開先。判断画面の `apps/loopware` と認証連携も確認する。
- `FLOWFORGE_313_FLOW_URL` … 相手が参照できる旧フローの URL。不要なら移行期間の参考案内を外す。
- `SLACK_CHANNEL_CONSULT`・`SLACK_CHANNEL_AI_HUB`・`SLACK_CHANNEL_REPORT`・`SLACK_CHANNEL_OPS` と `SLACK_OWNER_USER_ID` … 相手の投稿先・承認者。変数を置くだけで既存の投稿設定は切り替わらないため、Webhook／Bot の設定も照合する。
- `config/todoist_313_weekly.yaml` の保留条件・戻せる日数、`config/todoist_projects.yaml` のプロジェクト・確認列を相手の運用へ合わせる。確認のみ／本人判断／対外・金・削除の境界は受取人と確認する。

- **差し替えが要る変数・設定（スクリプトが実際に読むもの。「差し替え」＝相手の環境で必ず変える所）**:
  - 変数 `TODOIST_API_TOKEN_OWNER`（差し替え）… 相手の Todoist 本人権限トークン。無ければ `TODOIST_API_TOKEN`（分身）。値は Secret
  - 変数 `JARVIS_SUPABASE_URL`・`JARVIS_SUPABASE_SERVICE_ROLE_KEY`（差し替え）… 相手の共有 DB（判断ログ `owner_decisions`・週の整理の状態）
  - 変数 `JARVIS_LOOPWARE_URL`・`JARVIS_DASHBOARD_URL`（差し替え）… 相手の /313/bulk（ループウェア）とダッシュボードの URL（Slack のリンク先）
  - 変数 `SLACK_WEBHOOK_AI_TEAM_CONSULT`・`_REPORT`・`_OPS`（差し替え）… 相手の #consult／#report／#ops の Webhook。値は Secret
  - 変数 `SLACK_BOT_TOKEN`・`SLACK_CONSULT_CHANNEL_ID`（差し替え）… Slack ボタン（Block Kit）の Bot と、相談チャンネルの ID
  - 変数 `PROPERTY_GATE_ACTION_TOKEN` … ボタン・署名付き URL の署名鍵（相手用に作り直す）
  - 変数 `GH_TOKEN`（`GITHUB_TOKEN`）… 週の整理が PR・Issue の済みを読む GitHub トークン
  - 変数 `TODOIST_313_AUTHOR` … コメント先頭の書き手名（既定 `Jarvis`。相手のボット名に）
  - 変数 `OWNER_NAME`（差し替え）… 完了コメントの「〇〇確認OK」（digest）と段階0棚卸し（`jarvis_todoist_313_stage0_clear.py`）の「要確認（〇〇）」の呼び名。無ければ「オーナー」
  - 設定 `config/todoist_313_weekly.yaml` … `hold_words`（本人の名前入り「【松野さん】」など）・`agent_comment_re`（【Miss Lemon】等のボット名）・閾値を相手に合わせる
  - 採用済みの指針 `learned_rules.md` … 松野さんの判断で貯めたもの。相手には引き継がず、相手の判断で貯め直す
  - 時刻 … 金曜の週の整理・毎朝の閉じ漏れ検知は 318 の毎朝 10:30 runner に乗る（相手の生活時間で変える）
  - 変数 `YORITOORI_BASE_PATH`（差し替え）… 閉じ漏れ検知（`jarvis_todoist_313_done_elsewhere.py`）が読むパートナー相談フォルダ。無ければ `JARVIS_ONEDRIVE_ROOT` の下、それも無ければホーム直下の OneDrive の従来の場所
  - まだ変数になっていない所（渡す前に変数へ出すのが残り）:
  - launchd のラベル名 … `com.matsunoma.jarvis.todoist-313-*`（作った人の名前が入る。相手の名前に差し替え）
  - 状態ファイルの置き場 … `.jarvis_state/`（`todoist_313_weekly.json`・`todoist_313_judgments.json`）。リポ直下に固定

## 入れる物の一覧

- Python 3.11 以上、PyYAML、リポの `scripts/`・`config/` と本フォルダ。CLI の依存は使用するスクリプトに合わせて入れる。
- Todoist 接続（`TODOIST_API_TOKEN_OWNER` または `TODOIST_API_TOKEN`）、GitHub の読取権限、Slack Bot・投稿先 Webhook、Supabase（`JARVIS_SUPABASE_URL`・`JARVIS_SUPABASE_SERVICE_ROLE_KEY`）。値は非公開 env／実行環境の Secrets に置く。
- Nody（`apps/loopware`）と判断ログ・`sync_meta`、既存 `.github/workflows/todoist-cleanup-bulk.yml` の本人選択の反映経路。Slack ボタンを使う時は §4 の署名・認証設定も必要。
- 定時は318の `launchd/jarvis_todoist_318_runner.sh` に統合済み。旧313の定時2本を重ねて登録しない。配布しただけでは定時・送信・完了を有効にせず、下見から始める。
- **種類別の入れる物（pip・gh・launchd・GHA・Secret）**:
  - Python 3.11（GHA）／Mac は `~/selenium_env/venv` の Python。pip: `pyyaml`（設定の読み込み）。標準ライブラリ中心で追加の有料 AI API は不要
  - Todoist のトークン・Supabase の鍵（共有 DB）・Slack の Webhook／Bot（上の「変える所」）
  - gh（GitHub CLI・PR／Issue の状態読取。`GH_TOKEN` でも可）
  - launchd（Mac）: 313 自身の plist は外した（2026-12-05）。318 の `launchd/install_jarvis_todoist_318_launchd.sh` が毎朝 10:30 に 313 の週の整理・閉じ漏れを回す
  - GHA: `todoist-cleanup-bulk.yml`（/313/bulk の材料と reflect＝完了の反映。Secret は `JARVIS_SUPABASE_*`・`TODOIST_API_TOKEN_OWNER`・`SLACK_BOT_TOKEN`・`SLACK_WEBHOOK_AI_TEAM_CONSULT`・`LOOPWARE_ACCESS_KEY`）
  - ループウェア（`apps/loopware`・Vercel）と Supabase（`owner_decisions`・`sync_meta`）
  - pnpm・op は使わない（`.env.jarvis_private` から読む。1Password 移行は別件）

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/313](https://jarvis-dashboard-amber.vercel.app/agent-team/313)。flow.json はまだ（[`flow.md`](./flow.md) の図が今の正）
- FlowForge は移行期間の参考・読むだけ: [flow_HyQRXkqw8SMz_Jg1ipPsQVcp](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_HyQRXkqw8SMz_Jg1ipPsQVcp)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

- **FlowForge（移行期間の参考・読むだけ）**: `FLOWFORGE_313_FLOW_URL`
- 一覧・進捗: [`15_FlowForge全体系_進捗_20261010.md`](../../15_FlowForge全体系_進捗_20261010.md)
- 設計の流れ図: [`flow.md`](./flow.md)（微修正はここを見て人が直す）
- Phase1: [`docs/phase1-l1-digest.md`](./docs/phase1-l1-digest.md)
- CLI 本線: `scripts/jarvis_todoist_313_cleanup.py`（片付け3択1通）
- 互換: `jarvis_todoist_313_digest.py`／`jarvis_todoist_313_overdue.py`
- 段階0: `jarvis_todoist_313_stage0_clear.py`／外済み: `jarvis_todoist_313_done_elsewhere.py`
  - 段階0の安全の直し（2026-12-26）: 超過は `/tasks/filter?query=overdue` で取り（`/tasks?filter=` は無視され全件が返る）、期日が今日より前の物だけに絞る。`--apply --select` の番号は直前の提案で保存した一覧（当日分）の task_id で照合。繰り返しタスクは期日を動かさない。「2営業日後」は土日を飛ばす
  - 同じ直しを overdue・done_elsewhere にも（2026-12-26）: overdue は繰り返しを対象外にし、移動の直前に超過を取り直して照合。閉じ漏れ（done_elsewhere）が見るのは期日超過〜30日先（期日なしは見ない）。`--apply --select`・`--keep` の番号は当日に引数なしで出した一覧を指し、合わない分は飛ばす（定時の `--publish` は番号を変えない）
  - 閉じ漏れの照合の直し（2026-12-26）: 11/22 に、タスクを作る前のやり取りを根拠にした完了が出た（定時ではなく、手の実行で `apply_close` を直接呼んで low の歯止めを通り抜けた。親を閉じると子も閉じる）
    - 根拠は、タスクを作った日時（`added_at`）より後の日付つき送信見出し（`### 日付｜…｜自分から送信`）だけ。時刻の無い記録は翌日以降
    - 子タスクは1件ずつ別の候補で、根拠も子ごと。未完了の子がある親は閉じない（Nody の「済み」を反映する reflect も同じ）
    - 期日がまだ先の件と low は候補に出すだけ。歯止めは `apply_close` の中にあるので、直接呼んでも閉じない。**迂回して閉じない**
- Cursor skill: `todoist-batch-sweep`（`.cursor/skills/todoist-batch-sweep/`）
- Cursor コマンド: `/todoist-batch`（掃除・並列）／入口俯瞰は `/todoist`
- Cursor ルール: `jarvis-todoist-batch-sweep.mdc` / `jarvis-todoist-owner-confirm.mdc` / `jarvis-chat-open-complete-313.mdc`
- 起票側: [`312_Todoist起票整理係`](../312_Todoist起票整理係/CLAUDE.md)

## 0.0 ふるい分けの前に読む／後に記録する（2026-11-25〜・松野さん了承）

- **Todoist をふるい分ける前に**: `python3 scripts/jarvis_todoist_triage_log.py context` を読む（採用済みの指針＝`learned_rules.md`・最近の判断）。同じことを毎回聞かない
- **ふるい分けた後**: 判断を owner_decisions（surface=`todoist_triage`。action は close／owner_close／drop_candidate／keep）に記録（`backfill`。本人の理由は転記があるときだけ・補作しない）。土曜の週次が「同じ種類の判断2回以上」でルール候補を出し、松野さんが loopware で採用したものだけが `learned_rules.md` に入る
- やめる候補は `queue` で /313/bulk のカードに出す（選んだものだけ反映・勝手に閉じない）。surface を todoist_313 と分けた理由は `scripts/jarvis_todoist_triage_log.py` の冒頭

## 0. 週の整理（本線・2026-11-24〜・松野さん了承 Orca 項目50）

- **毎晩の期日ずらし（20:00 片付け3択）はやめた**。期日は土曜 07:00 の「今週の9件」（loopware `/week`）で決める
- 313 の仕事は2つだけ。**金曜 20:00** に1回（土曜 07:00 の今週の9件の材料づくりの前）。フロー: [`flow.md`](./flow.md)「週の整理」W1〜W10
  - **A 済みました**: 説明・コメントに貼られた PR・Issue が**すべて**済み（タスク作成後に・その後に「済み」報告以外のコメントなし・保留語なし・子タスクなし）の件だけ、313 が**先に閉じて**知らせる。Todoist コメントに根拠1行＋リンク。**7日間は戻せる**（`--undo list` → `--undo N`、または Todoist の完了済みから戻す）。根拠が弱い件は閉じずに B で「済み？」
  - **B やめてもいいのでは**: 21日以上 題・説明・コメントが動いていない件（先の期日・今週の9件・318 の待ち・「残す」4週内・繰り返しは除く）。理由1行を付けて **/313/bulk**（「313 週の整理」の見出し）に載せる。松野さんが **済み／やめる／残す** を選ぶ → GHA reflect が閉じる（**やめるも完了扱い・削除しない**）。残すは4週出さない
- Slack は **#consult に1通**「【相談】313 週の整理」（済みました n件／やめる提案 n件／画面リンク）

## 0b. 閉じ漏れ（毎日 19:30・2026-11-25〜・松野さん依頼）

- Mac launchd `com.matsunoma.jarvis.todoist-313-close-leak`（`launchd/install_jarvis_todoist_313_close_leak_launchd.sh`）が `scripts/jarvis_todoist_313_done_elsewhere.py --publish` を実行。パートナー `5.やり取り.md` の送信記録と照らして「外で済んだのに残っている」候補を **`sync_meta.todoist_313_close_leak`** に置く（ローカルのパスは載せない。Todoist は触らない）
- 画面: Nody **/313?tab=misses**（閉じ漏れタブ・件数バッジ）。`/api/closeleak` が材料を読み、作成後に判断済みの件を外す。バッジは `/api/counts` の `closeLeak`（未到着・読めない時は —）
- 本人が **済み（完了）／残す** を選ぶ → `/api/cleanup`（owner_decisions todoist_313, payload.bulk, origin=close_leak）→ GHA の cleanup reflect が根拠コメント付きで完了（削除しない）。残すは4週出さない
- 閾値・日数・保留語は `config/todoist_313_weekly.yaml`（読めなければ止まる）。CLI: `scripts/jarvis_todoist_313_weekly.py`
- 318 との分担: 318＝やり切る・判断を聞く（毎朝 10:30・②→/313/bulk）、313＝済み・やめるの整理だけ。カードは見出しで分け、同じ件は片方だけ（318 が載せた件は 313 が出さない／313 が載せた件は8日 318 が載せない）
- 閉じない: 繰り返しタスク・318 が聞いている件・根拠が読めない件。削除はしない

## 0'. 片付け（2026-11-07〜11-24・**停止**。手動 `cleanup.py` だけ残す）

- 旧: 毎日20:00 **1通**「313 片付け」。上位5件に **✅済んだ／📅いつ・優先／🗑やめる**（推し★）
- やめる＝物理削除せず完了＋コメント。要判断は「済んだ」に載せない
- アプリ: loopware `/313?task=`（Chrome）
- 段階0棚卸し後に超過≤10を目指す。旧 ✅／📅 2通は互換残置
- Slack返信拾い: `jarvis_todoist_313_slack_ingest.py`（互換）＋ボタン `/api/g/t313/{close|reschedule|drop}`

## 0.5 本日のタスク処置（Miss Lemon・毎朝・2026-11-12〜）

> **2026-11-23〜 毎朝の枠は 318 へ移管**（松野さん了承）。313 の 0.5 は止めている（予定タスク `todoist-daily-313` は 318 ①自律実行の 2・3 段目に差し替え済み）。戻し方は 318 の移管手順 §4（`318_Todoist消化係/移管手順_10時30分.md`）。

313 は「完了候補の確認」に加えて、**割り振られたタスクを中身までやり切る**ところまで受け持つ。20:00 の片付けは**ボタンで選ぶ**。こちらは**中身を確かめて実際に進める**。

- 割り振り: 松野さんが**週次**で各日に**2件程度**の期日を付ける（追加分も週次で割り付け）。専用プロジェクトは作らず、**タスクは元のプロジェクトのまま**
- 起動: **スケジュール**（Claude 予定タスク `todoist-daily-313`、**毎日 10:30 ごろ**。午前のほかの定期実行（9:01・9:44・10:15・11:15 等）と重ならない枠）。コメント起動ではない。チャットで「期限切れを処置して」と言われたときも同じ手順
- 対象: 期日が今日まで（今日＋期限切れ）の未完了タスク。全プロジェクト。担当が自分または未割当
- **先に振り分ける（2026-11-22〜）**: 同じ件に毎日同じコメントを重ねない。各タスクの最後のコメントを見て、次のどれかに当たる件だけを処置する。どれにも当たらない件は「変化なし」として、**コメントを書かず、中身の再確認もしない**（件数だけ報告に書く）
  - 【Miss Lemon】コメントがまだない（初めて見る件）
  - 最後の【Miss Lemon】コメントより後に、松野さんやほかの人のコメントがある／スレ返信で依頼が来ている
  - 最後の【Miss Lemon】コメントより後に、題・説明・期日・ラベルが変わった
  - 前回の「残り」に Miss Lemon が続きをやると書いてある／前回書いた待ち先（PR・Slack スレ）が動いた
  - 最後の【Miss Lemon】コメントから7日以上たった（再確認の日。変わらなければ1行「再確認：変化なし」だけ書く）
- 1件ごとの進め方（**一度でやり切る**）:
  1. 説明・コメント（松野さんの追加コメント含む）・リンク先を読み、Slack・リポの実ファイルで今の状態を確かめる
  2. やり切れるものはやる（調べる・まとめる・リポの修正は作業用 worktree → PR。マージはしない）
  3. 追加コメントの依頼は、**10分以内で済むものはその場で対応**。**10分を超えそうなものは別タスクを提案**（同じプロジェクトに `【提案】…` を期日なしで起票し、元タスクのコメントにリンク）
  4. 結果を**先に Todoist コメント**に残す（`【Miss Lemon】` ＋ サマリ ＋ アウトプット ＋ 残り／松野さんに要ること）
  5. 確認のみで済んだもの（§3「確認のみ」）は完了にしてよい。それ以外は**完了にせず期日も今日のまま残す**（夜に松野さんが「今日」で見て処置する）
- 報告: 処置後に Slack `#report` へ **1通**「【報告】313 本日のタスク処置」（件ごとに結果1行・要判断は要ること1行）。0件の日も出す（生存確認）。件ごとの行は**今日処置した件だけ**。変化なしの件は件数の1行にまとめる。証跡の正本は Todoist コメント
- 夜: 平日は松野さんが夜に `#report` の報告と Todoist「今日」を見て処置する。残りは**その報告のスレッド**で依頼・確認
- スレ返信: **翌朝の 313 が先に拾って対応**し、`jarvis_slack_report_fb_poll.py --done` でスレに返す（親が「【報告】313 本日のタスク処置」のものだけ。ほかは毎晩の slack-fb-daily）
- 【提案】別タスクは**期日なし**で起票。日々の割り振りには入れず、松野さんが週次で割り付ける
- 20:00 片付けとの関係: 朝に処置した件はコメントがあるので重複しない。重複起票しない
- やらないこと: 対外送信・金・削除・方針の決定の実行（コメントに「要ること」を書いて残す）、PR のマージ、Slack への上記以外の投稿

## 1. 役割

- **やること**
  - 完了相当タスクを **確認のみ / 要オーナー判断** に分類
  - 確認のみ: オーナー確認経由で `complete-task`（Jarvis／同等CLI）
  - 要判断: オーナー確認列に残し、Slack `#consult` またはチャットで1行質問
  - 並列バッチ時は末尾1ブロックで報告（都度往復しない）
  - **処置・列移動・完了のたびに Todoist コメントへサマリ＋アウトプットを残す**（下節・必須）
- **やらないこと**
  - 了承なしの対外送信・秘密の再掲
  - 要判断・金・解約・対外を「確認のみ」扱いして close
  - オーナー確認列を飛ばした close（確認のみも一度は経由）
  - **コメント無しの close／列移動**（チャット報告だけでは不足）

## 2. 動き出す合図

- 目安: 実装・会話で完了相当／Todoist掃除・並列モード依頼
- [x] 人が頼む（`/todoist-batch`・「Todoist掃除」「確認だけで消せるものは完了」「閉じて N」）
- [x] ダイジェスト（`jarvis_todoist_313_digest.py` → `#consult`）
- [x] 時間：金曜 20:00 launchd com.matsunoma.jarvis.todoist-313-digest → 週の整理（2026-11-24 に毎日→金曜だけに変更。plist 入れ替え前でも runner が金曜以外は何もしない）
- [x] 何かが届いたら（hawk `owner_confirm` / `done` → スキャン合流）
- [x] 変化・失敗を見回ったら（表確認カード・要フォローの事実確認）

## 3. 実行権限

| 方法 | 使う？ | 内容 |
|---|---|---|
| チャット・検索 | ○ | 仕分け結果の報告 |
| 外部連携（API/MCP） | ○ | Todoist API（分身トークン） |
| CLI | ○ | `scripts/jarvis_todoist_api.py` |
| ブラウザ | △ | 画面照合（表確認） |
| 画面操作 | × | 送信・課金は人 |

**人が確かめる**: 外に出す・金・削除・方針選択・自信なし。

### 確認のみ（自動 close 可）

- `[表確認]` / UI確認で一致・不一致が1行で出た
- 件数・有無など yes/no の事実確認だけ
- launchd resume 等、観測可能な復旧で宿題が消える
- 正本 state で既完了と分かるフォローのクローズ（再生成リスクをコメントに書く）

### 要オーナー判断（残す）

- 「検討する」「どうする？」・要ボス
- 資金移動・返済・カード退会・年額切替
- 対外メール／LINE 送信
- 実装方針が複数／失敗リスクが高い／エージェントが自信なし

## 4. 報告先

| 種別 | 行き先 |
|---|---|
| 完了報告（確認のみ一括） | Slack `#ai-hub` または司令塔チャット |
| 要判断 | Slack `#consult` またはチャット「オーナー判断待ち」 |

### Slack 書き出し（FRIDAY／Jarvis 共通）

| ch | いつ |
|---|---|
| `#ai-hub` | 確認のみ完了一覧（先頭 `【報告】313 タスク処置`・5行まで・2026-12-11） |
| `#consult` | 要判断／期日超過（先頭 `【相談】313 タスク処置`。Webhook表示名も `313 タスク処置`） |
| `#ops` | API失敗・二重起票疑い（`【ops】313 タスク処置`） |

番号体系（スレ返信の取り違え防止）:

| 投稿 | 記号 | 返信例 | ボタン | 上限 |
|---|---|---|---|---|
| 完了候補 | **✅N** | `閉じて ✅1,✅3` ／ `✅1,3` | **完了する** | 最大5 |
| 期日超過 | **📅N** | `リスケ 📅2,📅4` ／ `📅2,4` | **→MM-DD へ延期** | 最大5 |

### Slack ボタン（L2・2026-10-22〜）

- 本線: Bot `chat.postMessage` ＋ Block Kit（`action_id` → `/api/slack/consult-action`）
- 予備: 署名付き URL（`/api/g/t313/close|reschedule/{task_id}`・開いただけでは実行せず確認画面）
- Todoist タイトルリンクは **詳細確認のみ**（押しても完了／延期しない）
- 秘密: `PROPERTY_GATE_ACTION_TOKEN`（署名本線）／`SLACK_BOT_TOKEN`（Bot投稿）／`TODOIST_API_TOKEN`（Vercel 実行・Cloud署名フォールバック）
- URL署名検証は候補キーをすべて照合（Cloud=TODOIST・Mac/Vercel=PROPERTY_GATE の食い違いでも通る）
- ヘルパー: `scripts/jarvis_todoist_313_slack_blocks.py`
- 押した後: Bot 本線は先に受け取りを返し、Todoist 反映後に **押した行のボタンを「✅ 報告済み — 済んだ」等に差し替える**（他件のボタンは残す・失敗時はボタンを残して「❌ 失敗」を添える）。`apps/jarvis-dashboard/lib/t313DoneBlocks.ts`（2026-11-10 Slack FB）

`#consult` 末尾: `次: …` ＋ `担当メモ` ＋ `橋渡し`  
正本: [`38_Slack書き出し_FRIDAY_Jarvis_20261018.md`](../../38_Slack書き出し_FRIDAY_Jarvis_20261018.md) · [`36_`](../../36_Slack_consult手渡し_次の担当_20261018.md)

受け渡しの正本は [`78_受け渡し体制`](../../78_受け渡し体制_20261222.md)（2026-12-22）。窓口は大佐（不在時は番頭さん）。依頼・進捗は #ai-hub の同じ案件スレッドで案件ID・担当・次の手をそろえる。状態は既存Supabase表、添付・長文はDrive。上の「Jarvisに依頼」は「大佐（不在時は番頭さん）へ」と読む（形式自体は変えない）。

## 5. コメント必須（Jarvis ルールと同型）

バッチでも単件でも、**やったことは Todoist コメントに残して後から辿れるようにする**。  
チャット／Slack の報告は要約。証跡の正本はタスクコメント。  
正本: `.cursor/rules/jarvis-todoist-owner-confirm.mdc`「サマリ・アウトプットリンク」。

```
【Jarvis】
サマリ: （何を確認したか／なぜ閉じるか・残すか・1〜3行）
アウトプット:
- [表示名](https://…)
```

| とき | 必須？ |
|---|---|
| オーナー確認へ移動 | **必須**（何を見て了承するか） |
| 確認のみ `complete-task` | **必須**（先頭 `【Jarvis】タスク完了したよ（確認のみクローズ）` ＋サマリ＋アウトプット） |
| 通常完了（人了承後） | **必須**（先頭 `【Jarvis】タスク完了したよ`） |
| 処置・事実確認の途中報告 | **必須**（クローズしないときもコメント） |
| 秘密・トークン | **禁止** |

## 6. 成果物の置き場

- このフォルダ: `logs/`
- 外部正本: Todoist（コメント＋セクション）／`${JARVIS_REPO_DIR}` のルール・skill

## 7. 作業手順（チェックリスト）

1. 対象タスクを読む（オーナー確認列／quick／表確認／要Jarvis連携）
2. **確認のみ / 要判断 / 除外** に分類
3. 各件に **コメント（サマリ＋アウトプット）** を先に（または complete と同梱）
4. 確認のみ: オーナー確認経由 → 定型コメント → `complete-task`
5. 要判断: オーナー確認に残し、聞きたいこと1行をコメント＋報告ブロック
6. バッチなら末尾1ブロックで報告（Slack `#report`／`#consult`）

### CLI

```bash
cd "${JARVIS_REPO_DIR}" && set -a && source .env.jarvis_private && set +a
# 週の整理（本線・金曜 20:00）。引数なしは下見（Todoist・Supabase・Slack に書かない）
"${JARVIS_PYTHON_MAC}" scripts/jarvis_todoist_313_weekly.py
"${JARVIS_PYTHON_MAC}" scripts/jarvis_todoist_313_weekly.py --apply        # 本番（runner が金曜に呼ぶ）
"${JARVIS_PYTHON_MAC}" scripts/jarvis_todoist_313_weekly.py --undo list    # 7日以内に閉じた件
"${JARVIS_PYTHON_MAC}" scripts/jarvis_todoist_313_weekly.py --undo 2       # #2 を戻す（1,3／task_id／all）
# 手動で金曜以外に回す: T313_WEEKLY_FORCE=1 launchd/jarvis_todoist_313_digest_runner.sh
# 以下は旧運用（手動のみ）
# L1ダイジェスト（#consult）
"${JARVIS_PYTHON_MAC}" scripts/jarvis_todoist_313_digest.py --dry-run
"${JARVIS_PYTHON_MAC}" scripts/jarvis_todoist_313_digest.py
# 確認のみ一括 close
"${JARVIS_PYTHON_MAC}" scripts/jarvis_todoist_313_digest.py --apply --auto-close-confirm
# 要判断（了承後・✅番号）
TODOIST_313_AUTHOR=FRIDAY "${JARVIS_PYTHON_MAC}" scripts/jarvis_todoist_313_digest.py --apply --select '✅1'
# 期日超過（了承後・📅番号）
"${JARVIS_PYTHON_MAC}" scripts/jarvis_todoist_313_overdue.py --apply --select '📅3,📅5'
# 「残す」と答えたものを記録（直近の片付け／外で済んだ候補の #N。Todoist には触らない）
"${JARVIS_PYTHON_MAC}" scripts/jarvis_todoist_313_cleanup.py --keep 1,3
"${JARVIS_PYTHON_MAC}" scripts/jarvis_todoist_313_done_elsewhere.py --keep 2
# Slack返信拾い（クラウド）
python3 scripts/jarvis_todoist_313_slack_ingest.py --dry-run
# FRIDAY が実行する時は TODOIST_313_AUTHOR=FRIDAY（先頭が【FRIDAY】。既定は Jarvis）

"${JARVIS_PYTHON_MAC}" scripts/jarvis_todoist_api.py update-status \
  --task-id … --lane apps --status オーナー確認
"${JARVIS_PYTHON_MAC}" scripts/jarvis_todoist_api.py complete-task \
  --lane apps --task-id … \
  --comment '【Jarvis】タスク完了したよ（確認のみクローズ）
サマリ: …
アウトプット:
- [表示](https://…)'
```

## 8. 改善ログ

| 日付 | 変更 |
|---|---|
| 2026-10-09 | ビルダー構成に合わせ候補フォルダ作成（ID 313） |
| 2026-10-19 | 確認のみクローズ／並列バッチ方針を本係の正本に具体化。Cursor skill・ルールと同期 |
| 2026-10-19 | 「コメント必須」節を独立。`/todoist-batch` 合図・チャットだけでは不足を明記 |
| 2026-10-19 | コメント先頭に書き手識別 `【Jarvis】` 必須（FRIDAY=`【FRIDAY】`・ホーク=`【ホーク】`） |
| 2026-10-21 | 312同型: flow本線・`313_digest`・運用格上げA〜E・`jarvis-chat-open-complete-313.mdc` |
| 2026-10-21 | 名称を **Todoistタスク処置** に統一。Slack整形（件ごと空行）・タイトル＝Todoistリンク。**毎日20:00** のL1をlaunchd本線に |
| 2026-10-22 | Slackに **313番号＋役割語**。完了✅／期日📅で記号区別・各最大5件・別投稿。`313_slack_ingest` で番号返信を拾う |
| 2026-10-22 | L2ボタン: 完了／提案日へ延期（Block Kit＋`/api/g/t313`）。タイトルリンクは詳細のみ |
| 2026-11-10 | Slack FB: ボタンを押してもぐるぐるだけで分からない → 押した行を「報告済み」表示に差し替え（Bot 本線・response_url） |
| 2026-11-12 | 「0.5 期限切れ処置（Miss Lemon・毎日）」を追加。中身確認→処置案→了承→コメント→処置。専用プロジェクトは作らない（松野さん相談） |
| 2026-11-12 | 0.5 を「本日のタスク処置（毎朝10:30 予定タスク）」に改訂。週次で1日2件程度を割り振り、Miss Lemon が朝にやり切り #report に1通。夜のスレ返信は翌朝の 313 が拾う。10分超は【提案】別タスク（期日なし） |
| 2026-11-12 | 名称を **Todoistタスク処置係**（旧: 完了候補確認係）に変更。Slack 表記も `313 タスク処置`。フォルダ名 `313_完了候補確認係` はリンク切れ防止のため据え置き |
| 2026-11-22 | 0.5 に「先に振り分ける」を追加。期限切れ65件すべてに毎朝コメントが付き（合計212件）、11/22 は65件中61件が「再確認なし・前回のまま」だった。変化のない件にはコメントしない。予定タスク `todoist-daily-313` の指示文も同じ内容に更新（松野さん了承 11/22）。件数の上限や 318（仮）への切り出しは別途検討中 |
| 2026-11-23 | 朝枠（10:30）の取り決めを用意（318 Phase 3 準備・まだ移管しない）: 担当は `.jarvis_state/todoist_morning_owner.json`（無ければ 313）。318 は 313 の作業跡（`/tmp/t313_pending.json`）・朝枠ロックを見て重ならない。予定タスク `todoist-daily-313` は変えていない。移管・戻しは [318 の手順](../318_Todoist消化係/移管手順_10時30分.md) |
| 2026-11-23 | 318 との二重質問の防止: 318 Todoist消化係が /313/bulk に載せた件（`.jarvis_state/todoist_318/bulk_queue.json` の published=true）は 20:00 の片付けに出さない（`cleanup.collect_items` の `exclude_ids`）。318 側も 313 の片付けが36時間以内に出した件は載せない。318 が載せていない間はこれまでどおり。/313/bulk の材料（`jarvis_todoist_cleanup_bulk.py`）は 318 の ② を `sync_meta.todoist_318_bulk_queue` から混ぜる（318 が `--publish` した時だけ） |
| 2026-11-22 | 状態ファイルの時刻ずれ修正＋同じ候補の繰り返し停止。runner は片付け（`cleanup.py`）・外で済んだ候補（`done_elsewhere.py`）を呼ぶが、最終まとめ時刻は旧 `digest.py` だけが `todoist_313_digest.json` に書いていたので 11/07 のまま止まって見えた（実行・Slack 送信は毎日通っていた）。送信が通った回に `last_run_at`／`last_digest_at` を書く。あわせて **「残す」判断の記録**（`.jarvis_state/todoist_313_judgments.json`・未追跡）＝残すと答えた候補は題・期日・説明・ラベル・優先度・更新時刻が変わるまで再提示しない。close 了承は従来どおり `--apply --select`。digest に「同じ候補を N 日連続」の1行（`jarvis_todoist_313_judgment.py`） |
| 2026-11-24 | Todoist API の一時エラー（429/500/502/503/504・接続断・タイムアウト）は読み取り（GET）だけ自動で再試行（5s/15s/45s・最大4回・429は Retry-After 尊重）。close・期日変更・コメントの書き込みは二重実行防止のため再試行しない。11/23 20:00 の 502 落ちの対策（`jarvis_todoist_313_http.py`） |
| 2026-11-24 | **週の整理に一本化**（松野さん了承・Orca 項目50）。毎晩 20:00 の片付け3択（期日ずらし）を停止し、金曜 20:00 に A「済みました」（PR・Issue がすべて済み等の強い根拠だけ先に閉じる・7日戻せる `--undo`）と B「やめてもいいのでは」（21日動きなし → /313/bulk で 済み／やめる／残す。やめるも完了扱い・残すは4週）を1通 #consult。基準は `config/todoist_313_weekly.yaml`。実データ下見（11/24）は A 0件／B 15件：リンク付き8件はすべて保留（元タスクのリンク・【松野さん】の確認・マージ後の設定など）で B の「済み？」へ。runner は金曜以外は何もしない。launchd の入れ替え（Weekday=5）は Mac main 追従後にラスカル。315-B の 313 監視は週1（200h・空回り判定なし）に変更 |
| 2026-12-29 | 大佐決定（アイテム759）: 週の整理を「同時3件」の枠の中だけに／A は閉じずに「【完了確認待ち】」コメント（同じ根拠は重ねない・未読コメントがある物は対象外）／本人の「済み・やめる」は `cleanup_bulk.py reflect` が閉じる前に「【完了】本人回答…」を1行（書けなければ閉じない・重ねない） |

## 2026-12-20 判定ずれの修正

今週の9件の候補収集が正常に終わり選択待ちの通知は「判定: 🟡 判断待ち」。318 統合済みの旧片付け通知は変更しない。

## 2026-12-24 片付けの反映通知が 🔴 に見えていた（アイテム589）

`jarvis_todoist_cleanup_bulk.py reflect` の通知「🟢 Todoist の片付けを反映しました」は判定行を持たず、投稿部品（`jarvis_slack_webhook_post.py`）が #consult の既定で「判定: 🔴 要対応」を足していた（12/3〜12/24 の毎回）。/kpi/red に「313 Todoist の片付け」の赤が出ていた。直し: 見出しの先頭に 🟢／🟡／🔴 があれば投稿部品はその色で判定行を入れる。続く赤の集計（`jarvis_red_streaks.py`）も、自動で入った判定（理由の無い「要対応」等）が見出しの先頭の色と食い違う時は見出しの色で読む（過去の投稿も次の集計で直る）。同じ理由で「🟡 今週の9件を選ぶ準備ができました」も 🔴→🟡。313 の通知の文面は変えていない。
