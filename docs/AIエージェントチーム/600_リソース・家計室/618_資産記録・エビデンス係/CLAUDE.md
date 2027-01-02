# 資産記録・エビデンス係（618）

状態: 設計中。Phase 1–3を本番DB/非公開Storage/KURASHIFT/既存Mac実行コードへ反映し、画面と権限を確認済み。初回実画像取得と新しい実行記録の照合は次の依頼・定期実行で確認する。本番反映はdeploy_report.md、正常時報告と最新の保存状況はobservation_report.md。

正本: 本書（運用方針）／[flow.md](./flow.md)（現状と工程）／[output_spec.md](./output_spec.md)（トリガー・保存・画面反映）／[TASK.md](./TASK.md)（残作業）。

FlowForge（保存確認済み）: https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_fQRxeChymx2NZAzi70ppxMtb
社員具体化の入口: 非公開リポ project-GE-private の `エージェント指示_618具体化.private.md`（FlowForge の原文を含むため移した・2026-12-06。公開側の [エージェント指示_618具体化.md](./エージェント指示_618具体化.md) は置き場の案内だけ）。生成原文（`エージェント指示_FlowForge原文.private.md`）も非公開リポ。

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/618](https://jarvis-dashboard-amber.vercel.app/agent-team/618)。flow.json はまだ（[`flow.md`](./flow.md) の図が今の正）
- FlowForge は移行期間の参考・読むだけ: [flow_fQRxeChymx2NZAzi70ppxMtb](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_fQRxeChymx2NZAzi70ppxMtb)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

## 1. 目的と方針（2026-11-14更新）

数値の週次履歴をSupabaseに残し、必要な時に最新の資産証拠画像を確認できるようにする。松野さん指示により、毎回の画像保管・月別アーカイブ・12か月分の画像保管を必須にしない。以前の月次撮影方針はこの方針で置き換える。

## 2. トリガー

- 数値: 既存launchd `com.matsunoma.jarvis.portfolio-weekly` は毎日09:10 JST＋Mac起動。朝補完もあり。収集は週単位。GHAはcloud-only補助。
- 最新画像: 松野さんが音声・チャットで「最新の資産エビデンスを保存して」と声をかけた時。通常取得の正常画像をlatestへ更新してもよいが、画像だけのために毎回ログインしない。
- 未取得分の取り直し: 松野さんが報告やKURASHIFTを見て、音声・チャットで「未取得分を取り直して」と依頼した時に、その分だけ再取得する。
- 月次ジョブ新設は基本案から外す。共通ロックはPhase 2で実装、本番Macへ反映済み。

## 3. アウトプットと保存先

- 数値: 財務用Supabase `portfolio_snapshots` / `liquidity_snapshots`。口座×日付で保存。同日再取得は更新。画像なしでも数値記録の成功を判定する。
- 残高の「取れた時刻」（アイテム827 段5・2026-12-31〜）: `liquidity_snapshots.source_fetched_at`＝銀行から取れた時刻（Zaim の連携設定ページの最終更新）。無い行（過去の行）は時刻不明のまま書き換えない。書く側 `jarvis_liquidity_weekly.py` は取れた時刻が前回より新しい時だけ、その日付（JST）で書く。同じ時刻・時刻不明で同じ残高・更新中の口座は書かず、結果に `unchanged_source`／`unchanged_value`／`skipped_processing`／`newer_exists` を出して前回の行を読み戻す（未取得とは別）。読む側は view `liquidity_latest`（口座ごとの最新1行＋ freshness ＝ none／unknown／stale／fresh・`count_in_assets`）を読み、「◯/◯ 時点」を必ず出す。合計は `count_in_assets=true` だけ、「うち古い・時刻不明 N 口座」「未決 N 口座（合計の外）」を添える。新しい列と view が DB に無い間は、書く側・読む側とも従来どおり動く（migration `20270109_liquidity_source_fetched_at.sql` の適用後に有効。適用は大佐の了承後）。口座の追加（楽天3・SBJ）は非公開の手順（Mac の `~/.jarvis_reports/item822/`）で、読む側の切り替えが入ったあと。
- 最新画像: 同じSupabaseの非公開Storage `asset-evidence / 618/latest/{owner_uuid}/{scope}/{account_id}/{contract_key}/{view_key}.{a|b}.png`（本番適用済み）。正常参照は1組、更新用の2スロットを交互に使う。メタデータ `asset_evidence_latest`（本番適用済み）に撮影日時・基準日・パス・検証結果を持つ。
- 社員フォルダ: 仕様・手順・機密を含まない記録のみ。画像や残高明細をGit・Driveへ載せない。
- 古い画像・転記メモを今回の画面証拠に数えない。更新失敗は前回正常画像と撮影日を維持する。
- 既存OneDrive・debug画像はこの改定で移動・削除しない。詳細・更新途中の整合性はoutput_spec参照。

**Zaim の決まり（2026-11-30）**: 証券の増収・減収（評価の値動きメモ）は、スクリプト・手作業・エージェントのどれで登録しても必ず「集計に含めない（常に含めない）」にし、再読み込みで確認できなければ成功扱いにせず知らせる（登録は `zaim_money_create.py` を使う。詳細は 613）。

## 4. KURASHIFTへの反映・確認とJARVISの補助入口

数値の反映・確認先は既存KURASHIFT `/portfolio`。DBへの保存・読み戻し後に画面を再読込し、金額・基準日・未取得状況を照合する。DB保存済みでも表示を確認していなければ「KURASHIFT反映未検証」とする。

最新証拠はKURASHIFTの認証付き画面（`/portfolio/evidence`）で確認する。JARVISは最終更新・未取得状況とKURASHIFTへの入口という補助役。JARVIS状態カードの追加を、数値反映確認の必須条件にしない。金額をJARVISへ二重転記しない。KURASHIFTの保存確認欄と証拠画面はPhase 3で実装・本番反映済み。JARVIS補助カードは追加していない。

## 5. Slack報告（出口専用）

Slackの投稿・返信・リアクションは起動条件にしない。報告を見た松野さんの次の依頼は音声・チャットで受ける。317のSlack承認起動連携は本案から外す。

- #report: 数値DB保存・最新画像更新・KURASHIFT反映確認の結果をrunごと1件。画像未依頼は失敗ではない。
- #consult: 停滞・対象追加・認証手当てのまとめ。共通の「次／担当メモ／橋渡し」を末尾に付ける。
- #ops: 取得・保存・画面・通知の障害と是正結果。
- 最初の行に「618＋短い役割語」。金額・口座番号・画像・認証値・署名URLは送らない。認証付き閲覧画面への入口を案内する。実投稿・自動投稿の有効化は家ルールの明示了承に従う。

## 6. 既存資産と安全境界

数値: `scripts/jarvis_portfolio_weekly.py` / `launchd/portfolio_weekly_runner.sh`。撮影: `scripts/jarvis_purchase_asset_evidence.py`。銀行等: `scripts/jarvis_liquidity_weekly.py`。

対象は財務の口座・契約一覧と突合。SOURCE_LABELには処理名もあり、そのまま撮影対象にしない。振込・取引・解約・設定変更・振込認証・外部送付は行わない。本係では銀行IB・送金とその確認コードを実行しない（ログイン OTP は全ボット可・2026-12-02。送金・確認コードは617の範囲。2026-11-19〜 Jarvis・Codex が人了承のうえ実行）。秘密の値をMD・ログ・Slackへ書かない。Todoist完了はオーナー了承後。

## 7. 変更記録

- 2026-11-14: 新設、既存週次収集を618へ統合。
- 2026-11-14: Codexが実装・実機設定を照合し、現状と設計を分離。ローカルHTML図を作成。
- 2026-11-14: 松野さんの指示で数値DB履歴＋最新画像のみへ改定。保存先は財務Supabaseの非公開Storage案を選定。JARVISの表示要件を明記。仕様と図の更新であり、本番実装・Storage新設・外部送信は未実施。

- 2026-11-14: 02は音声・チャットの最新画像取得依頼、03は結果確認後の取り直し依頼と明確化。Slackは報告の出口に限定し、Slack承認起動・自動再試行を本案から除外。

## 8. 判断ログの記録・取得（2026-11-14）

共通DB owner_decisionsを再利用し、employee=618 / surface=asset_618（追加案）で判断・本人の理由・対象・今回だけ／次回基準・期限・runを追記する。今回だけの判断を次回へ持ち越さず、本人が明示採用した未取消の有効基準だけを実行前に取得・適用する。適用decision_idと結果をrun記録に残す。対象変更、未取得対応、基準変更で人の判断を明示。判断は音声・チャットで受け、Slackは出口専用。競合・読取失敗・記録未保存を黙って通さない。詳細の正本はoutput_specの判断ログ節。記録・取得の配線とsurface追加はPhase 2で実装・本番反映済み。

図の戻り線: 青破線は依頼があった今回の取り直し（03へ）、茶破線は採用基準を次回開始時に取得（05へ）。いずれも無条件の自動リトライを示さない。

2026-11-14: FlowForgeに18工程＋開始/終了の20ノード、サブフロー0で反映。18→03/05の戻り接続と全工程説明を確認し再読込。原文プロンプトと確定事項を付した実行用プロンプトを保存。設計の反映であり、実装・本番起動は未実施。

## 9. Phase 1実装（2026-11-14・ローカル確認済み）

読取専用の `scripts/jarvis_asset_618_report.py` を追加。既存収集結果とDBメタデータを照合し、数値の報告ok/参考値/未取得/エラー/未検証、DB基準日、今回書込未検証、KURASHIFT反映未検証、画像未依頼を区別する。Slack下書きを生成するが送信機能は持たない。新規AI API不要。操作と制限は [phase1_report.md](./phase1_report.md)。全体のPhase 2/3・本番組込は未実施。


## 2026-11-14：了承済みPhase 2のローカル実装

共通kernel排他、owner_decisionsのasset_618契約とreader/writer、採用・今回だけ・期限・取消・対象保留、適用IDと実行IDの追跡、既存週次/画像/worker経路の明示的な部分取り直しを実装。詳細と運用範囲は `phase2_report.md` が正本。
検証80件＋構文/差分チェック。実DBはSELECTのみ、618判断0件。本番未反映、DB書込・金融ログイン・Slack投稿なし。最新画像のStorage保存とKURASHIFT画面・読戻しはPhase 3。
銀行はliquidity_weekly単位、画像は既存9ステップ単位の再実行であり、一口座・一契約の完全分割とは区別する。既存の古い画像・転記メモは参考扱い。


## 10. Phase 3（2026-11-14・本番未適用）

数値の保存後読戻し、鮮度レシート、正常証拠だけの非公開保存、失敗時の前回正常画像維持、KURASHIFTの保存確認欄／最新証拠画面、所有者RLS・認証付き画像配信、照合結果とSlack下書きの区別を実装。詳細・実行者手順・制限・本番確認は [phase3_report.md](./phase3_report.md)。
検証148項目＋本番用ビルド成功。実DBは読取のみ。画像の正常性・名義・契約・元日付が判別できなければ確認待ち。保険・証券と銀行（paypay・sbi_net）の残高取得・画面撮影は Jarvis・Orca が実行者（`--executor orca`、2026-12-02〜。Codex 等は飛ばす）。銀行の取得器はログイン→撮影のみで、送金・IB の操作は人（617 の線は不変）。新テーブル・bucket・所有者登録の本番適用には運用地図の規定により明示了承が必要。


## 11. 本番反映（2026-11-14・了承済み）

PR #413をCI成功後にマージ。DB/非公開Storage/既存利用者1人の所有者登録/KURASHIFT/既存Mac実行コードへ反映し、認証付き画面・匿名拒否・未登録画像と旧runの未確認表示を確認。詳細は[deploy_report.md](./deploy_report.md)。実金融取得・OTP・画像登録・Slack投稿は未実施。次の実依頼/定期取得で新runを確認する。


## 12. 正常時も報告・保存漏れの観察（2026-11-14）

本人依頼で正常・変化なしでも保存状況を報告する方針へ変更。詳細は[observation_report.md](./observation_report.md)。数値保存28/29（今週23・古い5・未取得1）、手入力参考4、正常画像登録0をSELECTで確認。カード2件を除外、子どもSOVANIの対象漏れを修正。
2026-11-15に本人が#report宛・毎朝09:30 JST〜2026-12-12・正常時も・都度確認なしの継続投稿を了承。承認変数と期限を設定、初回run43662707341の送信とSlack着信を確認。期間後は自動延長しない。未登録画像を失敗と決めつけない。数値の書込・画像本体の閲覧・KURASHIFTの当該run照合は別々に確認する。初回金融取得はJarvis境界を守る。


## 13. Claudeでフローを見ながら確認（2026-11-15）

本人依頼でClaude Codeの `.claude/rules/matsuno-workflow-review.md` と同内容のMacユーザールールを設定。一般手順はハブ配下 `workflow-review/README.md`、社員別引継ぎは[claude_handoff.md](./claude_handoff.md)。図・工程・接続は `claude_flow.html/json/md`。
18工程の主体/実行者、判断ログの記録と取得、18→03/05の条件付き戻り矢印を維持する。工程14への日次観察は独立GHAで、取得runとの完了通知連結は未配線。HTMLは選択/作業状態/JSON出力の補助、実処理結果はrun/TASK.mdが正本。
Claudeチャット用のProject指示とArtifact素材も出力パッケージへ用意。Claudeチャット設定の保存・実描画やClaude Codeの新セッションでの読込は別確認で、資料配置だけで受領済みとしない。個別財務のフロー/引継ぎ `claude_*` は非公開データ扱い（public repoへcommitしない）。FlowForgeの内部コード/隠しプロンプトを再現したとはしない。
KURASHIFTは「資産」上部の「最新の資産証拠を見る」から `/portfolio/evidence` へ。本人ログイン/所有者確認を維持。

## Slack は異常の時だけ（2026-12-11 松野さん「報告を減らす枠組み」）

下の古い「定例は #report」の記載より、この節が優先。正常・0件・前回と同じ中身は投稿しない。1投稿5行まで。

- 2026-11-15 の「正常時も毎朝投稿」の了承はこの決定で置き換え。正常な日は投稿せず、全文は非公開バケットの `slack_draft.txt`。
- 投稿するのは確認処理の異常（DB・画像登録の読取失敗、未来日付）だけ。古い記録・未取得・未登録画像は異常にしない。
- 2026-12-11 松野さんの決定で、投稿許可を4週間延長（上限 2026-12-12 → 2027-01-09。投稿は異常の日だけのまま、期限後の自動延長なし）。
- 投稿の承認期限は repository variable `ASSET618_REPORT_UNTIL`（上限 2027-01-09）。期限後は異常でも投稿せず、workflow の失敗だけが残る。

## 松野さんの操作が要らない復旧待ちは #report に出さない（2027-01-02 アイテム889）

松野さんの決定: 通知は「判断・答え・対応」だけ。正常や済みの報告は #report に出さず、実行ログ・ダッシュボードに残す。

- 出ていた物: 12/28 07:02 の「618 bloomo の取得がログイン切れ…今日もまず9:10の回を待ちます。松野さんの操作は今は不要です」。元は 600室の🔴見張り `scripts/jarvis_600_red_alert_precheck.py` の `detect_618_sources`（規則4＝ログイン切れ）を、ラコが `red-alert-notify` の手順で #report へ出していた。
- 分け方（**操作が要るか**）:
  - 要る（今までどおり🔴）＝自動で戻す仕組みが無い取得元のログイン切れ・追加認証（OTP など）。自動で戻せるはずの取得元でも、猶予 `AUTO_RELOGIN_HOLD`（6時間）を過ぎて直らない時。
  - 要らない（出さない）＝自動で再ログインできる取得元（`AUTO_RELOGIN_SOURCES`＝今は bloomo のみ。`jarvis_mf_bloomo_balance.py` の `auto_relogin`）が、猶予の内で次の定例の再試行を待っている間。
- 出さない間も消さない: 台帳 `.jarvis_state/red_alert_ledger.json` に開いた控えとして残り、heartbeat の `yellow_ignored.auto_recovery_wait` に件数が出る（夜のまとめ・KPI が読む）。猶予内に直れば控えは「直った」で閉じ、通知は一度も出ない。
- 取得元を足す時は、自動で再ログインできる仕組みがあることを確かめてから `AUTO_RELOGIN_SOURCES` へ。

## 画像が登録されない原因と手順（2026-12-23 アイテム598）

- **原因1（主因）**: 週次の数値収集（launchd 09:10）は画像を撮らない。画像は「依頼 → 撮影 → 確認 → 登録」の別経路で、依頼が一度も無く、登録は0件・撮影フォルダも未作成だった。12/21 の partial（19件）は数値収集の内訳で、成功12・skipped7（ソニー6＋立花）。画像の失敗ではない。
- **原因2**: 撮影の失敗が `capture_failed` としか残らず理由が分からなかった。→ `capture_failed:<理由コード>`（site_maintenance／login_rejected／missing_env_credential／otp_not_completed／例外名）で残すよう修正。
- **原因3**: SBI証券の取得器が古いログインURL（ETGate の先頭ページにはログイン欄が無い）を使っていた。→ login.sbisec.co.jp へ。メンテナンス中は理由付きで止まる。
- **原因4**: アクサのログイン拒否表示を OTP 失敗と取り違えて報告していた。→ 拒否表示を検知して止める（再試行しない）。
- **未解決（外部・人の手当て）**: ソニー＝サイト側のサービス停止中。PayPay銀行・住信SBIネット銀行＝ログイン用パスワードが実行環境（.env.jarvis_private）に無い（銀行の鍵は意図して置いていない。画像を撮るか松野さんの判断）。アクサ＝12/23 のログインが拒否された（資格情報の確認が必要）。プルデンシャル＝手入力参考値のまま。

登録の手順（実行者 Jarvis／Orca・`--executor orca`）:
1. `jarvis_purchase_asset_evidence.py --only <対象> --executor orca --headless` で撮る（出力は ~/Library/Logs/jarvis_portfolio/asset618-capture/）。
2. `jarvis_asset_618_evidence.py --template <…/_capture_receipts.json>` で review manifest のひな形を出し、画像を見て名義・契約・正常画面・元日付を確かめてから validation／source_as_of／reviewed_by を埋める（ひな形のままでは登録されない）。
3. 同スクリプトを `--manifest … --owner-id <登録済みID>` でプレビュー → `--apply`。KURASHIFT `/portfolio/evidence`（本人ログイン）で確認。

## 値の基準日・種類と、失敗した物だけの取り直し（2027-01-02 アイテム844）

**手入力の値**（プルデンシャル・ソニー。プルデンシャルの自動取得は止めたまま）

- 入れる所は KURASHIFT の設定「保険の値の手入力」。1件につき、金額 `_JPY`・基準日 `_AS_OF`・種類 `_KIND`（解約返戻金／積立金／時価）・貸付の控除 `_LOAN_BASIS`（控除前／控除後／貸付なし）。貸付残高は金額と基準日だけ。
- `portfolio_snapshots` の列は足さない。`as_of`＝値の基準日、`source`＝`manual_value`、`note` の先頭＝`kind=…;loan=…;via=…`。作るのは `scripts/jarvis_asset_618_values.py`、読むのは `apps/trade-desk/lib/portfolioSnapshots.ts`（形を変える時は両方）。
- **基準日が無い値は保存しない**（結果は skipped と理由）。今日の日付で代わりに埋めない。
- 昔の `weekly_manual` の行は、日付が「保存した週」で、値の基準日ではない。消さずに残し、画面は「基準日不明・古い可能性」と出す。同じ口座に `manual_value` の行が入れば、そちらを使う。
- 「古い」の目安: 手入力は基準日から90日、自動取得は14日。
- アクサのサイトの値は、多くが積立金。解約返戻金とは書かない。控除後の値からは、貸付をもう一度引かない。
- ソニーの手入力は、サイトから取れない間だけ使う。自動取得の結果（skipped など）は成功に変えない。

**証券の内訳**（`securities_holdings.payload`）

- SBI: 各行に `asset_class`（fund／stock／unknown）、合計は `breakdown.fund_jpy`・`stock_jpy`・`unknown_jpy`。銘柄名ではなく、評価額÷（数量×単価）で分ける。
- あかつき: `breakdown.bond_jpy`・`deposit_jpy` と `deposits`。預り金は債券の評価額に足さない。読めない時は 0 ではなく空。

**失敗した時**

- 1つの保存が失敗しても、ほかの取得と保存は続ける（DB の容量・上限のエラーだけは全体を止める）。
- 同じ週の次の日の 09:10 の回で、失敗した物だけを取り直す。決まりは `scripts/jarvis_asset_618_retry.py`。
- **認証の失敗（ログイン・パスワード・確認コードなど）は自動で取り直さない**。人が直してから `--only <対象>`。
- ID とパスワードで直接入る取得元（保険・あかつき）は、通信や表示待ちの失敗と分かる時だけ、週1回まで。ほかは週2回まで。時間外・メンテナンスは同じ日の後の回でもよい。
- Zaim へ書く処理は、二重登録を避けるため、失敗しても自動では繰り返さない。

個人・法人を「合算」と「別々」で見せる案（未実装）: [個人法人_合算と別々_案_20270102.md](./個人法人_合算と別々_案_20270102.md)

## 人に渡す時に変える所

値はここに書かない（本物は `.env.jarvis_private` か GHA Secret。変数の名前の見本は `config/personal.example.env`、書き方の手本は `docs/人に渡せる作り_書き方の手本_20261212.md`）。

- 証券・保険・銀行のログイン … 相手の `.env.jarvis_private`。使う会社の分だけ（変数名は `scripts/jarvis_portfolio_weekly.py` と `scripts/jarvis_purchase_asset_evidence.py`。`BLOOMO_LOGIN_ID` など見本ファイルに未掲載の物がある）
- 見る会社の一覧 … 作った人の契約が前提。相手の契約に無い会社は外す
- 手入力の保険の値 … `PRUDENTIAL_*`・`SONYLIFE_*` の `_JPY`／`_AS_OF`／`_KIND`／`_LOAN_BASIS`。口座との対応は `scripts/jarvis_asset_618_values.py` の `MANUAL_PREFIX`
- 画像の保存先 … 非公開のバケット。相手の環境に作る
- 毎朝の報告の期限と了承 … 変数 `ASSET618_REPORT_UNTIL`。相手の了承を取り直す
- 止める … 変数 `JARVIS_PORTFOLIO_WEEKLY_DISABLE`
- まだ変数になっていない所 … `scripts/jarvis_portfolio_weekly.py`・`scripts/jarvis_asset_618_report.py` に本人・家族の呼び名が残る
- launchd のラベル名 … install スクリプトと plist に作った人の名前が入る。相手の名前に直す

## 入れる物の一覧

- Mac の Python 環境（runner の既定は `~/selenium_env/venv/bin/python`）と `supabase`・Playwright・Chrome
- Supabase（`JARVIS_SUPABASE_URL`・`JARVIS_SUPABASE_SERVICE_ROLE_KEY`）の資産の表と非公開バケット
- launchd: `launchd/install_portfolio_weekly_launchd.sh`（毎日 09:10）
- OTP を受ける端末と、本人が立ち会える時間
- 結果を見る画面（KURASHIFT＝`apps/trade-desk`）
