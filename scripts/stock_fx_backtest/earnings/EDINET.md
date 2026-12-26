# EDINET v2：原文・XBRL・日次検知

登録済みの本人のEDINET_API_KEYを使う。値は環境優先、なければ指定の非公開secrets-fileの同名リテラルだけを読む。署名付きのURLはHTTP要求オブジェクトの中だけに置き、プロセス引数/出所/ログ/DB/PR/報告に残さない。保存するURLはSubscription-Keyを除く。リダイレクト・自動再試行はせず、HTTP/JSONの失敗は固定コードだけを残す。SEC連絡先やMassive鍵をEDINETへ送らない。TLS検証は無効にせずcertifiのCA束を使う。

公式[API仕様（2026年6月版）](https://disclosure2dl.edinet-fsa.go.jp/guide/static/disclosure/download/ESE140206.pdf)、[利用規約（2026-12-11更新）](https://disclosure2dl.edinet-fsa.go.jp/guide/static/disclosure/WZEK0030.html)、[FAQ](https://disclosure2dl.edinet-fsa.go.jp/guide/static/disclosure/WZEK0090_001.html)を2026-12-26に確認した。APIを使い、出所と機械加工であることを記録する。短時間の大量取得は禁止され、数値による一律の毎秒上限は仕様書に無い。既存の直列1.05秒以上の間隔を保ち、同じ当日一覧を60秒未満で再取得しない。過去分はキャッシュで再開できる。403/429や停止は迂回せず次回へ回す。

## 対象と保存

非公開Universeと日次companiesにある日本の観察対象と物差しだけを扱う。コードと提出者名を照合し、除外会社や未登録の会社を取り込まない。書類一覧は全体を受け取っても保存前に対象で絞り、全体応答のSHAと取得日時、対象抽出を行った旨を記す。元の全社一覧を丸ごと保存したとは主張しない。

有価証券報告書/訂正（120/130）と半期報告書/訂正（160/170）を対象に、type=1の本文/監査報告/XBRL ZIPとtype=2のPDFを取得する。提出検知は既存daily_announcementsへEDINET:を付けて保存し、提出/取得時刻、一覧の版・出所・原文SHA・親訂正IDを持つ。初回はbaselineとして新提出の数に含めない。取下/不開示は取得しない。未取得のfamilyや主要タグはmissingとして報告する。

原文は既存daily_rawへbase64で完全保存するため、元のbackup/restoreの対象に入る。ZIPはファイルを展開実行せず、パス・容量・件数・XML外部エンティティを制限する。PublicDocのXBRL instanceだけを読み、外部タクソノミの参照を辿らない。数値はDecimal文字列、decimalsは精度として保持し、倍率にしない。contextの提出者・期間・連結/単体・次元・単位を検証し、nilや未解決値を0にしない。半期の一覧periodEndが未来の事業年度末でも、原文の実績期間でfilingを索引する。

売上/営業利益/純利益/純資産/親会社所有者の資本/総資産/営業CF/投資CF/配当/発行済株式数をタグ別に保持する。純資産と親会社資本は別で、保険収益や事業利益を一般企業の売上/営業利益へ置き換えない。未対応タグ・外貨/単位・複雑な次元は欠損として残す。抽出はすべてextractedで、人の確認なしにverifiedや約定へ進めない。

## 初回と日次

```sh
# scriptsを作業ディレクトリにする。結果・設定・実データは非公開へ。
PYTHONPATH=. python -m stock_fx_backtest.earnings.edinet \
 --universe "$HOME/.jarvis_state/earnings_db/universe.private.json" \
 --config "$HOME/.jarvis_state/earnings_db/daily_sources.private.json" \
 --from-day 2026-01-01 --to-day 2026-12-26 \
 --out "$HOME/.jarvis_reports/earnings_db/edinet-bootstrap.json"
```

初回は年初から一覧を確認し、各社の最新有報/半期を選ぶ。1月以降へ絞りすぎると12月決算会社の3月の提出が抜けるので、期間と未取得familyを報告する。キャッシュから再開でき、原文の再ダウンロードは不要。parser版を変えたら新しい抽出版として保持し、以前の取得や抽出を上書きしない。

非公開configの `edinet: {enabled: true, ir_fallback: true}` で日次を有効化する。日次は当日と過去7日分を確認し、提出一覧の新規/訂正を検知、未取得を1社最大4書類まで進める。停止が7日を超えた場合は欠けた日を初回CLIで補う。初回の途中結果はprovisionalで、10:30のfinal runが改めて断面を作る。全試行は保持する。

日次要約にはEDINETの新提出件数と会社別取得状態を出す。取得できる公式IRページの更新検知は継続する。IRが保留/失敗の場合だけ、EDINETの原文が取得できれば代替取得として成功を記録する。これは有報/半期であり、決算短信や会社予想の更新を取得したこととは同じにしない。

新しい表は作らず、既存のfilings/financials/daily_announcements/日次観測・全試行/source_policiesを使い、承認済みのSupabaseミラーへ載せる。001の再適用・RLS変更は不要。原文バイナリは従来どおり手元、Supabaseには参照と取得した数字・出所・版を写す。10:30のruntimeへは2026-12-27に反映済み。

## 全社展開の準備

edinet_master.listed_masterは公式コード一覧から上場/証券コードを読み、除外表記を除き、物差しをcandidate_allowed=falseにする。既存のactive manifestを勝手に全社へ広げない。コード一覧の件数をJPXの全上場数と同じと断定せず、分母の定義を照合する。全社の取り込みは日次と分けて[SCREEN.md](SCREEN.md)で行い、その表とKPIのSQLは2026-12-27に適用済み。株価元は未決。
