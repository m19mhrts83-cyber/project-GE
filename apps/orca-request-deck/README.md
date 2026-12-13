# 依頼デッキ（Orca プラグイン・アイテム492）

Orca の右の欄に、閉じていないアイテムと動いている物件を Stream Deck 風のキーで並べる。
1キー＝1アイテムか1物件。色は「次の一手が誰か」（橙＝松野さん・青＝AI・灰＝相手待ち／予定）。押せばその画面を開く。
状態欄の右に「松野さんの番 N」を出す。

- 読むのは `~/.jarvis_state/request_deck/deck.json` だけ（`scripts/request_deck_export.py` を launchd が5分おきに書く）。プラグインは Supabase の鍵を持たない。書き込み・送信はしない。
- 開く URL は worker が deck.json から引き、`orca://bot/` と `https://jarvis-trade-desk.vercel.app/` で始まる物だけ `/usr/bin/open` に渡す。
- このフォルダのダミー（`src/sample.ts`）に実の物件名・人名・金額は入れない（公開リポ）。

設計・区分の表・第2弾の案: `docs/AIエージェントチーム/74_依頼デッキ_区分と物件の段階_20261213.md`

## ファイル

| ファイル | 中身 |
| --- | --- |
| `src/worker.ts` | deck.json を読む・30秒おきに更新を見る・状態欄を直す・キーを開く |
| `src/panel.tsx` | 右の欄（区分のタブ・キーの格子・松野さんの番の数） |
| `src/protocol.ts` | panel ↔ worker の約束と deck.json の型 |
| `src/sample.ts` | check・shot・テスト用のダミー |

## 確かめ方

```sh
orca plugin validate .
orca plugin test .      # panel と worker のテスト（ダミー・一時ファイル）
orca plugin check .     # ダミーの deck で描く（scenario: sample・sampleMoney）
orca plugin shot . --scenario sample --width 380   # Orca の窓を隠すか最小化している時だけ撮れる
```

## 入れ方（main checkout で）

```sh
zsh ~/git-repos/launchd/install_request_deck_export_launchd.sh      # deck.json を5分おきに書く
orca plugin dev load ~/git-repos/apps/orca-request-deck             # fingerprint が出る
orca plugin dev load ~/git-repos/apps/orca-request-deck --approve <fingerprint>
```

deck.json の場所を変える時は、Orca を起動する環境で `REQUEST_DECK_PATH` を渡す（既定で足りる）。
