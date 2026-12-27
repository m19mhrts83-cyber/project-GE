# SQLite → Supabase ミラー（適用済み）

SQLiteを正本に残す。001とAPI設定は2026-12-26に本番へ適用済みで、初回の全件コピーと件数照合も済んでいる。写しは毎朝10:30の日次に組み込んである。001は再適用しない。本番スキーマ/API/権限/launchdを今後変える時は、変更ごとに大佐の可否を得る。コードの既定は無効のままで、非公開設定で有効にした環境だけが送る。既存の夜間バックアップActionsには触れない。

## 適用した物

- [001_mirror.sql](sql/001_mirror.sql): 新しいearningsだけに24表、証拠保護トリガー関数、2ビュー、索引、RLSと権限。新規schema専用で、既にearningsがあれば安全側で失敗する。既存schemaを上書きしない。
- [002_verify.sql](sql/002_verify.sql): 適用後の権限/RLSの読取検査。
- API設定: 組織Kamiooya（Pro）の **jarvis-dashboard** で、Data APIのExposed schemasの**既存の一覧を維持したままearningsを1つ追加**した。他の公開schema・検索パス・DB/ロールは変更しない。kamiooya-qa-tokyoには接続しない。
- 公式[カスタムschema手順](https://supabase.com/docs/guides/api/using-custom-schemas)（2026-12-26確認）とは異なり、anon/authenticatedへGRANTしない。全24表にENABLE/FORCE RLS、ポリシーなし。schema/table/view/functionのPUBLIC/anon/authenticated権限を明示的に剥がし、service_roleだけに必要なSELECT/INSERT/UPDATE/EXECUTEを付ける。DELETEは付けない。ビューはsecurity_invoker=true、関数もSECURITY INVOKER。

本番適用を自動実行するコードはない。SQL Editorなどの管理操作は別途承認された人/担当が行う。直接Postgresの接続文字列、BANTO_SUPABASE_WRITE_TOKEN、SUPABASE_ACCESS_TOKENを使わない。CIのPostgres接続先はlocalhostの架空DBのみ。

## 設定と順序（適用時の手順。別の環境へ入れ直す時の控え）

現在の本番では1〜5を実施済み。以下は繰り返さない。

1. 対象プロジェクト名・組織・refと既存のExposed schemasを担当者が画面で照合し、変更前一覧を非公開に控える。
2. 001を承認された手順で適用し、earningsをAPIへ追加、002で検査する。anon/authenticatedでテーブル/ビュー/RPCへ到達できないことをRESTでも確認する。
3. `requirements-mirror.txt` を既存の永続Pythonへ追加する。日次venvへのインストールとruntime再登録には承認が要る（本番は2026-12-26に実施済み）。
4. 非公開 `daily_sources.private.json` に次を追加する。expected_project_refには担当者が承認済みの実refを入れる。公開の見本値のままでは実プロジェクトへ送れない。

```json
{"supabase_mirror":{"enabled":false,"approval_ref":"approval-record-reference","expected_project_ref":"fictionalproject"}}
```

見本は無効の状態。有効化は承認後にenabled=trueへ変更する（本番は有効）。資格情報は環境優先、なければ指定の非公開secrets-fileの **JARVIS_SUPABASE_URL / JARVIS_SUPABASE_SERVICE_ROLE_KEY / JARVIS_SUPABASE_PROJECT_REF** だけを読む。URLホスト/ref/expected_project_refの一致とservice roleの鍵の形を確認する。環境名の値や接続先をログに出さない。対象名/refの対応は管理画面での人の照合が必要。

5. ローカルdry-run → 初回copy → RESTの件数/参照試験 → 許可されたruntime更新の順で進む。コマンドはscriptsを作業ディレクトリとし、出力は非公開だけへ保存する。

```sh
PYTHONPATH=. python -m stock_fx_backtest.earnings.mirror dry-run --out "$HOME/.jarvis_reports/earnings_db/mirror-dry-run.json"
# 以下は適用承認・設定後だけ
PYTHONPATH=. python -m stock_fx_backtest.earnings.mirror sync --apply \
  --config "$HOME/.jarvis_state/earnings_db/daily_sources.private.json" \
  --out "$HOME/.jarvis_reports/earnings_db/mirror-copy.json"
```

日次はSQLiteのrunがコミットされた後に同じ同期を呼ぶ。Supabaseが失敗してもSQLiteを取り消さず、日次要約の1行とprivate mirror/last-result.jsonに固定エラーコードだけ残す。enabled=falseでは資格情報を読まず、SDKも接続しない。SQLiteからの削除をクラウドへ伝播しない。

## 差分・再試行・成功固定

SQLiteの整合したメモリsnapshotを走査し、各主キー/行のハッシュを非公開checkpointと比較する。新規/変更行だけ最大100件ずつsupabase-pyの `schema('earnings').table(...).upsert(...)` へ送る。列はSQLiteと同じtextで保持し、JSON文字列、桁の長い数値、時刻、出所、版、失敗理由を変換しない。PK/FK/索引もSQLに含める。

PostgRESTの返す行を元データと照合してからbatchごとにcheckpointを原子的に保存する。途中失敗後は未確認batchを再送し、二重行を作らない。checkpointを失っても `--full` 再送で同一行は重複しない。手元の成功行をSupabaseの古い行で戻す処理はない。

クラウド側は成功したdaily_observationsを上書きさせず、immutableの資料/数値/試行は変更を拒否する。戻り値がSQLiteと異なればmirror_evidence_conflictとしてcheckpointを進めない。勝手な修復はせず、人に照会する。今日の暫定断面は全試行だけを先に保存し、当日成功行が早期に凍らないよう、観測行は定時のfinal後に送る。過去の暫定記録は初回copyへ含める。

## 毎朝の件数照合（KPI「写しの件数の一致」）

日次の送信のあと、24表それぞれについて「手元の送る対象の行数」と「本番の行数（RESTの正確な件数）」を突き合わせる。結果は本番の `source_policies` の `value-pipeline` 行にある `measurements.mirror_equal`（value・observed_at）だけに書き、KPIのビューがそれを読む。表・ビュー・権限は変えない。

- 一致（1）: 直前の送信が成功し、24表とも同数。中身の照合は送信のたびに戻り値のハッシュで済んでいる。
- 不一致（0）: どれかの表の行数が違う、または直前の送信が失敗した（更新が届いていない恐れがあるので、同数でも一致としない）。違った表の名前は日次の要約に出る。
- 測れず: 件数が読めない時は何も書かない。前回の値が36時間で古くなり、KPIは🔴になる。
- `value-pipeline` 行は本番だけにあるKPIの設定なので、件数から除く。書く時は読んだ時の中身と同じ場合だけ更新し、段や合格線の同時編集を上書きしない。
- 対象は日次の24表。全社のふるい（screen_*）は別の仕事の写しなので含めない。

手で確かめる時（`--apply` なしは読むだけ。付けるとKPIの実測として記録する）:

```sh
PYTHONPATH=. python -m stock_fx_backtest.earnings.mirror reconcile \
  --config "$HOME/.jarvis_state/earnings_db/daily_sources.private.json" \
  --out "$HOME/.jarvis_reports/earnings_db/mirror-reconcile.json"
```

## 土曜の断面と後日の株価

`earnings.snapshot_outcomes` は採点時点の入力/結果/状態/出所/版と、**その時点までに取得済み**だった最新終値、7/30/90暦日後以降の最初の観測終値を返す。後から取り込んだ過去株価を基準値にしない。期間は暦日で、未到来・欠損はoutcome_statusで保留。除外会社は出さず、物差しはcompany_role=benchmarkで区別する。

```sh
PYTHONPATH=. python -m stock_fx_backtest.earnings.mirror review \
 --config "$HOME/.jarvis_state/earnings_db/daily_sources.private.json" \
 --from-day 2020-01-01 --to-day 2020-01-07 \
 --out "$HOME/.jarvis_reports/earnings_db/weekly-reference.json"
```

これは未調整終値による答え合わせで、配当・分割・費用・税を含む仮売買成績ではない。まだ確認済みのない約定や本人承認を作らない。元のraw原文ファイルはSQLite外のローカルに残り、Supabaseへ送るのはSQLiteの列と原文への参照。ファイル本体を保存するCloud Storageは今回作らない。

## 停止・戻し方・予備

障害時はenabled=falseに戻せばSQLiteだけへ記録する。承認前のコードへlaunchd runtimeを戻す手順はscheduleのREADMEを使う。APIからearningsだけを外す場合は事前に控えた一覧へ戻し、データは削除しない。既存publicや夜間の予備を変更しない。

再取得できる財務/価格履歴と、再現できない「その日に何を取得・採点していたか」は別。daily_attempts/daily_observations/scorecards/資料版・取得時刻を予備から一律除外する案は推さない。SQLite+原文を安全に保存し、再取得手順は補助として残す。外部元から取り直した値に元の取得時刻を付け戻さない。容量試算と残課題は非公開のREPORTに置く。
