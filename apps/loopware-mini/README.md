# loopware-mini（SNS投稿文ミニループウェア）

キーワードから投稿文を3案出し、良い／悪いの記録から次の指示を育てる小さなアプリ。
準備と使い方は [`SETUP.md`](./SETUP.md) を読む。このファイルは、人に渡す時の確認用。

## 人に渡す時に変える所

値はここに書かない（本物は `.env.jarvis_private` か GHA Secret。変数の名前の見本は `config/personal.example.env`、書き方の手本は `docs/人に渡せる作り_書き方の手本_20261212.md`）。

- 変数 `EVENT_PASSCODE` … 画面に入る合言葉。相手が決める
- 変数 `LLM_PROVIDER`・`LLM_API_KEY` … 相手の AI の契約（`mock` にすれば鍵なしで試せる）
- 使うモデル … 変数 `LLM_MODEL_GENERATE`・`LLM_MODEL_IMPROVE`（Anthropic 以外では必ず書く）
- 個人の値はこのフォルダに無い（記録は使う人のブラウザにだけ残る）

## 入れる物の一覧

- Node.js 20 以上（ほかに入れる部品は無い）
- 設定の見本 `env.example` を写した `.env.local`
- 公開する時だけ GitHub と Vercel のアカウント
- 手順は [`SETUP.md`](./SETUP.md)。起動は `npm start`
