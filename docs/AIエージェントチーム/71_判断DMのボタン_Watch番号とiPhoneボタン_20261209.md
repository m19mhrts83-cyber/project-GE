# 判断 DM のボタン（Watch 用の番号の文＋iPhone 用のボタンを 1 通に）

2026-12-09 松野さん了承・試行中。watch-ask（番号で返す DM）に、iPhone で押せる URL ボタンを足した形。

**2026-12-17 松野さん：標準は番号の返信（「3」と返すだけ）。** ボタンは画面が切り替わってやりづらいため、`watch_ask_post.py` は既定でボタンを付けない（カードは番号の文＋「→ 番号か言葉で返信（音声でOK）」だけ・署名の鍵も要らない）。ボタンが要る時だけ `--buttons` を付ける。以下の流れのうち、ボタン（3b・6'）は `--buttons` を付けた時の話。受け取り側（`watch_ask_inbox.py`・表 `watch_ask_picks`）はそのまま残す。

## 流れ（番号は会話・報告と合わせる）

| # | 種類 | 実行者・道具 | 作業 |
|---|---|---|---|
| 1 | プログラム | ボット（チャット）→ `scripts/watch_ask_post.py` | アイテム番号・問い・選択肢（2〜4・おすすめ印）からカードを作り、`orca slack post <宛先> --card-file` で DM |
| 2 | 外部サービス | Slack | Watch の通知には題と本文（【ボット・アイテムN】問い／1 …／2 …）が出る。iPhone ではボタンが押せる |
| 3a | 人間 | 松野さん（Watch） | 番号か言葉で返信 → 今までどおり DM の返事でボットが起きる（watch-ask の「受ける」） |
| 3b | 人間 | 松野さん（iPhone） | ボタンを押す |
| 4 | プログラム | Jarvis ダッシュボード `/api/g/wa/{ask_id}` | 署名（窓口 `wa`・7日）を確かめ、GET は POST を送るページだけ（リンク展開では記録しない）。POST で `watch_ask_picks` に記録し「受けました：<選択>」。1 つの問いは最初の 1 回だけ |
| 5 | プログラム | ボットの定時 automation の precheck → `scripts/watch_ask_inbox.py check --bot <番号>` | 未届けがある時だけ exit 0（回を起こす）。AI なし |
| 6 | AI | ボットの回（チャット） | `watch_ask_inbox.py pending` の各行を `orca bot item comment` → `watch_ask_inbox.py done <ask_id>`。あとは watch-ask の「受ける」4〜5 と同じ |

- 届ける道を 5→6 の 2 段にした理由: `orca bot item comment` はボットのチャットからしか打てない（precheck・ターミナルからは「Only a bot writes items, from one of its own chats」で断られる・12/9 確認。Orca 1.4.323 からは precheck もその定時のボットとして動くので、入れ替え後は AI なしの `deliver` が使える見込み＝75_ の 12/26 の行）。押されていない間は precheck で回を飛ばすので AI の枠を使わない。
- 番号で返した（3a）時と、ボタン（3b）が両方来たら、先に来た方で進め、後の方は「もう答えあり」として扱う。

## 答えた DM の印（2026-12-10・松野さん「答えたものは識別してほしい」）

| # | 種類 | 実行者・道具 | 作業 |
|---|---|---|---|
| 1' | プログラム | `watch_ask_post.py`（送る時） | `orca slack post --json` が返す ref を、ask_id・題・選択肢と一緒に Mac の台帳 `~/git-repos/.jarvis_state/watch_ask/sent.jsonl` に残す（表 watch_ask_picks には Slack の ID・題を入れない約束なので手元に置く） |
| 6' | プログラム | ボットの回 → `watch_ask_inbox.py done <ask_id>` | 届けた印のあと、元 DM を `orca slack edit` で「✅ 回答済み：<番号> <選択肢>（ボタン）」の文に直し（ボタンは載せない）、`orca slack react` で ✅。出力は「届けた印」と「DM の印」を分けて書く |
| 3a' | AI→プログラム | ボット（番号・声の返信を受けた時） | `python3 scripts/watch_ask_post.py mark-answered --bot-id <番号> --item <N> --choice <n>`（自由回答は `--text "言葉"`）。同じ印 |
| 7 | AI→プログラム | ボット（アイテムが閉じた・聞く必要が無くなった時） | `watch_ask_post.py withdraw --bot-id <番号> --item <N> --reason "…"` →「⏹ 取り下げ：…」と ⏹。`expire --bot-id <番号>` で 7 日（ボタンの期限）過ぎの開いた問いをまとめて取り下げ |

- 直した後の文（例）:
  ```
  ✅ 回答済み：1 Aで（返信）
  【大佐・アイテム392】進め方は？
  1 Aで⭐ ◀
  2 Bで
  ```
- 印は 1 つの問いに 1 回だけ（先に付いた方。ボタンが後から来ても直さない）。edit が通った時だけ台帳に印を残す（失敗は exit 3・やり直せる）。リアクションだけ失敗した時は印ありで、出力に書く。
- `orca slack edit/react` はボットのチャットか定時の回からしか打てない（precheck・ターミナル不可。precheck は Orca 1.4.323 から打てる見込み）。だから done（回の中）で付ける。
- 開いている問いは `watch_ask_post.py list --bot-id <番号>`。この仕組みより前に送った DM は台帳に無いので印は付かない（「台帳に無い」と出る）。

## 設定

- 宛先: `.env.jarvis_private` の `MATSUNO_SLACK_USER_ID`（リポには書かない）。`--to` で上書きできる。
- 署名の鍵: `WATCH_ASK_ACTION_TOKEN`。未設定の間は物件ゲートの鍵で署名・照合（`ACTION_KEYS_STRICT=1` の時は必須）。
- 表: `watch_ask_picks`（migration `apps/jarvis-dashboard/supabase/migrations/20261209_watch_ask_picks.sql`）。題・Slack ID は入れない。

## 使い方

```sh
# 試し（送る前に --dry-run で形を見る）
python3 scripts/watch_ask_post.py --bot-id 001 --bot-name 大佐 --item test \
  --question "ボタンの試し" --option "押せた" --option "押せない" --recommend 1   # 既定はボタン無し。ボタンも付けるなら末尾に --buttons

# 受け取りの定時（大佐・5分おき・押された時だけ回が起きる）
orca automations create --bot 001 --name "判断ボタンの受け取り" --trigger "*/5 * * * *" --runs-in chat \
  --precheck "python3 ~/git-repos/scripts/watch_ask_inbox.py check --bot 001" \
  --prompt "python3 ~/git-repos/scripts/watch_ask_inbox.py pending --bot 001 の各行を、item のアイテムに comment の文で orca bot item comment し、済んだら done <ask_id>。item が test の行はコメントせず done だけ。そのあと watch-ask の「受ける」4〜5 で進める"
```

## 未確認

- Watch の通知にカードの題と本文がどこまで出るか（カードの fallback text の作られ方は Orca 側）。
- iPhone の Slack でボタンを押した時、アプリ内ブラウザで自動の POST が動くか（動かなければ［これで答える］を押す）。
- ボットの別チャット（automation の回）から、そのアイテムにコメントできるか。
- `orca slack edit` は文字だけを差し替える。カード（題・ボタン）が消えて文に置き換わるか、カードが残るか（Slack の chat.update は blocks を渡さないと残す仕様）は Orca Cloud 側次第で、最初の実地で確かめる。残る場合も ✅ のリアクションは付く。ボタンで答えた問いは再度押しても「もう受けています」。声で答えた後に残ったボタンを押すと遅れた答えとして届く（DM の印は先の答えのまま）。

## 判断デスクの行を自動で「回答済み」にする（2026-12-12・大佐の判断）

- 紐付け: DM を送る時に `--triage-id <triage_items.id>`（繰り返し可）。台帳 `sent.jsonl` の `triage_ids` に残る。DB の列は足さない。
- 閉じる条件: ボタン・`mark-answered`（その DM の紐付けがちょうど 1 つ）／アイテムの答え（`jarvis_orca_item_decisions_sync.py` が新しく記録した action=answer。そのアイテムに送った DM の紐付けの合わせがちょうど 1 つ。問いが複数で一部だけ答えた時＝payload.unanswered がある行は閉じない）。
- 閉じない: 紐付け無し・2 つ以上・`pending` 以外・読めない時・dry-run・見送りやただのコメント。行はそのまま残る。消去はしない。
- 記録はデスクの「5 回答済み」と同じ: `triage_items.status=done`＋`payload.loopware_action.action=answered`、判断ログは `action=answered`（判断済み側）。外へは何も送らない（Gmail 既読・Slack・Todoist なし）。
- 本体: `scripts/watch_ask_triage.py`、テスト: `scripts/tests/test_watch_ask_triage.py`。

## 同じ案件の質問は朝と夜にまとめる（2027-01-02・アイテム889・松野さん決定）

通知は「判断・答え・対応」だけ。同じ案件の質問が1日に何回も出る時は、朝と夜にまとめる。

- 「同じ案件」＝同じボット・同じアイテム（待ち行列の置き換え `supersede`／`collect` と同じ物差し）。
- その日の**最初の問い**は今までどおり30分の回で出す。**その日もう出した案件の2回目以降**だけ、待ち行列に置いて朝・夜の回（`watch_ask_lib.DIGEST_SLOT_HOURS`＝7時台・21時台）に出す。置いた問いは取り下げない・外さない。
- すぐ出す例外: ①期限のある物・急ぎ＝`--now`（待ち行列を通らない）②やり取りの最中＝前の問いに答えてから2時間以内の続き（`CONVERSATION_SEC`）③松野さんへの答え＝この道（問い）ではない。
- precheck（AI を起こすかの判定）も同じ条件で数えるので、置いている間は大佐の回を起こさない。
- 朝・夜の時刻は `DIGEST_SLOT_HOURS` だけで変える。launchd・定時の時刻は変えていない。

