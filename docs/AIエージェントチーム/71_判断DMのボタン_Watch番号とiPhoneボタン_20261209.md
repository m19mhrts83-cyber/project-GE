# 判断 DM のボタン（Watch 用の番号の文＋iPhone 用のボタンを 1 通に）

2026-12-09 松野さん了承・試行中。watch-ask（番号で返す DM）に、iPhone で押せる URL ボタンを足した形。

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

- 届ける道を 5→6 の 2 段にした理由: `orca bot item comment` はボットのチャットからしか打てない（precheck・ターミナルからは「Only a bot writes items, from one of its own chats」で断られる・12/9 確認）。押されていない間は precheck で回を飛ばすので AI の枠を使わない。
- 番号で返した（3a）時と、ボタン（3b）が両方来たら、先に来た方で進め、後の方は「もう答えあり」として扱う。

## 設定

- 宛先: `.env.jarvis_private` の `MATSUNO_SLACK_USER_ID`（リポには書かない）。`--to` で上書きできる。
- 署名の鍵: `WATCH_ASK_ACTION_TOKEN`。未設定の間は物件ゲートの鍵で署名・照合（`ACTION_KEYS_STRICT=1` の時は必須）。
- 表: `watch_ask_picks`（migration `apps/jarvis-dashboard/supabase/migrations/20261209_watch_ask_picks.sql`）。題・Slack ID は入れない。

## 使い方

```sh
# 試し（送る前に --dry-run で形を見る）
python3 scripts/watch_ask_post.py --bot-id 001 --bot-name 大佐 --item test \
  --question "ボタンの試し" --option "押せた" --option "押せない" --recommend 1

# 受け取りの定時（大佐・5分おき・押された時だけ回が起きる）
orca automations create --bot 001 --name "判断ボタンの受け取り" --trigger "*/5 * * * *" --runs-in chat \
  --precheck "python3 ~/git-repos/scripts/watch_ask_inbox.py check --bot 001" \
  --prompt "python3 ~/git-repos/scripts/watch_ask_inbox.py pending --bot 001 の各行を、item のアイテムに comment の文で orca bot item comment し、済んだら done <ask_id>。item が test の行はコメントせず done だけ。そのあと watch-ask の「受ける」4〜5 で進める"
```

## 未確認

- Watch の通知にカードの題と本文がどこまで出るか（カードの fallback text の作られ方は Orca 側）。
- iPhone の Slack でボタンを押した時、アプリ内ブラウザで自動の POST が動くか（動かなければ［これで答える］を押す）。
- ボットの別チャット（automation の回）から、そのアイテムにコメントできるか。
