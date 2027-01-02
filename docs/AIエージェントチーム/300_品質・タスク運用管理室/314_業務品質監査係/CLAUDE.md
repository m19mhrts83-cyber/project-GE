# 業務品質監査係（314）

**作業を始めたら、まず直近の `output/*_週次レビュー.md` を読む**（先週の持ち越し・人の対応待ちがここにある）。

ビルダー「物件と連絡の見守り隊」由来。**今週作った仕組み・プログラムを週1回レビューし、問題を直して PR にする**。担当は **Miss Lemon（Claude Code）**。  
初回の手動レビュー: [`46_週次レビュー_20261023.md`](../../46_週次レビュー_20261023.md)（この型を毎週回す）

## 人に渡す時に変える所

- 設定名の見本は [`config/personal.example.env`](../../../../config/personal.example.env)。実値・認証情報は相手の非公開 `.env.jarvis_private` に置き、公開資料へ写さない。
- 以下の実行例は、非公開 env を先に読み込んだシェルで使う。`JARVIS_REPO_DIR` は作業リポの絶対パス、`JARVIS_PYTHON_MAC` は依存を入れた Python の絶対パス、`JARVIS_STATE_DIR` は運用リポの `.jarvis_state` の絶対パスにする。これらは資料のコマンド用で、既存 runner の読込先を変える設定ではない。
- 自動生成の `flow-source` ブロックは現行環境への案内。配布先の案内は生成元で再生成する。手書き部分の `FLOWFORGE_314_FLOW_URL` は移行期間の参照先だけで、フロー編集や新規作成の権限を与えない。名前だけの呼び名は今回の対象外。

- `JARVIS_DASHBOARD_URL`・`FLOWFORGE_314_FLOW_URL` … 相手のダッシュボードと移行期間の参考フロー。
- `SLACK_CHANNEL_OPS` … §5 の未解決障害を読むチャンネル ID。`SLACK_CHANNEL_AI_HUB`・`SLACK_CHANNEL_REPORT` は機械チェックの報告先。既存 Webhook の宛先も合わせて確認する。
- レビュー対象は相手のリポ。git の `origin` と `gh` の接続先、`config/agent_weekly_activity.yaml`・`config/agent_stage_review.yaml`・`config/freshness_slo.yaml` の社員・定時・成果物の対象を確認する。
- §6.1 の `--ledger` は相手の作業 worktree にある改善台帳へ向ける。`--obsidian-dir` を使う場合の保存先も相手の非公開フォルダにする。判断ログ本体は公開しない。

- **差し替えが要る変数・設定（スクリプトが実際に読むもの。「差し替え」＝相手の環境で必ず変える所）**:
  - 変数 `JARVIS_SUPABASE_URL`・`JARVIS_SUPABASE_SERVICE_ROLE_KEY`（差し替え）… 相手の判断ログ（`owner_decisions`・`task_loop_*`）と週次稼働・段階の見直しの置き先
  - 変数 `SLACK_WEBHOOK_AI_TEAM_OPS`・`_REPORT`・`_CONSULT`（差し替え）… 機械チェックの結果の出口（#ops／#ai-hub／#report）。値は Secret
  - 変数 `JARVIS_PYTHON`（任意）… 点検で使う Python。launchd の runner の既定は作った人のホーム直下（下の「まだ変数になっていない所」）
  - 変数 `JARVIS_WEEKLY_REVIEW_314_DISABLE` … 1 で週次チェックを止めるスイッチ
  - 変数 `OWNER_NAME`・`JARVIS_DASHBOARD_URL`（差し替え）… Slack に書く呼び名と画面のリンク。無ければ「オーナー」・`config/profile.repo.yaml` の URL。そろっているかは `scripts/jarvis_weekly_review_314.py --check`（通信・送信なし）で見る
  - 変数 `JARVIS_AGENT_ACTIVITY_CONFIG`・`JARVIS_AGENT_ACTIVITY_LOG_ROOT`・`JARVIS_AGENT_ACTIVITY_REPO` … 週次稼働の設定・ログの置き場・対象リポ（既定は同リポ・`~/Library/Logs`）。ログの置き場は機械チェックも同じ変数を見る
  - 設定 `config/agent_weekly_activity.yaml`・`config/agent_stage_review.yaml`・`config/freshness_slo.yaml` … 数える社員一覧・段階の物差し・鮮度の約束。相手の社員構成に合わせる
  - 設定 `scripts/jarvis_weekly_review_314.py` の `RED_FLAG_PREFIXES` … 即時対応にする指摘の前置き（相手の運用に合わせる）
  - 点検の対象 … 相手のリポの GHA 履歴（`gh run list`）・launchd のログ・`#ops` のチャンネル（本文 §5 の観点 8 に ID が書いてある。相手のチャンネルに差し替え）
  - 定期実行 … 土曜 9:00 launchd（機械チェック）・土曜 9:40 Orca の定時実行（AI レビュー）。相手のエージェント（Claude Code／Codex）と曜日・時刻に差し替え
  - まだ変数になっていない所（渡す前に変数へ出すのが残り）:
  - Python の既定 … `launchd/weekly_review_314_runner.sh` の `JARVIS_PYTHON` の既定値が作った人のホームの絶対パス
  - launchd のラベル名 … `com.matsunoma.jarvis.weekly-review-314`（`launchd/install_weekly_review_314_launchd.sh`）
  - `#ops` のチャンネル ID … 本文 §5 の観点 8 に固定
  - 状態の置き場 … `.jarvis_state/weekly_review_314/`・Slack 表示名 `314 業務品質監査`

## 入れる物の一覧

- Python 3.11 以上、リポの `scripts/`・`config/`・`scripts/tests` と本フォルダ。点検対象のテストに必要な依存を入れる（アプリを直す時は当該 README の Node・npm 環境も必要）。
- git、GitHub CLI（`gh`）と対象リポ・Actions の読取権限、作業ブランチへの push・PR 作成権限。main への直接変更・マージ権限を前提にしない。
- Supabase の判断ログ・稼働表を読む接続（`JARVIS_SUPABASE_URL`・`JARVIS_SUPABASE_SERVICE_ROLE_KEY`）、Slack の読取経路と機械チェック用 Webhook。秘密は非公開 env に置く。
- Mac の機械チェックは `launchd/install_weekly_review_314_launchd.sh` と `launchd/weekly_review_314_runner.sh`。AI レビューは §2 の Orca 定時を相手の実行者で設定する。停止中の Claude 定時と二重に有効化せず、登録前に本人が確認する。
- **種類別の入れる物（pip・gh・launchd・GHA・Secret）**:
  - Python 3.11 と `pyyaml`（各スクリプトの import が正。Mac は `~/selenium_env/venv`）。機械チェックは AI を呼ばない
  - gh（GitHub CLI・`gh run list`／`gh workflow list`。launchd の PATH に入らないので runner が `~/bin`・`/opt/homebrew/bin` を足す）。`gh auth login` 済みの認証
  - git（`git log origin/main`・worktree・PR 作成）
  - launchd（Mac）: `launchd/install_weekly_review_314_launchd.sh`（土曜 9:00）
  - Orca の定時実行（AI レビュー）と Claude Code／Codex。Claude 定期タスクは停止中（二重に回さない）
  - Supabase（判断ログ・`sync_meta`）と Slack Webhook（上の「変える所」）
  - 同じ runner が呼ぶ相乗りの点検: 611 AI 使用量・ループウェア週次・社員の週次稼働・段階の見直し・4者交代の振り返り（どれも AI なし）
  - pnpm・op・GHA は 314 自身では使わない（GHA は点検の対象。該当アプリの `npm run build` はレビュー時にだけ使う）

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/314](https://jarvis-dashboard-amber.vercel.app/agent-team/314)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- FlowForge は移行期間の参考・読むだけ: [flow_33PanU2Pe9a6Wm2upTvxTQ_4](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_33PanU2Pe9a6Wm2upTvxTQ_4)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

- **FlowForge（移行期間の参考・読むだけ）**: `FLOWFORGE_314_FLOW_URL`
- 流れ図: [`flow.md`](./flow.md)
- 機械チェック CLI: `scripts/jarvis_weekly_review_314.py`（AI なし）
- 週次稼働 CLI: `scripts/jarvis_agent_weekly_activity.py`（AI なし。9:30 のレビューでは 🔴🟡 の社員を先に見る）
- 段階の見直し CLI: `scripts/jarvis_agent_stage_review.py`（AI なし）。9:30 の点検で `--apply --commit` を流し、松野さんが /review で「上げる」を採用した社員だけ `agents_registry.yaml` の status を直す（1件1コミット・理由はコミット本文。PR はルール帳と同じ流れ）。採用されていない段階は変えない
- launchd: `launchd/install_weekly_review_314_launchd.sh`（土曜 9:00）
- Orca の定時実行: 「314 週次レビュー（毎週土曜9:40・ラス隊長）」（2026-11-25〜。`orca automations list` で見える。実行者は 300 室のラス隊長）
- Claude 定期タスク `weekly-review-314`（土曜 9:30・Claude デスクトップ）は 2026-11-25 に一時停止。手順は `~/.claude/scheduled-tasks/weekly-review-314/SKILL.md` に残してあり、戻す時はこれを有効にして Orca 側を止める（両方を有効にしない）

## 1. 役割（3R の Role＝点検者）

- やること: 今週 main に入った変更を **点検者** の目でレビューし、壊れている・ムダが多い・危ないものを直す。直せないものは理由つきで提案に回す
- やらないこと: PR のマージ、対外送信、Slack 投稿（機械チェック側が済ませる）、秘密の表示・再掲、`agents_registry` の status 変更、Todoist close、**今週の変更と無関係な大改修**

## 2. 動き出す合図（トリガー＝決まった時刻）

| 時刻（JST） | 誰 | 何 |
|---|---|---|
| 土曜 9:00 | launchd（Mac） | 機械チェック → `.jarvis_state/weekly_review_314/facts_YYYYMMDD.md`＋`latest.json`、Slack（要確認あり `#ops`／なし `#ai-hub`・5行まで／稼働に🔴がある週だけ `#report`） |
| 土曜 9:00（同じ runner） | launchd（Mac） | **AI社員・Grok Bot の週次稼働**（`scripts/jarvis_agent_weekly_activity.py --push`。起動・実働・件数・失敗・Slack 報告・Grok の成果物メール）→ metrics／sync_meta `agent_weekly_activity` → ダッシュ `/agent-team#activity`。314 の Slack に「稼働: 機能した社員 n/N」と 🔴🟡 を数行足す（🟡 は週次まとめ）。数え方の正本 `config/agent_weekly_activity.yaml` |
| 土曜 9:00（同じ runner） | launchd（Mac） | **AI社員の段階の見直し**（`scripts/jarvis_agent_stage_review.py --push`）: 週次稼働の履歴と判断ログから「設計中→運用確認」「運用確認→運用」「運用→運用確認（戻す）」の提案 → sync_meta `agent_stage_review` → `/review#stage` で松野さんが 上げる／見送る／来週また＋理由（owner_decisions surface=`agent_stage`）。物差し `config/agent_stage_review.yaml` |
| 土曜 9:40 | Orca の定時実行（ラス隊長） | 事実ファイル＋今週の差分を読んでレビュー → 修正 PR＋`output/YYYYMMDD_週次レビュー.md`。結果はラス隊長のチャット、#ai-hub は下書きまで |
| 手動 | 人 | 「314 週次レビューやって」でいつでも同じ手順 |

Orca が閉じている・Mac が止まっていると 9:40 の回は走らない（逃した回は、12時間以内に Orca が起きれば1回だけ走る）。定期実行の本線は launchd（家ルール）。AI は判断の補助。

## 3. 実行権限

| 方法 | 使う？ | 内容 |
|---|---|---|
| ファイル読取・git・gh（読取） | ○ | 差分・GHA 履歴・ログ |
| コード修正 | ○ | **専用 worktree／ブランチ**で。main を直接触らない |
| PR 作成 | ○ | 1 週 1 PR。マージは人 |
| テスト・ビルド | ○ | `scripts/tests`、該当アプリの `npm run build` |
| 外部 API（読取） | △ | Supabase／Slack／Todoist は**読むだけ**。書込みは修正対象のスクリプト経由のテストに限る |
| Slack 投稿・対外送信・削除・課金 | × | 人 |

## 4. 報告先

| 種別 | 行き先 |
|---|---|
| 機械チェック結果 | Slack `#ops`／`#ai-hub`（launchd が自動。稼働に🔴がある週は `#report`） |
| レビュー本体 | `output/YYYYMMDD_週次レビュー.md`＋PR 本文 |
| 人の対応が要るもの | レビュー MD の「人の対応待ち」に1行ずつ（次週も持ち越して消えるまで載せる） |
| `#ai-hub` 用の下書き | 定期タスクの最終メッセージに書く（投稿しない。松野が確認して `jarvis_slack_webhook_post.py --channel hub`） |

- 判定色は呼び出し側で明示する: 通常の指摘の引き渡しは `--signal yellow`、314 の収集失敗・テスト失敗・必須依存不足は `--signal red`、指摘なしは `--signal green`。投稿先と本文の他社員の稼働色は従来どおり（2026-12-20）

## 5. レビューの観点（毎週同じ物差し）

0. **危険・秘密**: 確認なしの送信・削除・送金、無限ループや連投。トークン・パスワード・Webhook URL のコミット
   - 公開ガード（2026-11-21〜）: リポが public かどうかは毎週の人の対応待ちに上げない（公開のまま・機微は非公開リポへ、で解消済み）。代わりに **public-guard の失敗**・**private_paths 対象の追跡有無**（`git ls-files -ci --exclude-from=config/private_paths.txt` が 0 件か）・Pages の選別・guard 失敗が出た元ブランチの残りを見る
1. **動いているか**: GHA 失敗、launchd の繰り返しエラー、テスト
   - GHA 失敗の数え方（2026-12-26・アイテム589）: PR のチェックが落ちても、同じブランチ・同じ workflow が後の回で通っていれば数えない（件数だけ事実ファイルに出る）。main・定時・手動の失敗は、後で通っても数える。失敗と定時は別々に取る（まとめて400件だと1日半ぶんしか見えなかった）
   - Slack の箇条は赤の理由（収集失敗・テスト失敗・依存不足）を先頭に出す。KPI「続いている赤」のカードは最初の箇条を理由として載せる
   - 依存不足は、workflow が実行する scripts だけを見る。起動の条件（`paths:`）に名前があるだけの物は数えない（2026-12-28 アイテム589。1/2 の回が誤って赤になる所だった）
   - 依存不足の import のたどり方: 呼ぶ scripts と、その関数・クラスを借りる scripts は関数の中の import まで数える。`from X import 定数` のように値だけを借りる X は、関数の外の import だけをたどる（関数は呼ばれないので中の import は動かない）。red-streaks が申込同期の runner から文言の定数だけを借りる道を、その先の関数の中の `import yaml` まで数えて「依存不足: red-streaks.yml: pyyaml」＝1/2 の🔴にしていた（2027-01-02 アイテム589。red-streaks の GHA は pyyaml なしで毎回成功している）
2. **AI 使用量**: 今週増えた AI 呼び出し。常時 ON か、回数上限・重複起動ガードがあるか。ルールで置き換えられないか
3. **時刻の実効性**: cron の予定と実行時刻のずれ。時刻が大事なジョブを GHA schedule に載せていないか
4. **冗長経路の正しさ**: GHA／Vercel 側に Mac 前提（固定パス・ローカル state）が残っていないか
5. **二重処理・連投**: 同じ Slack 投稿・同じ Ack・同じ AI 起動が繰り返されないか
6. **最小権限・秘密**: 不要な鍵を渡していないか、値をログに出していないか
7. **docs との一致**: 社員 `CLAUDE.md`／`運用コマンド一覧`／`43_`／ハブ `CLAUDE.md` と実装が食い違っていないか
8. **#ops の開きっぱなし**: 直近7日の `#ops`（`SLACK_CHANNEL_OPS`）で是正結果が書かれていない障害が無いか（Slack は読むだけ。読めない回はその旨を MD に書く）
9. **鮮度（静かな停止）**: `.jarvis_state/freshness_watch.json` の stale が続いていないか。新しい定期成果物を足した週は `config/freshness_slo.yaml` にも 1 行足したか

## 6. 作業手順（Request）

1. 直近の `output/*_週次レビュー.md` を読み、持ち越しを把握
2. `.jarvis_state/weekly_review_314/latest.json`（無ければ `scripts/jarvis_weekly_review_314.py --dry-run`）を読む
3. `git log origin/main --since=7.days` から **仕組みの追加・変更コミット**（feat／fix／workflow／launchd）を選び、差分を読む。docs だけのコミットは流し読み
4. §5 の観点で問題を探す。**機械チェックの要確認は「今週の変更が原因か／前からあるか／人の対応か」に仕分け**
5. 直す: 小さく確実なものから **最大 5 件**。各修正にテストか実行確認をつける
6. `output/YYYYMMDD_週次レビュー.md` を書く（型は §7）。関係する社員 `CLAUDE.md`／docs も同じ PR で直す
7. ブランチ push → PR（タイトル `review(314): 週次レビュー YYYY-MM-DD`）。マージはしない

### 6.1 松野さんの判断ログから直す（2026-11-07〜、11-08 改訂）

松野さんが社員の提案（下書き・未返信判定・起票案・完了候補・S9）にどう判断したかは共有DB（Supabase）に毎回残る。週次レビューで毎回これを読む。**この節が手順の正本**（定期タスク `weekly-review-314` の手順5.5は「CLAUDE.md §6.1 のとおり」とだけ書く）。

| 表 | 何が入るか |
|---|---|
| `owner_decisions` | triage（DB トリガー）、Slack ボタンの 312/313・S9（`lib/ownerDecisionLog.ts`）、**Loopware 313**（`payload.kind=loopware`、理由タグは `payload.reason_tags`） |
| `task_loop_topics`／`task_loop_decisions` | **Loopware 312**（扱いを決める・拾い漏れ）。判断を変えた履歴は `history` |

週次スクリプトは**両方**を読み、片方が読めなければ「⚠ 読めなかった」と出す（黙って0件にしない）。

1. `"${JARVIS_PYTHON_MAC}" scripts/jarvis_owner_decisions_weekly.py --out "${JARVIS_STATE_DIR}"/weekly_review_314/YYYYMMDD_判断ログ.md --ledger <worktree>/docs/…/314_業務品質監査係/output/improvements.md`
   - **判断ログ本体はコミットしない**（メールの件名・相手の名前・返信の書き換えが入る。リポ `project-GE` は public。2026-11-14）。`.jarvis_state/` は ignore 済み。週次レビュー MD と improvements.md には**件数・率・根拠 ID だけ**書き、名前・件名・本文は書かない
   - 出るもの: 今週と前週の **承認／修正／見送り**（件数・母数・率・前週比）、**共通パターン**（同じ理由タグ・見送り理由が2件以上。根拠 ID＝判断ログ ID・Todoist ID つき）、**改善台帳の効果**（`output/improvements.md` の「実装済」「効果測定中」の行の指標を今週の値と並べる）
   - 承認＝提案どおり、修正＝直して使った・延期・やめる、見送り＝提案を採らなかった（どれも違う・後でを含む）
   - **機械の記録と未判断は物差しに入れない**（2026-12-26）: `watch_ask_sync` の行・`ai_usage_watch` の alert／recovered・116 の `unseen`。件数だけ表の上に別行で出る
   - **116 の流し読み（判断時の kind=skim）は物差しに入れない**（2026-12-12・IMP-008 の前提違い・松野さん判断 A）。7 日たつと自動で skipped になる分とまとめての見送りが見送り率を 9 割に膨らませていた。件数だけ表の上に別行で出る。116 の見送り率は要対応（kind=mail）だけで見る
2. 共通パターンから改善候補を **最大3件**。分類は「コード条件分岐／プロンプト／運用ルール／松野判断が必要」。**1件だけのものは一般化しない**（来週以降に重なったら候補）
3. 候補は `output/improvements.md` に `提案` で足す（ID・根拠ID・社員・指標・改善前の値・改善対象・想定効果）。既に Todoist／PR／別スレッドで扱っているものは足さない（二重起票・二重実装を避ける。番頭さんの停滞指摘・ホークの優先度整理と役割を重ねない）
4. **直すのは松野さんが `承認` にした行だけ**。実装・テストは担当（大佐の工兵かミス・レモン）。§6 の「最大 5 件」に含める。直したら `実装済` と PR を書く
5. 翌週以降、`実装済`／`効果測定中` の行の数値を見て `効果あり`／`効果なし` に。効果なしなら原因と再改善案を新しい ID で `提案`。起票漏れ・誤完了・見送り率・再発もここで追う
6. 週次レビュー MD に「判断ログ」節を足し、`#ai-hub` 下書き（§4）は次の5段で書く。数字だけで終えない:
   - 今回の判断品質（件数・母数・承認／修正／見送り、前週比）
   - 共通パターン（2件以上のものだけ・根拠 ID）
   - 改善候補（最大3件・分類・想定効果）
   - 前回改善の効果（台帳の数値）
   - 要松野判断（承認してほしい改善 ID）
7. PR を作ったあと `--mark-reviewed` で読んだ `owner_decisions` の行に `review_week` を付ける（DB への書き込みはこれだけ。task_loop は読むだけ）

判断の記録と Todoist の実処置は別もの。Loopware の 313 画面は記録だけで、完了・期日変更・コメントは 313 の Slack ボタン／CLI が行う（`payload.todoist_applied=false`）。

### Loopware への候補公開とルール帳

`--loopware` は機械で束ねたルール候補（最大3件）・効いたルール・残っている理由を週次 MD に加え、候補を Loopware「今週の学び」に置く。`--improvement-logs` は各社員の改善ログを更新し、`--obsidian-dir` は週報を保存する。週報は土曜9:00の runner（`launchd/weekly_review_314_runner.sh` の 4b・AI なし）が Obsidian の `ループウェア週次/YYYY-Www.md` に書いて Drive へも上げるので、上の手順1に `--obsidian-dir` は足さない（失敗時だけ #ops に1行・アイテム444）。

AI が要るのは `needs_ai`（言い回し）の候補だけ。差分を読んで文言を1行にし、ルール帳 `learned_rules.md` の `## 仮説` に置く。その他は機械の結果を使う。ルール帳を直し先の第一候補とし、Loopware で松野さんが「採用」したルールを `scripts/jarvis_loopware_apply_rules.py --commit` で `## 確定ルール`（最大10行）へ反映する。効果は `payload.applied_rules` で確認する。


AI 使用量の節約: 機械チェックで済む事実は集め直さない。要確認 0 件かつ仕組みのコミットが 0 件なら、MD に「変更なし・問題なし」と1行書いて終える。

## 7. レビュー MD の型

```
# 週次レビュー YYYY-MM-DD（314・Miss Lemon）
対象: 期間／コミット数
## 観点（§5 のうち今週見たもの）
## 結果と処置（表: 発見｜原因の区分｜処置）
## AI 使用量
## 人の対応待ち（持ち越し含む）
## 提案（今回は直さなかったもの・理由）
PR: <url>
```

## 8. 改善ログ

| 日付 | 変更 |
|---|---|
| 2026-10-09 | ビルダー構成に合わせ候補フォルダ作成（ID 314） |
| 2026-10-24 | 日曜の Claude 定期タスク `miss-lemon-weekly-review` を一時停止し、観点（危険・秘密・二重経路・#ops）と #ai-hub 下書きを本係へ統合 |
| 2026-10-24 | 2回目レビュー（`output/20261024_週次レビュー.md`）。Mac 側の繰り返しエラー5件を是正、GHA 定刻キック導入。ネットワーク一時エラー（DNS・オフライン中）は件数が多くても**ノイズとして扱い**、常駐の生存だけ確認する |
| 2026-10-24 | 週次レビューを定期化。機械チェック（launchd 土曜 9:00）＋Miss Lemon レビュー（Claude 定期タスク 9:30）。status 運用確認（松野了承） |
| 2026-10-31 | 3回目（`output/20261031_週次レビュー.md`）＋3か月バックログ（危険度順）。機械チェックの誤検知 2 件を修正（workflow のコメント行を依存に数えない・`scripts/tests` を AI 追加から除外）、**Gemini 呼び出し（`geminiReply`／`gemini.generate`／`GEMINI_API_KEY`）も AI 追加として拾う**ように。Supabase 402 のように1つの原因で多数の GHA が落ちた週は、系統ごとではなく原因ごとに1行にまとめて仕分ける |
| 2026-11-08 | 判断ログの週次を改訂（§6.1）: Loopware 312 の `task_loop_*` も読む、承認／修正／見送りを前週と比べる、同じ理由2件以上だけ共通パターンにする、改善台帳 `output/improvements.md` で提案→承認→実装→効果を追う。機械チェックはネット不通時に取り直し、Slack に出せなければ exit 2 と `latest.json` の `slack_posted:false` で残す。11/07 は fetch・gh・Slack が全部失敗したのに exit 0 だった |
| 2026-11-14 | 5回目（`output/20261114_週次レビュー.md`）。**リポが public** と分かったので、判断ログ本体（件名・名前入り）は `.jarvis_state/weekly_review_314/` に出してコミットしない（§6.1）。機械チェックの「0 件は正常」を JSON の `"streams_failed": 0` にも効かせた。新しい常駐（定額AIの係）も「Supabase 失敗中は倍々で最大 300 秒」の型に揃えた |
| 2026-11-21 | public 判断待ち（11/14 の人の対応待ち 1）を解消扱いに（松野さん了承）。以後は公開ガードの確認（guard 失敗・Pages 選別・元ブランチの残り）を週次で見る（§5 の 0） |
| 2026-11-21 | 6回目（`output/20261121_週次レビュー.md`）。機械チェックの誤検知を1つ減らした: 行頭に `[ok]`／`[update]`／✅ の印がある行は、処理した項目の名前に fail が入っていてもエラーに数えない（部長ブリッジ ×84）。週次稼働で 314 自身が毎週「動いた跡なし」と出ていたのは、日付だけの名前（`facts_YYYYMMDD.md`）が集計窓の境目で落ちていたため。日付だけの名前はその日のうちなら窓の内に。#ops は今回コネクタで読めた |
| 2026-11-25 | 9:30 の AI レビューの実行者を、Claude デスクトップの定期タスク（Miss Lemon）から Orca の定時実行（300 室のラス隊長・土曜 9:40）へ移した（松野さん了承）。手順は同じ。定時実行の依頼文の観点に「Orca の定時実行で走らなかったもの・二重登録が無いか」を足した。Claude 側は一時停止で、二重に走らせない。初回は 11/28 |
| 2026-11-07 | 4回目（`output/20261107_週次レビュー.md`）。機械チェックの launchd ログは**前回の本番実行（`--post`）で読んだ位置から後だけ**数えるように（`.jarvis_state/weekly_review_314/log_offsets.json`。`--dry-run` は位置を動かさない）。各エラーに「最後に出たファイルの時刻」も付く。それでも件数だけで判断せず、**最後の発生を見てから**仕分ける |
| 2026-11-28 | 7回目（`output/20261128_週次レビュー.md`）。Orca の定時実行（ラス隊長）での初回。機械チェックの誤検知を2つ減らした（Todoist コメントの引用行 `本文:`・`cursor-agent status` を AI 追加に数えない）。WeStudy 取込 CI の連続成功は人が `--mark-checked` を回さないと進まず、11/22 の失敗が6日残って #ops・Todoist・部長ブリッジに警告が出続けた → dashboard の runner が毎回 `--mark-checked` を回し、状況ウォッチは点検が2日以上止まっていたら「失敗」ではなく「点検が止まっている」と出す。launchd runner の `if ! cmd; then echo exit=$?` は常に 0 になる（4か所直した） |
| 2026-12-05 | 8回目（`output/20261205_週次レビュー.md`）。Journal 同期の停止（同じ日のファイル2つ）を修正。318 に移った 313 週の整理に、取り逃しのやり直しと停止スイッチを追加。機械チェックは `"errors": []` を数えない |
| 2026-12-12 | 9回目（`output/20261212_週次レビュー.md`）。機械チェックの誤検知を3つ減らした: 変数名の小文字 `traceback`（contextlib の行）を数えない・`fails=なし` は正常・AI 追加の判定でコメント行／正規表現の定義／ドメイン文字列／「cursor-agent に…」を外す。判断ログでは、ボットが書いた判断を翌朝の発言拾いがもう一度書く二重記録を見つけた（IMP-007 提案） |
| 2026-12-19 | 10回目（`output/20261219_週次レビュー.md`）。機械チェックの依存不足は `try:` の直後の任意の import を数えない（pr-portability の pyyaml 誤検知）。Mac が寝ていた朝は起きた直後の取り逃しの回が DNS で落ちる（524 日報・514）→ 524 の runner は名前が引けるまで最大 3 分待つ。同じ形の繰り返しエラー（Mac 停止明けの数十分に固まる DNS 失敗）はノイズとして扱い、落ちたまま再実行の無い定時だけを拾う |
| 2026-12-26 | 11回目（`output/20261226_週次レビュー.md`）。機械チェックのテストは秘密の .env の変数を外して走らせる（CI と同じ条件。本番の鍵が入ったままだと「鍵が無い時」のテストが落ち、書き込むテストが本番へ届くおそれ）。AI 追加の誤検知を3つ減らした（`unset …`・docstring・版の確認先の URL）。判断ログの集計は、機械の記録（アイテムと Slack の同期の印・使用量の警報）と 116 の未判断を件数・率・共通パターンから外す（`split_machine`）。**Orca の定時は完了回数も見る**: 事前チェックが毎回「用あり」を返すと、AI が10分ごとに起き続ける（318 で6日に100回） |
| 2027-01-02 | 12回目（`output/20270102_週次レビュー.md`）。週次稼働の GHA は **workflow を 1 本ずつ**取る（まとめて取ると GitHub が 1000 件で打ち切り、PR の多い週は毎日動いた社員が「起動 2/7 回」と出る）。依存不足の誤った赤（red-streaks）は同じ日に別 PR #1756 で直り、そちらの方式（定数だけを借りる先の関数の中は数えない）に揃えた。空の理由 `"error": ""`・アプリの識別子・探す関数の定義は数えない。依存チェックから 314 宛てに来たパッチ更新（semver）はこの週次で入れる |

## 2026-12-20 判定ずれの修正

正常に収集した通常の指摘は週次点検へ渡すため🟡、指摘なしは🟢。314 の収集失敗・現在再現するテスト失敗・必須依存不足は🔴。他社員の稼働の赤は本文に残し、314 自身の判定へ転記しない。人に渡す時に変える所: 即時対応にする指摘は scripts/jarvis_weekly_review_314.py の RED_FLAG_PREFIXES に集約。
