# 手元の決算データベース（第1段）

SQLite、SECの少量取得、時点別の採点入力、台帳プレビュー、2つの出口の機械検証。既存の採点v2・台帳・費用表を利用する。既存の合格線と短期試行は変更しない。画面・口座・注文・契約は含まない。本番DBへの写しは[MIRROR.md](MIRROR.md)、全社のふるいは[SCREEN.md](SCREEN.md)。承認済みのローカル定時登録は下記手順で行う。

コードと架空の試験資料だけを公開する。対象設定・本人確認・原文・SQLite・報告はチェックアウト外の手元に保存し、ファイルは所有者だけが読み書きできる権限にする。鍵や`.env`を読む処理はない。

## 起動

Python 3.11以上と numpy/pandas（既存台帳の依存）が必要。リポルートから `cd scripts` して実行する。`--root` の既定は `~/.jarvis_state/earnings_db`。

```sh
python -m stock_fx_backtest.earnings --universe ~/.jarvis_state/earnings_db/universe.private.json init
python -m stock_fx_backtest.earnings --universe ~/.jarvis_state/earnings_db/universe.private.json sec-import
python -m stock_fx_backtest.earnings --universe ~/.jarvis_state/earnings_db/universe.private.json coverage --out ~/.jarvis_reports/earnings_db/coverage.json
python -m stock_fx_backtest.earnings --universe ~/.jarvis_state/earnings_db/universe.private.json audit --out ~/.jarvis_reports/earnings_db/raw-audit.json
python -m unittest discover -s stock_fx_backtest/tests -t . -v
```

SECの取得は鍵不要。`sec-import --company <ID>` で限定する。通常は保存済みHTTPレスポンスを再利用し、再取得は明示的な `--refresh`。直列1秒1件、タイムアウト40秒、429/一時的なサーバエラーは最大3試行。403は回避しない。User-AgentはEarningsResearch/0.3とSEC_CONTACT_EMAIL（設定時）の組で、連絡先値はSEC宛てだけに送る。[SEC API仕様](https://www.sec.gov/search-filings/edgar-application-programming-interfaces)と[取得ルール](https://www.sec.gov/search-filings/edgar-search-assistance/accessing-edgar-data)（確認2026-12-14）。EDINETは承認済みの別モジュールで接続する。J-Quantsは未接続で、登録の了承を別途得る。

## 非公開の対象設定

`Universe` は `version / decided_at / companies` を読む。各会社には `company_id / name / symbol / market(JP|US) / currency / company_type / role(observe|benchmark|exclude) / owner_clearance(cleared|pending)` が必須。`aliases` と `identifiers[{value,valid_from,valid_to}]` で旧名・旧コード・確認した承継先を同じ会社IDへ結ぶ。SECには `cik` も必要。識別子の衝突・未知の会社・除外会社を拒否する。旧識別子は期限後も除外のため保持する。未知の合併先は推測しない。

除外は取り込み前・採点前・台帳出力前・研究前で同じ窓口を使う。物差しと本人確認待ちは台帳の `採点だけ` に固定し、研究の建玉にも入れない。本人の決定は非公開設定に記録する。

## 時点と原文

`Repository` が保存先の窓口。会社、識別子、対象版、資料、数値、情報源利用条件、価格、配当/分割、割安指標、採点、決定、検証実行/取引/統計/日次資産、取り込み、AI履歴の表を作る。クラウド移行は未実装。

資料は `source+document_id+version` が一意。同じ版の別原文は拒否する。数値は十進数の文字列、時刻はUTC。原文URL、JSONの札・位置、単位、期首期末、単四半期/累計/通期/時点、実績/予想、連結範囲、会計基準、一時要因、取得版、原文ハッシュを保持する。欠損・未確認・対象外を区別する。金額の標準項目は実単位の円/ドルに限定し、千円/百万円のまま通さない。資料単位の検証後にトランザクションを確定し、失敗は `intake_runs` へ残す。

訂正は新しい版を追加する。`facts_asof` はその時点で利用可能な版だけを選ぶ。SECの受理時刻がある資料は処理待ち5分を仮定した履歴復元。日付しかない古い資料は実際の取得まで保留する。情報源の遅延は `source_policies.minimum_delay_days` へ指定し、無効/期限切れなら取得・照会を止める。累計差分は年度・通貨・単位・会計・連結・実績区分が同じで65〜110日の差だけ。

`audit` は保存したSEC JSONから値・期間・提出ID・会社ID・ハッシュを照合する。人による定義・一時要因の確認の代用ではない。自動抽出は `extracted` のまま保存し、採点にはレビュー済みの `verified` だけを渡す。未確認の訂正が来た項目を古い確認済み値へ戻さず保留する。

## 資料取り込み・採点・台帳

`import-json --file <非公開JSON>` の形は `company_id / policy / filing / facts / raw`。

- filing: `source / document_id / version / source_url / announced_at / retrieved_at / available_at / period_end`。
- facts各行: `metric / tag / context / value / unit / currency / period_start / period_end / basis / kind / scope / accounting / one_off / page / status`。値なしならstatusは `missing` または `not_applicable`。
- 架空の具体例は `tests/test_earnings.py` の `filing()` と `fact()`。

`score --company <ID> --period <期末> --asof <UTC時刻> --out <非公開JSON>` は既存v2入力と結果を出す。年度ROEは期首期末資本、FCFは同じ期間の営業CF+投資CFを使う。会社特有のIRは確認済み派生指標と `score_fields` で対応する。見通しや配当方針を欠損から推測しない。新指標を元の点数に加えない。過去の照会時刻は研究用で、本人の採点・承認履歴を作らない。

`ledger-preview --file <非公開決定JSON> --out <非公開CSV>` は `identity / score_id / decision / stamps / owner_reason` を読む。stampsは既存4時刻。実際の取得前の資料時刻・採点前の承認は拒否。決定・本人理由・承認を生成しない。同じ決算と採点版は同じrun_id。既存台帳を変更する機能はない。CSVは既存台帳と同じ列で、承認欠損なら未約定、見送りも同じ日・指数条件で追跡できる。物差しは日本1306.T/米国SPY。

## 出口の機械検証

「持ち続ける」と「自社の過去PER中央値へ戻ったら売る」の2案に固定。`research.RULES` に入口、出口、3/6/12/24か月、最小標本を保存する。入口は資料利用可能後に固定した判断遅れと、観測済みPERが過去中央値より低いこと。本人承認と区別した `historical_reconstruction`。パラメータ探索・自動採用はしない。

`import-market --company <ID> --file <非公開価格JSON>` は `terms_confirmed / actions_complete_from / actions_complete_to / prices / actions / valuations` を読む。日足は `session / available_at / currency / adjusted:false / open / close / volume`、各記録には `source_url / version / raw_hash` が必要。配当/分割は効力日と確認日、PERは観測日・利用可能日・価格ID・当時利用可能な財務ID群を持つ。PERの経済的定義は取り込み前に確認する。調整前始値を逆算しない。上場廃止・合併対価は未対応なので投入しない。

`review --file <非公開設定JSON> --out <非公開結果JSON>` は `cases / cost_model`。caseは `id / company_id / benchmark_id / entry_filing_id / entry_known_at / entry_delay_assumption / mode / data_asof / capital / lot / benchmark_lot / horizon_months / trading_sessions`。対象版、価格版、費用、案数2を固定し、run_idを再現する。営業日一覧と日足がそろわないケースは保留。指数は同じ入口・資金・通貨で評価終了まで持つ。

割安解消は観測後の次の両者が取引できる始値で売る。配当・分割・整数単位・残る現金・費用を計算し、売却後は共通終了日まで現金を持つ。回収現金、拘束/待機日数、最大下げ、売却後に逃した最終資産との差、日次資産を残す。

費用モデルは `broker / course / account_type / effective_date / source_url / checked_at / slippage / spread / fx_spread`。日本の既存e支店個別手数料と条件付き0円の比較シナリオだけに対応。定額コースの同日合算、米国の実料金/諸費用、S株の約定制約は未実装で投入しない。米国は根拠付き日付別FXも必須。費用なし・費用後税前を分け、税/配当源泉税未確認なら税後は `null`。実口座の無料条件を認定しない。

日米・期間・出口を分ける。5社・3年・30場面未満、業種偏りでは代表値を出さない。充足しても記述統計だけで、会社/年をまとめた不確かさ・除外感度・未使用期間の検証まで投資評価は保留。現在の対象の生存者偏りは残る。価格等の不足時は「取り込みの技術確認」と「投資評価保留」を分け、上がり幅を作らない。

## AIと復旧

AI窓は純粋関数 `check_ai_window` だけ。週回復まで0秒より大きく24時間未満、15分以内の情報、週/短期枠の余力、モデル利用可能、未処理ありで開く。異常時は閉じる。AI実行機能がないため呼出しは0件。共通窓の契約確定後にこの関数だけを差し替え、YouTubeの取得処理を呼ばない。窓が閉じても機械取り込みは動く。

`backup --out <新規ディレクトリ>` はSQLite・原文・対象設定を複製。`restore --backup <退避先> --destination <新規ディレクトリ>` は整合性・対象設定・全原文ハッシュを確認して復元する。既存DBは上書きしない。HTTPキャッシュは再取得可能なため退避対象外。

## AIを呼ばない日次断面とMacの定時実行

`daily` は採点v2をローカルで実行し、AI・週枠アダプター・発注・通知を呼ばない。対象は非公開設定の `companies` と `price_companies` で指定し、既存Universeの除外と物差しの境界を使う。設定例は架空値:

```json
{"version":"fictional-v1","companies":["fictional-company-id"],"price_companies":["fictional-us-id"],"ir":{"fictional-company-id":{"url":"https://example.org/results.html","document_hosts":["example.org"]}}}
```

実行例（リポの `scripts` で、承認済みの対象設定を使う）:

```sh
python3 -m venv "$HOME/.jarvis_state/earnings_db/runtime/venv"
"$HOME/.jarvis_state/earnings_db/runtime/venv/bin/pip" install -r stock_fx_backtest/earnings/requirements-daily.txt
PYTHONPATH=. "$HOME/.jarvis_state/earnings_db/runtime/venv/bin/python" -m stock_fx_backtest.earnings.daily \
  --universe "$HOME/.jarvis_state/earnings_db/universe.private.json" \
  --config "$HOME/.jarvis_state/earnings_db/daily_sources.private.json"
```

`MASSIVE_API_KEY` だけを指定の非公開ファイルからリテラルとして読み、Authorizationヘッダーで使う。shellとして読み込まない。値をログや原文へ残さず、鍵なしは価格保留にする。Massiveは13秒以上、他の取得はホストごと1.05秒以上空ける。HTTP 429/一時障害は最大3回で打ち切り、403は迂回しない。日次と手動の履歴取得は同じローカルロックを使う。他プロセスで同じ鍵を使う場合も合計5回/分を守る。

**Basicの公開待ち**: [公式の公開時刻](https://massive.com/knowledge-base/article/on-the-free-basic-plan-when-can-i-pull-the-previous-trading-days-data)は20:15 ET。承認済みの10:30 JSTは冬20:30 ET、夏21:30 ETで、前の米国営業日の終値公開後になる。休場日は無理に前日価格を作らず保留とし、実際の取引日・取得時刻を保持する。

[日次open-close](https://massive.com/docs/rest/stocks/aggregates/daily-ticker-summary) は分割未調整を明示し、open/closeとpreMarket/afterHours/overnightTradingを分けて保存する。[2026年12月の仕様変更](https://massive.com/blog/us-equities-move-to-23-5-trading) で日足の取引日・時刻・出来高の意味が変わるため、集計足の始値を9:30の約定値とは扱わない。通常時間の値であってもオークション約定との一致は未確認。取り込み先 `market_history` と `market_history_events` は採点・仮約定用pricesとは分け、投資評価は保留。

```sh
PYTHONPATH=. "$HOME/.jarvis_state/earnings_db/runtime/venv/bin/python" -m stock_fx_backtest.earnings.history \
  --universe "$HOME/.jarvis_state/earnings_db/universe.private.json" \
  --config "$HOME/.jarvis_state/earnings_db/daily_sources.private.json"
```

これは無料枠の直近約2年（境界の2日を空ける）の1回限りの履歴取得。日足・別配当・分割を保存する。比較対象同士の欠損と平日欠損を区別し、平日欠損には休場日が含まれる。ページングや権限不足を完全取得と扱わない。2006年からの履歴は含まない。

SECはsubmissionsの受理時刻と10-Q/10-K/8-K Item 2.02を保存し、8-Kの同一提出配下の99番台添付も取得する。初回の直近資料はbaselineとして新発表と分ける。原文失敗を提出検知とは別に記録し、次回再試行する。日本IRは設定された公式ページと許可ホストの決算資料リンクを追う。動的リンク・抽出不能・取得拒否は未取得/失敗とする。PDF抽出は先頭30ページまで。会社予想は数値リテラルと文脈・ページ・版・出所を `extracted` で残し、複数指標や実績との混在を確定値へ変換しない。採点へ自動昇格しない。

FRED DEXJPUSは公表・取得の遅れを保持した参照値。価格・提出・財務・会社予想・採点・為替の失敗を分け、他を続ける。`daily_observations` は日・対象・項目で1行、全試行は `daily_attempts` に残す。同日の成功は固定し、失敗・保留だけ再試行する。10:30前の手動取得は暫定で、10:30以後の最初の実行が確定断面へ更新し、暫定の試行履歴も保持する。報告は `~/.jarvis_reports/earnings_db/daily/YYYYMMDD.md` の1つ。部分失敗はこの報告とSQLiteに残して終了コード0、致命的設定/実行障害は1とし、非公開の `daily-fatal.json` に種類だけを記す。ログにも鍵は出さない。

登録は承認後のみ（このプログラムはMacのシステム時刻がAsia/Tokyoである前提）。公開リポ/Orcaの作業場が閉じても動くよう、必要なコードだけを非公開の版別runtimeへコピーする。venvは永続パスを指定する。

```sh
PYTHONPATH=. "$HOME/.jarvis_state/earnings_db/runtime/venv/bin/python" -m stock_fx_backtest.earnings.schedule install \
  --python "$HOME/.jarvis_state/earnings_db/runtime/venv/bin/python" \
  --universe "$HOME/.jarvis_state/earnings_db/universe.private.json" \
  --config "$HOME/.jarvis_state/earnings_db/daily_sources.private.json"
launchctl print "gui/$(id -u)/com.jarvis.earnings-db-daily"
# 手動確認。履歴取得が走っていないことを先に確認する。
launchctl kickstart "gui/$(id -u)/com.jarvis.earnings-db-daily"
# 解除: plistをLaunchAgentsの外へ退避し、次のログインでも起動しない。
PYTHONPATH=. "$HOME/.jarvis_state/earnings_db/runtime/venv/bin/python" -m stock_fx_backtest.earnings.schedule remove
```

Macがログイン中に実行するLaunchAgent。スリープ/電源断中は定刻どおりには走らず、復帰後はlaunchdのカレンダー動作に従う。履歴を再現するために取得時刻を過去へ戻さない。`backup/restore` はSQLiteと通常原文に加えdaily_rawも含める。実行環境・秘密ファイルはバックアップへ混ぜない。

SEC連絡先は環境変数 `SEC_CONTACT_EMAIL` を優先し、未設定なら指定の非公開secrets-fileの同名項目だけを読む。本人が値を設定し、プログラムは作成しない。User-Agentの連絡先はSECホスト（sec.gov / www.sec.gov / data.sec.gov）のみに送る。外部ホストへのリダイレクトを遮断し、応答に値が含まれた場合は保存を拒否する。ログ・DB・原文・報告・PRへ値やヘッダーを書かず、状態は連絡先あり/なしのみ。未設定時も提出JSON・他サイト・採点は継続し、Archives原文は `pending / sec_contact_unset`（保留・連絡先未設定）にする。SECホストをまたいでも同一クライアント内で1.05秒に1要求以下。

日次元の取得経路（2026-12-26）: FREDのキー不要CSVは、Python TLS経路で継続タイムアウトしたMacに合わせ、システムcurlで取得する。同じ公式DEXJPUS系列を使い、curl設定ファイルは読まず、認証ヘッダー・リダイレクト・無制限再試行は使わない。35秒・20MBで制限し、直近28日以内かつ未来でない観測日を検証する。curlが無い/失敗した場合も他項目は継続する。IRページのHTTP403は配信側の取得制限として `pending / official_ir_access_restricted_403` を残し、取得成功や数値0と扱わない。許可のないアクセス回避は行わない。対象の公式ページURLは非公開設定で管理する。

EDINET v2の原文/XBRL/日次検知は [EDINET.md](EDINET.md)。取得対象とミラー設定は非公開の設定を使う。
