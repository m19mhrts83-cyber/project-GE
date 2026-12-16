# お知らせ見張り係（119）— 下書き

**作業を始めたら、まず [`PROGRESS.md`](./PROGRESS.md) を読む**（確定／案／未確認と、人が決めること）。
工程の正本は [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）。直す時は会話で flow.json の差分にする。

- 出発点: 2026-12 に自動送信の支払い不備・活動報告期限のお知らせが『読むだけ』に落ちて見落とされた事例（アイテム372・442）
- 状態: 下書き（flow.json は state=draft。確定は人が見てから）
- 作り方: `scripts/agent_scaffold.py` で作ったひな形（2026-12-13）。空欄は「未記入」のまま。推測で埋めない

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/119](https://jarvis-dashboard-amber.vercel.app/agent-team/119)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

## 1. 役割

- やること:
  - 管理用 Gmail に届いた自動送信メール（カード会社・団体など）から、**期限・支払い・漏洩**系を語の一覧で拾い、種類・期日・金額・すべき事を読み取って松野さんに知らせる
  - 急ぎ（期日3日以内・支払いの不備や延滞・漏洩や不正アクセス）は Slack DM（済んだ／まだ／対象外のボタン付き）、それ以外は夜の総まとめ（#report 22:00）に1行
  - 「まだ」の物だけ期日の前日の朝にもう一度知らせる。土曜に拾った数・外れ・見落としを KPI で報告
- やらないこと:
  - 支払い・提出・パスワード変更・送信・削除（AI はしない。本人が行う）
  - サイトへのログインでの確認
  - **116 メール要対応係との線引き**: 人が書いた要返信メールの捌きと返信の起案は 116、業者返信は 516。119 は自動送信の期限・支払い・漏洩だけ
  - 同じ件を二度知らせること（記録で照合する）

## 1版の作り（2026-12-13・アイテム510・まだ Orca には未登録）

- 「5分おきの見回り＋precheck でふるい、当たった時だけ AI（Sonnet）が起きる」形。Orca の自動実行の登録と Slack への送信は大佐の担当
- ふるい本体: `scripts/notice_watch_119.py`（AI なし・admin の Gmail を **読むだけ**。送信・既読化・ラベル・削除はしない）。テスト: `scripts/tests/test_notice_watch_119.py`
- 語の一覧と急ぎの決まり: [`config/keywords.yaml`](./config/keywords.yaml)。迷う物は「急ぎでない」＝夜の総まとめ
- コマンド: `--precheck`（当たりが保留にあれば exit 0／無ければ 1）・`--show`・`--ack <id>...`・`--ack-failure`・`--stats [--days 7]`
- 状態フォルダ（既定 `~/.jarvis_state/notice_watch_119/`、`NOTICE_WATCH_STATE_DIR` で変更）: `pending.json`（保留）・`notified.json`（知らせ済み・二度足さない）・`hits.jsonl`（土曜の数え用）・`failure.json`・`state.json`
- Gmail が読めない時は `failure.json` に理由を書いて exit 0（🔴用）。同じ失敗が続く間は最初の1回と6時間に1回だけ
- 保留（pending）は AI が `--ack` するまで残り、その間 precheck は exit 0 を返す

## 2. 動き出す合図

- [ ] 人が頼む
- [ ] 時間（スケジュール）: 未記入
- [ ] 何かが届いたら: 未記入
- [ ] 変化・失敗を見回ったら: 未記入

## 3. 実行権限

| 方法 | 使う？ | 内容 |
|---|---|---|
| チャット・検索 | 未確認 | |
| 外部連携（API/MCP） | 未確認 | |
| CLI | 未確認 | |
| ブラウザ | 未確認 | |

**秘密**: `.env` に置く（値は MD に書かない。env の名前だけ書く）。
**人が確かめる（必須）**: お金・外に出す・消す。

## 4. 報告先（Slack）

| 種別 | 行き先 |
|---|---|
| 完了報告 | `#report`（障害は `#ops`） |
| 要判断・相談 | `#consult` |

## 5. 成果物の置き場

- 依頼・完了条件: [`TASK.md`](./TASK.md)／入力 `input/`／成果 `output/`／検証 `tests/`／設定 `config/`／履歴 `logs/`

## 6. 判断の記録

- 事項・AI の案・本人の選択・本人の述べた理由・対象・今回だけ／次回から・期限／取消／改定・実行の番号。
- 実行前に採用済みの基準を読む。読めなければ「読取失敗」と書き、「基準なし」と混同しない。

## 7. 改善ログ

| 日付 | 変更 |
|---|---|
| 2026-12-13 | ひな形を作成（agent_scaffold.py） |

## 人に渡す時に変える所

書き方の手本: [`docs/人に渡せる作り_書き方の手本_20261212.md`](../../../人に渡せる作り_書き方の手本_20261212.md)。値はここに書かない（本物は `.env.jarvis_private`。変数の名前は [`config/personal.example.env`](../../../../config/personal.example.env)）。

- 変数 `GMAIL_ADMIN_TOKEN_PATH` … 見張る Gmail の OAuth トークンの置き場
- 変数 `NOTICE_WATCH_KEYWORDS` … 見張る語の一覧（YAML）の置き場。無ければ `config/keywords.yaml`。語は相手の取引先・物件に合わせて足し引きする
- 変数 `NOTICE_WATCH_STATE_DIR` … 既読の控えの置き場
- 知らせの出口 … 相手の Slack DM（Orca 定時の宛先を相手に）
- 未確認: Gmail 読みが依存する `gmail_to_yoritoori`（`215_kamiooya` 内）を相手用に分ける方法

## 入れる物の一覧

- Python 3.11 と Gmail の読み取り用ライブラリ（`google-api-python-client`・`google-auth-oauthlib`・`pyyaml`）
- Gmail の OAuth（読み取り）。取り方は 111 の同じ節
- 定時: Orca の定時（「お知らせ見張り係」）。Orca が無い環境の代わりは未確認
- 動作確認: `python3 scripts/notice_watch_119.py --help`
