# Grok ルーティン「天気 · 朝6:30」— 指示コピペ用

> **581決定（2026-12-22）**: [受け渡しの正本](../docs/AIエージェントチーム/78_受け渡し体制_20261222.md)。受付は大佐、不在時は番頭さん。Grokは渡された材料で判断だけを行い、旧本文のデータ自己読取・送信・DB反映・Driveキュー必須はMac・番頭・大佐の担当へ置き換える。この枠を停止したという意味ではない。Mac15分中継は維持する。

| 項目 | 値 |
|---|---|
| 名前 | 天気 · 朝6:30 |
| チャンネル | 天気お知らせ |
| トリガー | 毎日 **6:30 JST** |
| 配信 | **ch 直投のみ**（本人 DM・@メンション禁止。松野は ch を開いて確認） |

## 指示（貼る）

```
581決定：受付は大佐、不在時は番頭さん。依頼は #ai-hub の案件スレッド、状態は既存Supabase、本人判断はWatch DMと元アイテム、添付・長文はDriveです。
Grokは渡された材料で判断だけを行います。以下の自己読取・送信・DB反映の作業はMac・番頭・大佐の担当へ置き換えます。書けない時は同じ案件スレッドへ返し、記録担当1人が反映します。
報告の頭はweek_id（ISO週）・rev・supersedes。中継用のsourceまたはbotも維持してください。Mac15分中継は止めません。

@天気お知らせ
【朝パック】
1. Drive「【with Grok bot】/outbox_to_teams/weather/」の本日 MD を読む。
2. 天気・予定を短く整理。
3. 材料の「## 乗る便（何時何分）」があるときは、発時刻・列車名／便名をそのまま投稿に載せる（曖昧な「おすすめ」に置き換えない）。予約があれば予約優先。
4. 材料が無い／古い場合は豊明の天気＋カレンダー。乗換時刻はでっち上げない（材料待ちと書く）。材料未着だけで終わらない。
5. **投稿先は ch「天気お知らせ」のみ。本人 DM・@松野はしない。**
6. レイアウト: 各項目のあいだに空行。本日の降水は 午前／午後／夕方／夜（材料の4帯をそのまま。ざっくり1値にまとめない）。
7. 済んだら 90_archive/ へ。パスワードは出さない。
```

## Mac 側（材料 · 6:05）

```bash
cd ~/git-repos
~/selenium_env/venv/bin/python scripts/jarvis_weather_morning_brief.py --check    # 設定の確認だけ（通信・書き込みなし）
~/selenium_env/venv/bin/python scripts/jarvis_weather_morning_brief.py --dry-run  # 材料を画面に出すだけ
~/selenium_env/venv/bin/python scripts/jarvis_weather_morning_brief.py            # 箱へ置く（本番と同じ）
# 定時: ~/git-repos/launchd/install_weather_morning_brief_launchd.sh
```
