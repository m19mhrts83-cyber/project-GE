# 株・FX の売買ルールの机上検証（アイテム470）

売買ルールを機械的に回したら、売買コスト込みで「指数を持ちっぱなし」に勝てるかを過去の日足で確かめる道具。
お金も DB も動かさない。発注・証券会社へのログイン・従量課金の API は使わない。
既存の定時（launchd・GHA）や `never_auto_live`・`live_api: false`・kill_switch には触れない。

結果の報告書は非公開の場所（`~/.jarvis_reports/stock_fx_backtest_20261213.md`）。ここには道具と決まりだけ置く。

## 動かし方

```bash
cd ~/git-repos/scripts
uv run --with pandas --with numpy --with yfinance python -m stock_fx_backtest.run_stock      # 日本株 5ルール
uv run --with pandas --with numpy --with yfinance python -m stock_fx_backtest.run_fx         # USD/JPY
uv run --with pandas --with numpy --with yfinance python -m stock_fx_backtest.run_longhold   # 長く持つ道・メガ企業の押し目
uv run --with pandas --with numpy python -m unittest discover -s stock_fx_backtest/tests -t . -v
```

- 結果の JSON は `--out`（既定 `~/.jarvis_reports/stock_fx_backtest_20261213/`）。
- 日足のキャッシュはリポの外（`~/.cache/stock_fx_backtest`。`SFB_CACHE` で変えられる）。取り直しは `--refresh`。
- 発表日の表（`events.csv`）は `python -m stock_fx_backtest.events` で公式ページから作り直せる。

## 先読みを避ける決まり

1. サインは t 日の終値までの情報で出し、約定は t+1 営業日の始値（不利な向きにスリッページ）。
2. 手数料は立花証券 e支店の公式の料金表（個別コース＝1注文ごと／定額コース＝1日の合計）。`costs.py`。
3. ルールの数字は本や論文でよく使われる標準の値。前後の値は「感度」として全部載せ、良い物だけ選ばない。
4. 期間は先に分ける（株: 2010〜2017 学習／2018〜 検証。FX: 2001〜2013／2014〜）。
5. ウォークフォワード: 毎年の初めに直前 5 年で一番良かった案を選び、その年だけ使う。
6. 試した案の数を数え、「実力 0 でも一番良く見える案のシャープ」の目安（√(2 ln N)/√年数）と比べる。

## 入っている物

| ファイル | 中身 |
|---|---|
| `data.py` | yfinance の日足・配当の取得と修復、FRED の公開 CSV |
| `costs.py` | e支店の手数料表、FX のスプレッド |
| `sim.py` | 株のシミュレーター（買いだけ・枠の数で資金を割る） |
| `rules.py` | ①指数ETFの流れ ②強い銘柄 ③月次の戻り ④RSI(2)の押し目 ⑤高値ブレイク |
| `fx.py` | USD/JPY のルール、スワップ、発表日の扱い |
| `events.py`・`events.csv` | 日銀・FOMC・米雇用統計の日付 |
| `metrics.py` | 年率・最大の下げ幅・シャープ・勝率・コスト負け率・基準との差・ウォークフォワード |
| `run_stock.py`・`run_fx.py`・`run_longhold.py` | 実行と JSON 書き出し |
| `universe.py` | 銘柄の一覧（公開の銘柄コードだけ） |

## 無料データの傷（必ず読む）

- 東証 ETF は分割の前後で値が 10 倍・100 倍ずれた日がある（1306・1321 など）。前日比がほぼ 10 の累乗の日を桁ずれとして直す。
- ETF の 2012 年以前の分配金が無い。年 1 回 1.8% を仮置き（推測）。1489・1577 は 2024 年以前の分配金が無く、比べると不当に低く出るので外した。
- Yahoo の「調整後終値」は上の傷でマイナスになる銘柄がある。配当込みの値は自分で作っている。
- Yahoo の USD/JPY は日付が 1 営業日うしろにずれ、2008 年に誤った値がある。付け直しとならしをしている。
- FRED が読めない時は、米 13 週 TB と日銀の政策金利の表で金利差を代える（結果の JSON に出所が残る）。
- 米国株は桁ずれ・配当の修復をしない（本当に大きい特別配当があるため）。

## 限界

- 銘柄の一覧は「今も残っている大型株」。上場廃止の会社は無料データに無い（勝ち残りの偏り）。
  同じ銘柄群を均等に持ちっぱなしにした成績とも比べて、偏りの影響を小さくしている。
- 端数の株数で計算している。実際は 100 株単位なので、資金が小さいと個別株のルールは再現できない。
- 低PBR・高ROE は、過去の時点の数字が無料データに無いので検証していない。
- 米雇用統計の日は「毎月の第 1 金曜」で近似している。
- 税・信用取引・空売り（株）は入れていない。
