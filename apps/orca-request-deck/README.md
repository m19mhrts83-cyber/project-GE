# 依頼デッキ（Orca プラグイン・アイテム492）

Orca の右の欄に、閉じていないアイテムと動いている物件を Stream Deck 風のキーで並べる。
1キー＝1アイテムか1物件。色は「次の一手が誰か」（橙＝松野さん・青＝AI・灰＝相手待ち／予定）。押せばその画面を開く。
状態欄の右に「松野さんの番 N」を出す。

第3弾（アイテム519・Stream Deck の作りから3つ）:

- **状態キー**: 松野さんの番・止まった定時・続く赤を色と数で（1以上は赤・0は緑・読めない時は灰）。止まった定時・続く赤は押すと Jarvis ダッシュボードの画面へ
- **場面**: 朝（5〜10時）・机（10〜18時）・夜（18〜5時）で上の状態キーの順・先に出すまとめ押し・既定のタブを替える。どの場面も「松野さんの番（全区分）」を先頭に。欄の「場面」で固定もできる
- **まとめ押し**: 1押しで画面を順に開く（開く・タブを替えるだけ・4手まで）。承認・送信・削除・お金に関わる物は1押しにしない（`src/scene.ts` の `macroRefused`。書き出しも同じ確かめ）
- 押した記録: worker が `press_log.jsonl`（deck.json と同じ場所）にキーの ID と時刻だけを書く。書き出しがここからまとめ押しの候補を出す

- 読むのは `~/.jarvis_state/request_deck/deck.json` だけ（`scripts/request_deck_export.py` を launchd が5分おきに書く）。プラグインは Supabase の鍵を持たない。書き込み・送信はしない。
- 開く URL は worker が deck.json から引き、`orca://bot/`・`https://jarvis-trade-desk.vercel.app/`・`https://jarvis-dashboard-amber.vercel.app/` で始まる物だけ `/usr/bin/open` に渡す。
- このフォルダのダミー（`src/sample.ts`）に実の物件名・人名・金額は入れない（公開リポ）。

設計・区分の表・第2弾の案: `docs/AIエージェントチーム/74_依頼デッキ_区分と物件の段階_20261213.md`

## ファイル

| ファイル | 中身 |
| --- | --- |
| `src/worker.ts` | deck.json を読む・30秒おきに更新を見る・状態欄を直す・キーを開く |
| `src/panel.tsx` | 右の欄（区分のタブ・キーの格子・松野さんの番の数） |
| `src/protocol.ts` | panel ↔ worker の約束と deck.json の型 |
| `src/scene.ts` | 場面の選び方・まとめ押しの決まり（panel と worker が使う） |
| `src/sample.ts` | check・shot・テスト用のダミー |

## 確かめ方

```sh
orca plugin validate .
orca plugin test .      # panel と worker のテスト（ダミー・一時ファイル）
orca plugin check .     # ダミーの deck で描く（scenario: sample＝朝・sampleDesk・sampleNight）
orca plugin shot . --scenario sample --width 380   # Orca の窓を隠すか最小化している時だけ撮れる
```

## 入れ方（main checkout で）

```sh
zsh ~/git-repos/launchd/install_request_deck_export_launchd.sh      # deck.json を5分おきに書く
orca plugin dev load ~/git-repos/apps/orca-request-deck             # fingerprint が出る
orca plugin dev load ~/git-repos/apps/orca-request-deck --approve <fingerprint>
```

deck.json の場所を変える時は、Orca を起動する環境で `REQUEST_DECK_PATH` を渡す（既定で足りる）。

## 人に渡す時に変える所

値はここに書かない（本物は `.env.jarvis_private` か GHA Secret。変数の名前の見本は `config/personal.example.env`、書き方の手本は `docs/人に渡せる作り_書き方の手本_20261212.md`）。

- ラベルや文面に入っている本人の呼び名（「○○さんの番」など）… 相手の呼び名に直す（`src/`・`scripts/request_deck_export.py`）
- 開いてよい URL の先頭 … `src/worker.ts` が許す画面の URL。相手のダッシュボードと案件画面に直す
- 画面の URL … 変数 `JARVIS_DASHBOARD_URL`・`JARVIS_TRADE_DESK_URL`（書き出し側）
- deck.json の置き場 … 変数 `REQUEST_DECK_DIR`（書く側）・`REQUEST_DECK_PATH`（読む側）
- アイテムの元 … 変数 `ORCA_BOT_ITEMS_DB`（相手の Orca の記録）

## 入れる物の一覧

- Orca（プラグインを入れられる版）
- 書き出し: `scripts/request_deck_export.py`（Python の標準ライブラリだけ）と `launchd/install_request_deck_export_launchd.sh`（5分おき）
- Supabase（`JARVIS_SUPABASE_URL`・`JARVIS_SUPABASE_SERVICE_ROLE_KEY`。書き出し側だけが使う）
- 入れる手順は上の「入れ方」
