# 全社のふるい（R1・アイテム653）

EDINETの有報・半期のXBRLから、株価の要らない物差しを全社分つくる。日次10:30の取り込みとは、DB・鍵のかけ方・設定・実行ファイル・launchdの名前をすべて分ける。

## 流れ

1. プログラム: EDINETの公開コード一覧（28日ごと、または除外の一覧が変わった時に読み直す）から上場扱いの会社を読む。除外の会社は保存しない。物差しの会社は `candidate_allowed=0`。
2. プログラム: 提出一覧を日ごとに読む。その日が終わってから読んだ日は確定とし、次回は読まない。
3. プログラム: 各社の最新の有報と、その訂正だけを先に、次に半期を取る。取るのはtype=1のXBRL ZIPだけで、PDFは取らない。
4. プログラム: 五年分の「主要な経営指標等の推移」から項目を取り出し、物差しと月ごとの候補の表を作る。
5. プログラム: 許可がある時だけ、取り出した項目・物差し・候補・実行の記録をSupabaseへ写す。原文は写さない。実行時にAIは使わない。

## 日次を落とさない決まり

- 枠は毎日13:00（`com.jarvis.earnings-screen`）。10:10〜11:15は、途中でも止まって日次に譲る。スリープ明けにこの時間帯で起きたら、終わるまで待つ。
- 1日の上限は1000書類、1回100分まで。上限は同じ日の再実行も合わせて数える。間隔は既存と同じ直列1.05秒以上。
- 401・403・429・503が返ったら、その日はやめる。回避や連続の再試行はしない。1書類ごとの失敗は3回で止める。
- `earnings.db` と `daily_sources.private.json` は開かない。

## 物差し

| 物差し | 元 | 決まり |
|---|---|---|
| ROE・自己資本比率 | 会社が有報に書いた値 | 無い時や百分率の書き間違い（約100倍）の時だけ、金額から計算して `calculated` と残す |
| 営業CF | 五年分の営業CF | 直近から続けてプラスの年数（最大5） |
| 配当 | 五年分の1株配当 | 直近から続けて払った年数（最大5）。分割の年は年間合計が空欄になるので、同じ有報の中間配当か配当性向がプラスなら払ったとみなす。増減は分割の調整が要るので見ない |
| EPS・BPS | 会社が有報に書いた値 | PER・PBR用に保存するだけ。後の半期で前期EPSが書き直されていれば、倍率を `per_share_factor` に残す |

- 最新の年が連結なら連結、そうでなければ単体。連結を始めた・やめた会社の営業CFは、その年に出ている方（連結か単体のどちらか一方）をつなぐ。配当は提出会社の値。IFRSの `EquityToAssetRatioIFRS` は名前と違って1株あたりの持分なので、単位で見分ける。
- 空欄を0にしない。同じ項目に違う値が2つあれば、どちらも選ばず欠損にする。会社独自のタグは使わない。
- **PER・PBR・今割安は保留**（`pending_price_source`）。株価の元が決まるまで、ほかの元で埋めない。

## 月ごとの候補の表

`screen_candidates`。4つの物差し（ROE・自己資本比率・営業CF・配当）の、全社の中での位置を同じ重みで平均した順位。自己資本比率だけは、金融と一般を分けて比べる。EPS・BPS・自己資本比率がプラスで、6つの物差しがそろった会社だけが対象。**質の順位で、割安かどうかは言わない。** 重みは仮の案で、`screen.private.json` で変えられる。

取り込みが90%に届くまでは `partial`（途中）で、手元だけに置く。届いた回で `final` にして固定し、同じ月は作り直さない。

除外は4か所で止める: コード一覧で保存しない／日本株の除外が一覧で全部見つからなければ全体を止める（後継の会社が紛れるのを防ぐ）／順位づけの中でもう一度外す／保存した表を読み直して確かめ、1社でもあれば写さずに止まる。

## 使い方

```sh
# scriptsを作業ディレクトリにする
PY="$HOME/.jarvis_state/earnings_db/runtime/venv/bin/python"; U="$HOME/.jarvis_state/earnings_db/universe.private.json"
PYTHONPATH=. $PY -m stock_fx_backtest.earnings.screen run --universe $U       # 1日分。上限まで
PYTHONPATH=. $PY -m stock_fx_backtest.earnings.screen measure --universe $U   # 取得なしで計算だけ
PYTHONPATH=. $PY -m stock_fx_backtest.earnings.screen volume --universe $U    # 写す量（行数・バイト）
PYTHONPATH=. $PY -m stock_fx_backtest.earnings.screen_schedule install --python $PY --universe $U
PYTHONPATH=. $PY -m stock_fx_backtest.earnings.screen_schedule remove
```

置き場は `~/.jarvis_state/earnings_db/screen/`（DB・原文ZIP）、報告は `~/.jarvis_reports/earnings_db/screen/`。取り出し方を直した時は、版を上げれば手元の原文から読み直す。原文はEDINETから取り直せるので、日次のbackupには入れていない。

## Supabase

表は [003_screen_tables.sql](sql/003_screen_tables.sql)（`screen_schema.py` が作り、試験で一致を確かめる）。2026-12-27に本番へ適用済みで、写しも同じ日に始めた。再適用はしない。SQLの先頭の「REVIEW ONLY」は、適用した中身と同じに保つため残している。

写しの設定は、非公開の `screen.private.json` に日次と同じ形で書く。コードの既定は無効で、設定が無い環境では資格情報も読まない。止める時は `enabled` を `false` にする。

```json
{"mirror":{"enabled":true,"approval_ref":"approval-record-reference","expected_project_ref":"fictionalproject"}}
```

送るたびに戻り値を照合し、確認できた分だけ控えを進める。送った行は書き換えない（既存の `preserve_evidence()` が止める。同じ中身の再送だけは通る）。

- `screen_items`・`screen_metrics`: 出し直して中身が変わった時だけ、`computed_at` の違う新しい行を足す。読む側は最新を取る。変わらない日は行を足さない（毎日全社分を足すと年に約140万行になるため）。
- `screen_runs`: 回が終わってから1度だけ書くので、書き換えは要らない。追加だけ。
- `screen_candidates`: 確定した月だけを送り、作り直さないので、送った後に状態は変わらない。追加だけ。
- `screen_companies`: 会社名・上場・除外が変わるので、書き換えを許す（削除だけ止める）。
