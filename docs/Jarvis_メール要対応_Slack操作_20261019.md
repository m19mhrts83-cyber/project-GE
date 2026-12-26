# メール要対応 — Slack 操作（2026-10-19）

管理者／パートナーの **要返信・要処置メール** を、業者返信と同型で `#consult` から処理する。

## 方針（4点）

| 柱 | 内容 |
|---|---|
| **入口** | `triage_items`（GHA gmail triage / night_triage）の pending → Slack `#consult` |
| **確認** | ボタン／モーダル＝松野了承（`jarvis-outbound-confirm` の専用フロー） |
| **履歴** | triage `status`（sent / skipped / todoist）＋ `payload.slack_ma_*`／見送り学習は `sync_meta.mail_action_skip_mute` |
| **停止** | `JARVIS_MAIL_ACTION_SLACK_DISABLE=1`／投稿経路未設定 |

## バッチ投稿（件数・要約・2026-10-20／スレ縮約同日）

| 項目 | 正 |
|---|---|
| **件数** | 1バッチあたり **スコア上位最大5件**（`--limit` / `JARVIS_MAIL_ACTION_LIMIT`）。残り pending は次バッチで再評価 |
| **並び** | 新しい順ではなく **対応優先スコア**（priority / kind / lane / 依頼シグナル / 下書き有無 / 物件定例ペナルティ / 鮮度） |
| **Slack形（見るストレス低減）** | **本線ダイジェスト＝短索引のみ**（partner＋件名）。**案件の間は空行1つ**。**コンパクトカードはスレ**（要旨＋ボタン。下書き全文・本文全文は貼らない） |
| **再投稿防止** | (1) バッチ内で **同一 gmail_message_id**（`id` / `gha-*` 二重）や同一 partner+件名+日付 を1件に潰す (2) 直近6時間に **同一 id セット**のダイジェストがあればスキップ（`sync_meta.mail_action_slack_digest` ＋ローカル JSON）。強制は `JARVIS_MAIL_ACTION_REPOST=1` (3) 投稿印付け時に同一 gmail_id の姉妹 pending も `slack_ma_posted_at` |
| **取込の経路違いの双子** | GHA の Gmail 取込（`gmail_message_id` あり）と Mac の `5.やり取り.md` 取込（Gmail の id なし）で同じメールが2行になる。**件名・受信の分が同じで、本文の先頭120字（空白除く）が一致**する時だけ同じメールとみなす（`same_mail_twin`・2026-12-27〜・アイテム660）。(1) 同じ回の候補は1件に（Gmail の id がある行を残す） (2) 別の行がもう出ていれば出さず、`slack_ma_dedupe_sibling_of`＋`slack_ma_dedupe_via=same_mail_twin` の印だけ付ける（出た行の status は問わない） (3) 投稿時に pending の双子にも同じ印。ダイジェストの鍵は写さず、status は変えない。件名が同じでも分・本文が違えば別のメールとして出す。読めない時は従来どおり（重複は出うる） |
| **双子を一緒に閉じる** | 片方を **返信・見送り・回答不要／回答済み**（`lib/mailActionSlackAction.ts`）にした時と、Gmail から返信して **送信済み照合**（`jarvis_triage_sent_match.py`）で閉じた時、**pending の双子だけ**同じ status にする（2026-12-27〜・アイテム660・松野さん決定）。判定は上の `same_mail_twin` と同じ（Python `scripts/jarvis_mail_twin.py`／TS `lib/mailTwin.ts`。同じ答えを `tests/fixtures/mailTwinCases.json` で両方のテストが確かめる）。sibling の印だけでは閉じない。Todoist 追加・後回しでは閉じない。印は `payload.slack_ma_twin_closed`（by・action・status・prev_status・at）と `twin_synced_from`（判断ログに二重に入れない）。**戻し方**: `python scripts/jarvis_mail_twin_reopen.py --by <閉じた側の id>`（既定は読むだけ、`--push` で pending へ。戻した行は以後双子として扱わず、116 が出し直せる） |
| **投稿済みの印を残す** | `triage_items` を取り込み直す upsert は `payload` を丸ごと差し替えるので、GHA の取込（`jarvis_gha_partner_triage.py`／`jarvis_gha_gmail_triage.py`）は書く前に DB 側の `payload` を引き継ぐ（`scripts/jarvis_triage_payload.py`・2026-12-26〜。読めない時は書かない）。新しい取込を足す時も同じ |
| **同時起動** | 投稿スクリプト自身が `.jarvis_state/night_triage/mail_action_t3.lock` を flock してから候補を読む（夜・朝どちらから呼んでも1本ずつ・アイテム553）。待ちは120秒まで、取れなければ投稿せず正常終了。呼ぶ側は同じファイルをロックしない。効くのは同じ Mac の同じ checkout 内だけ（GHA の昼の回は対象外） |
| **スレ投稿** | Bot あり＋ダイジェストあり → カードを `thread_ts` 配下へ。Webhook のみ／`JARVIS_MAIL_ACTION_THREAD_CARDS=0` → 本線に短カード |
| **ボタン** | Bot＋Signing あり→アプリ内。**無い／Webhookのみ→署名URLボタン**（ブラウザ。見送りカード自動削除は Bot 投稿時のみ） |
| **Dashboard詳細** | 「詳細を見る」→ `/mail/{id}`。未ログイン時は `/login?next=/mail/...` → ログイン後に同じメールへ戻る |
| **ダイジェスト定義** | バッチ投稿時の **索引ヘッダ1通**（N件の partner／短い件名）。要旨・操作はスレの個別カード |
| **ダイジェスト同期** | 見送り／返信／Todoist のあと、同一バッチ（`payload.slack_ma_digest_ts`）の **残 pending だけで chat.update**（短索引）。残0なら **chat.delete** |
| **詳細** | Dashboard `/mail/{id}`（「詳細を見る」） |
| **要約** | **Plan A（抽出・LLMなし）**。カード要旨は目安280字まで。負荷／品質が足りなければ Plan B（トップNのみ Flash Lite）→ それでも多いなら件数3へ |
| **Gmail既読** | Slack ダイジェスト／カードに出した件は **Gmail 既読**（物件メール取込と同型）。`gmail_message_id` がある行のみ。`payload.gmail_read_on=slack_ma_digest`。失敗時は morning `jarvis_triage_gmail_read_catchup` が取りこぼしを埋める |

スコアの上げ下げ（抜粋）: `priority=high`・`kind=mail`・partner・「ご確認／お願い／期限」等・下書きありを加点。物件紹介定例・skim・ノイズ件名を減点。  
投稿前除外（下書きが無いとき）: OTP／請求通知／申込完了／Apple Pay完了／販促・メルマガ件名など（運用で徐々に追加）。  
**自分発信除外（2026-10-21）**: From が estate／admin／m19m／法人ドメイン、または estate 送信の BCC 控えが「相手から返信」誤ラベルされた本文は、Slack 投稿・Dashboard 未読の両方から除外。取込側（`gmail_to_yoritoori`）も From 自己は受信追記しない（SENT＝自分から送信が正）。  
**自分発信除外の強化（2026-10-28）**: GHA パートナー行（`gha-p-*`）は `from_email` が空のため本文で判定。冒頭が「〇〇様 お世話になっております。松野です。」型（`株式会社リビングサポート松の松野です` 含む）も自分発信として除外。先頭120字に「松野（真治）様／さま」があれば相手の声として除外しない（Python `looks_like_self_outbound_body` と TS `looksLikeSelfOutboundBody` を同期）。

## ボタン

| 操作 | 意味 |
|---|---|
| **返信する** | 草案モーダル（または URL フォーム）→ Gmail 送信。カードは「送信済み」に置換 |
| **見送り** | 返信不要として閉じる。Slack ボタンからは **カードを1行に縮め、理由タグ（宣伝・通知／対応済み／今は不要／迷う）を任意で出す**（2026-11-08）。「迷う」は判断ログで `hesitated`（NG に混ぜない）。同一バッチのダイジェストは残件更新／残0なら削除。URL ボタン・Dashboard からは従来どおりカード削除 |
| **Todoist追加** | メール返信以外の手配（電話・ポータル・折り返し等）。カードは「登録済」に置換。ダイジェストは残件更新／残0なら削除 |

### 返信モーダル（2026-10-28）

| 欄・ボタン | 動き |
|---|---|
| **送信元** | estate／admin／m19m から選択。既定は受信したアカウント（不明なら estate）。受信と違う送信元を選ぶとスレッドは引き継がない（件名 Re: で新規） |
| **宛先** | `from_email`。無い行（パートナーやり取り md 由来）は本文中の最初の他者アドレスを候補表示。編集可 |
| **返信本文** | 直接修正できる |
| **誤字脱字チェック** | 指示不要のワンボタン。誤字・脱字・変換ミス・敬語の誤りだけ直し、直した箇所を一覧表示（Gemini） |
| **指示で見直し** | 「見直し指示」欄の内容で書き直す（Gemini） |
| **送信** | 選んだ送信元から送る。後回し（Todoist）由来なら Todoist も完了 |

点検は Slack の 3 秒制限のため「⏳ 点検中」を先に出し、結果を `views.update` で本文欄へ戻す（`after()`・`maxDuration=60`）。`GEMINI_API_KEY`（Vercel）が必要。  
GHA パートナートリアージは連絡先一覧の `emails` 先頭を `from_email` に入れる（返信先）。

### チャット（LINE／Chatwork 等）のカード（2026-10-28）

Gmail では返せないため、`kind=chat` のカードは **「返信済みにする」／見送り／Todoist追加**。下書きがあればコードブロックで表示（コピー用）、Chatwork はアプリへのリンク付き。返信はアプリで行い、Slack では記録だけ（`status=sent`・`payload.manual_reply`）。AI は使わない。

### 資料依頼（2026-10-28・段階1）

「下記の書類のご準備をお願いします」等を **LLM なし**で検出（`scripts/jarvis_material_request.py` ⇔ `lib/materialRequest.ts`）。カードに「📎 資料依頼（N件）: …」を表示し、Todoist ボタンは「資料待ちで後回し」。押すと **[資料待ち] タイトル＋品目チェックリスト＋ラベル `資料待ち`・期日3日後**で起票し、期日に「⏰後回し」で再掲。

**段階2・3（候補探索→添付して返信）**: 返信モーダルの「📎 資料を探す」で、依頼品目（または「資料の検索語」欄）を**ファイル名で**検索（AI なし）。

| 項目 | 正 |
|---|---|
| **探す場所** | OneDrive（個人用）`215_神・大家さん倶楽部` 配下（`JARVIS_MATERIAL_ONEDRIVE_ROOT` で変更可）＋ Google Drive（admin）のマイドライブ（自分がオーナーのもの） |
| **使う接続** | 既存の読取専用トークン `MS_GRAPH_*` ／ `GDRIVE_*`（追加の設定なし） |
| **候補** | 最大10件。当たった語の多い順→更新が新しい順。チェックしたものを添付 |
| **送信** | 添付ありは「送信中」に切り替えて応答後に送る（3秒制限のため）。Google ドキュメント類は PDF に変換。合計 18MB まで。失敗したら入力を保ったままフォームに戻る |
| **記録** | `payload.sent_attachments` にファイル名 |

### 後回し（Todoist）の拾い直し（2026-10-28）

| 項目 | 正 |
|---|---|
| **起票** | 「Todoist追加」で **期日＝2日後（JST）＋ラベル `返信待ち`** を付ける（期日なしで埋もれるのを防ぐ） |
| **再掲** | バッチ時に `status=todoist` の行を見て、Todoist タスクが未完了かつ **期日が今日以前** なら「⏰後回し」としてダイジェスト・カードに再掲（既定最大3件 `JARVIS_MAIL_ACTION_WAIT_LIMIT`、同じ行は1日1回） |
| **返信** | 同じカードの「返信する」で送信 → **Todoist タスクも自動で完了**（コメント付き） |
| **見送り** | 再掲カードで見送り → Todoist タスクも完了 |
| **先送り** | Todoist 側で期日を延ばす（313 の延期でも可）→ 期日まで再掲しない |
| **Todoist で完了済み** | 次回バッチで検知し、以後は拾わない（`payload.todoist_closed_at`） |
| **必要な秘密** | `TODOIST_API_TOKEN`（無ければ再掲だけスキップ） |

業者返信（`re-vendor-*`）は本レーン対象外（既存 VR カード）。

## 見送り学習（ベストプラクティス反映）

調査メモ（Gmail mute／Clean Email／Morning Zero）:

- 会話ミュートと送信者ミュートは別。再掲ノイズは **送信者スコープ**が効く
- ミュートは **削除しない**（可逆・スキップ Inbox 相当）
- 狭い鍵（`from:addr`）を優先。ドメイン一括は誤爆しやすいので当面しない
- 閾値（既定 **2 回**連続見送り）に届いても **黙ってミュートしない**（2026-11-08 松野さん判断）。Slack の見送り後カードで「◯回目です。次からも出さない？」→ `今回だけ`（数え直し）／`この送り手は出さない`（ミュート＋残 pending を閉じる）。答えは `owner_decisions`（surface=`triage_rule`）に残る
- **返信する／Todoist追加**で連続カウント（streak）をリセット。`muted` の解除は明示 unmute のみ

実装: `sync_meta` キー `mail_action_skip_mute`（JSON 文字列）。閾値は `JARVIS_MAIL_ACTION_MUTE_THRESHOLD`（既定 2）。

### Dashboard 共有（2026-10-21）

| 項目 | 正 |
|---|---|
| **共有** | Slack 見送り学習と同じ `mail_action_skip_mute` を Dashboard 未読でも読む |
| **除外先** | `/general`・`/partner` の未読一覧／1通フォーカス、ホーム「その他メール」 |
| **判断済み** | Slack／Dashboard で見送り・返信・Todoist にした行は `status` 更新＋ `revalidatePath` でフォーカス／ラジオ相当 UI から消える |
| **ミュート到達時** | 同 From の残 `pending` も `skipped`（`payload.mail_skip_mute_auto`）。unmute は `jarvis_mail_action_mute.py --unmute` |
| **Dashboard スキップ** | 連続見送りカウントも同じレジストリへ学習（Slack と双方向） |

## 合図（116・T1〜T5）

| ID | 内容 |
|---|---|
| T1 | 朝バンドル soft-fail |
| T2 | 平日 12:30 JST GHA `jarvis-mail-action-noon.yml` |
| T3 | `jarvis_night_triage` 末尾相乗り |
| T4 | 手動 `--from-triage` |
| T5 | 朝 `--health --notify-ops`（異常時 `#ops`）。同一種別アラートは6時間クールダウン（`sync_meta.mail_action_health_notify`。強制は `JARVIS_MAIL_ACTION_HEALTH_REPOST=1`） |

## コマンド

```bash
cd ~/git-repos && set -a && source .env.jarvis_private && set +a
~/selenium_env/venv/bin/python scripts/jarvis_mail_action_slack_post.py --from-triage --dry-run
~/selenium_env/venv/bin/python scripts/jarvis_mail_action_slack_post.py --from-triage
# 強制 URL ボタン
~/selenium_env/venv/bin/python scripts/jarvis_mail_action_slack_post.py --from-triage --url-buttons
# 見送り学習
~/selenium_env/venv/bin/python scripts/jarvis_mail_action_mute.py --list
~/selenium_env/venv/bin/python scripts/jarvis_mail_action_mute.py --unmute 'from:addr@example.com'
~/selenium_env/venv/bin/python scripts/jarvis_mail_action_mute.py --close-muted-pending
~/selenium_env/venv/bin/python scripts/jarvis_mail_action_mute.py --health --notify-ops
```

## 秘密

| 変数 | 用途 |
|---|---|
| `SLACK_BOT_TOKEN` / `SLACK_SIGNING_SECRET` | **アプリ内ボタン本線**（Mac・GitHub Secrets・Vercel の3箇所）。無いと URL ボタンに自動フォールバック。取得: `api.slack.com/apps` → **Jarvis AI Team**（Bot User OAuth + Signing Secret）。3先同期: `scripts/jarvis_slack_bot_secrets_sync.py` |
| `SLACK_WEBHOOK_AI_TEAM_CONSULT` | Bot 無し時の投稿（カード自動削除・モーダルは不可） |
| `PROPERTY_GATE_ACTION_TOKEN` / `MAIL_ACTION_TOKEN` | 予備 URL 署名 |
| `TODOIST_API_TOKEN` | Dashboard からの Todoist 起票（Vercel） |
| `JARVIS_MAIL_ACTION_MUTE_THRESHOLD` | 見送り→ミュート閾値（既定 2） |
| `JARVIS_MAIL_ACTION_LIMIT` | バッチ最大件数（既定 5） |
| `JARVIS_MAIL_ACTION_THREAD_CARDS` | `0` でカードのスレ投稿をオフ（本線に短カード） |
| `JARVIS_MAIL_ACTION_SLACK_DISABLE` | 投稿停止 |
| `JARVIS_MAIL_ACTION_GMAIL_READ_DISABLE` | Slack 投稿後の Gmail 既読をオフ |
| `JARVIS_MAIL_ACTION_REPOST` | 既投稿でも再掲（任意） |

## 関連

- 社員: `docs/AIエージェントチーム/100_連絡・物件動向把握室/116_メール要対応係/`
- 業者返信同型: `docs/KURASHIFT_業者返信_Slack操作_20261019.md`（516）
- GenMail レーン推定: `scripts/jarvis_todoist_genmail_propose.py`
- 要フォロー: Todoist `[要フォロー][night_triage]`
## 判断ログ（owner_decisions）への足し込み（2026-11-08）

- 状態変化（sent / skipped / todoist …）は `triage_items` のトリガーが1行残す
- 返信送信時は `payload.slack_ma_action` に `edit_ratio`（0=そのまま〜1=書き直し）・`decide_ms`（モーダルを開いてから送るまで）・`assist`（誤字脱字チェック／見直し／資料検索の回数）・`draft_source` を入れる → トリガーが owner_decisions.payload に写す
- 理由タグは後から最新の判断行の `payload.reason_tags` に付く（`lib/maDecisionLog.ts`）
- 判断後のカードに「✓ 判断ログに記録（今週N件）」を出す（月曜 0:00 JST 起点、surface=triage*）

## 未判断（unseen）と次点（near miss）（2026-11-09）

- 平日 21:00 JST に `jarvis-mail-action-unseen.yml` → `scripts/jarvis_mail_action_unseen.py`。Slack に出して 6 時間以上たっても何も押されていない pending を、owner_decisions に `action=unseen`（outcome=none）で1件ずつ残す。NG（skipped）には混ぜない
  - 1回出したら1回だけ数える（`payload.slack_ma_unseen_at` / `slack_ma_unseen_count`）。出し直したらその回の分をもう1回
  - 理由は聞かない。週次レビューで「未判断N件、理由を1つだけ」聞く材料
- 投稿のとき、枠（既定5件）に惜しくも入らなかった次点 3 件に `payload.slack_ma_near_miss`（score・理由・順位）を付ける（`JARVIS_MAIL_ACTION_NEAR_MISS=0` で止める）
  - ループウェア `/misses?surface=triage` に「惜しくも入らなかった（次点）」として当日から出る。判断は surface=`triage_miss`（wrong=要対応だった／good=出さなくてよい）

## 原文を先に表示する（2026-12-26・アイテム643）

メールカードは、差出人・日時・件名・決めてほしいこと → 原文 → 要点 → AIの読みと案 → 判断ボタンの順。原文は引用・署名・空白を残した `plain_text` で表示する。認証コード・ワンタイム・パスワード・トークン等は値だけを `【伏せ：認証コード】`・`【伏せ：パスワード】`・`【伏せ：トークン】` に置き換え、ラベル・期限・前後の文は残す。「認証コードは以下の通りです。」の次行に置かれた値も伏せる。保存した原文は書き換えない。目次・要点・モーダルの本文表示も伏せる。

### 上流と完全性

一般メールのGmail抽出の既定3,500字制限と、パートナー履歴抽出・GHA取り込み・Mac夜間キュー・Dashboard pushの8,000字制限を撤去。履歴の参考抜粋は原文と別に扱う。DBは既存 `text` 列を使い、列の変更・マイグレーションは不要。

`payload.original_body_version=2` を上流修正版の印とし、`original_body_complete`・`original_body_length`・`original_body_truncated` も残す。原文なし・途中切れ・字数不一致は「原文未確認」。旧版が誤って `complete=true` を付けた物もあるため、ちょうど3,500字・8,000字で版2の印がないデータは再取得まで判断を止める。要約による代用はしない。

511の問合せ催促（`payload.inquiry_reminder`）は、相手の受信原文ではなくこちらが送る物なので、この原文確認の対象外。カードには催促文と個別了承の返信ボタンだけを出し、既存の催促の送信条件・照合・個別了承処理へ渡す。

### Slack投稿と再掲

- 2,800字ずつ同じスレッドへ分け、すべて成功してから最後に判断ボタンを出す。1件は最大8投稿。上限を超える原文は途中までを「全文」として出さず、「原文未確認」とDashboardへの案内だけを出す。BotのないWebhook経路では長文を投稿せず失敗を返す。
- 判断カードまで成功したら `mark_posted` と `mark_reply_wait_posted` の両方で `slack_ma_pending` を消す。後回しの期日再掲・ループウェアで「要対応だった」とされた見落としの再掲は、過去の進捗・目次の重複判定を使わず、新しい目次・新しい札として出す。
- 未確認メールは通常の5件枠に入れず、件数を `original_unconfirmed`、通知の選出数を `unconfirmed_cards` として別に数える。未確認通知は追加で最大5件、通常の判断可能な札を先に出す。次点の順位にも未確認を混ぜない。
- 未確認カードに投稿済み印・Gmail既読を付けない。取り込み直後の別の既読処理も、原文未確認・Slack投稿上限超過のメールを既読にしない。最初に受けた担当が原文をそろえ直し、同じIDの札を更新する。`payload.slack_ma_pending` に札の場所と内容の指紋・成功した投稿位置を記録し、未確認の札を増やさず、原文がそろったら冒頭の札を `chat.update` して続ける。途中失敗も成功済みの原文から繰り返さず、残りから再開する。
- 429は `Retry-After` に従い最大2回待ち直す（1回最大5秒、超過は失敗扱い）。1件の失敗で残りのカードを打ち切らない。投稿の共通予算は180秒、1回のHTTP待ちは最大8秒。既存の呼出元300秒・GHA10分に対して後処理の余裕を残す。
- 目次の投稿済み指紋は、全件の判断カードを出し切った後だけ記録する。未確認・投稿失敗を含む回には記録しない。Slack投稿側のGmail既読も、判断カードまで成功した行だけに付ける。
- 「全文を見る」と「返信する」の受信本文表示上限は12,000字。超過時は返信モーダル・送信処理の両方で止める。古いカード・URLからの判断も、原文の確認と返信表示上限をサーバー側で検査する。

### 残る制限

Slack実機の表示・権限・429の実応答と、旧データの原文再取得は未確認。API送信の結果不明や、送信成功直後に進捗のDB保存が失敗した場合は重複の可能性が残る。判断後に削除・差し替えされるのはボタンの投稿で、分割原文はスレッドに残る。ループウェアの判断デスクは別の8,000字上限があり、このPRでは変更しない。本番DB・送信・マージは行わない。

手動で未確認・途中の札が削除されると、保存された更新先がなくなり同じ行が失敗し続ける可能性がある（今回の修正対象外）。未実装の対処案は、Slackから `message_not_found` が確認できた時だけ古い進捗と参照を退避し、同じ案件IDの新しい札で原文から出し直すこと。権限不足・通信結果不明の場合は進捗を捨てず、復旧確認へ上げる。

送信なしの確認:

```sh
~/selenium_env/venv/bin/python -m unittest discover -s scripts/tests -p 'test_mail_full_text*.py'
node --experimental-strip-types --test apps/jarvis-dashboard/tests/maFullTextView.test.mjs apps/jarvis-dashboard/tests/mailFullTextActions.test.mjs
```
