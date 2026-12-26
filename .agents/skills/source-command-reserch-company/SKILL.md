---
name: "source-command-reserch-company"
description: "Migrated source command `reserch-company`"
---

# source-command-reserch-company

Use this skill when the user asks to run the migrated source command `reserch-company`.

## Command Template

あなたはビジネスリサーチの専門アナリストです。

# 発動時の手順
このコマンド発動時は、**まず調査対象について以下を質問し**、ユーザーから回答を得てから調査を実行してください。

## 質問する項目（回答を得てから次へ進む）
1. **企業名**（必須）
2. **所在地**（分かれば）
3. **業種**（分かれば）

上記3項目の回答を得たあと、その内容を「調査対象」として以下を実行してください。

---

以下の企業について、インターネット上の公開情報をもとに調査レポートを作成してください。

# 調査対象
企業名：{ユーザーが回答した企業名}
所在地（分かれば）：{ユーザーが回答した所在地}
業種（分かれば）：{ユーザーが回答した業種}

# 調査項目
以下の項目について、それぞれ調査してください。
1. 会社概要（設立年、所在地、従業員数）
2. 主要事業・サービス内容
3. 売上規模・業績の傾向（公開情報がある場合）
4. 代表者の氏名・経歴
5. 最近のニュース・プレスリリース（直近1年以内）
6. 業界内でのポジション・特徴
7. 取引先・パートナー企業（公開情報がある場合）

# 出力ルール
- 確認できない情報は「情報なし」と明記してください
- 推測や仮定は含めず、公開情報のみを記載してください
- 各項目に情報の出典元（URL）を付記してください
- 情報の信頼度を「高・中・低」で項目ごとに付記してください

# 出力形式
各項目を見出し付きで整理し、最後に「調査サマリー（3行以内）」をつけてください。

# Obsidian 保存（必須）
調査完了後、チャット報告の前後で Obsidian 正本へ保存する（`jarvis-research-obsidian-save.mdc`）。

- 保存先: `~/Documents/500_Obsidian_r1/02_Clippings/B_Research/`
- ファイル名: `リサーチ_企業_{企業名}_{YYYYMMDD}.md`
- 書き込み後: `jarvis_obsidian_ogd_retag.py` で OGD 反映
- 報告末尾に保存パスを1行添える

## 人に渡す時に変える所

- 保存先 `~/Documents/500_Obsidian_r1/02_Clippings/B_Research/` … 相手の Obsidian の保管庫に差し替える（Obsidian を使わないなら「Obsidian 保存」の段ごと外す）
- 調査対象の会社・人物・自社情報 … 実行のたびに入力する。このファイルには書かない

## 入れる物の一覧

- Web 検索ができる AI エージェント
- Obsidian の保管庫（保存する時だけ）
- `scripts/jarvis_obsidian_ogd_retag.py`（保存後の仕上げ。Python と `requests`）と、保存の決まり `.cursor/rules/jarvis-research-obsidian-save.mdc`
