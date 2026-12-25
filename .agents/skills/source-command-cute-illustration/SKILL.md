---
name: "source-command-cute-illustration"
description: "Migrated source command `cute-illustration`"
---

# source-command-cute-illustration

Use this skill when the user asks to run the migrated source command `cute-illustration`.

## Command Template

# 画像スタイル
## 目的
・初心者向けに優しく説明する資料


## スタイル指定
- 日本のビジネス書・解説本でよく使われる「ゆるいイラスト」スタイル
- 線：黒の細いペン線、手描き感のあるやや不均一な線（デジタルだが手描き風）
- 塗り：水彩風の淡い色（クリーム、薄い青、薄いオレンジ、薄い緑）、べた塗りではなくムラのある塗り
- 人物：2〜3頭身のデフォルメキャラ、丸い顔、シンプルな表情（点の目、線の口）
- アイコン・オブジェクト：シンプルな線画＋淡い色、影なし、フラット

## 色彩
- important：背景：白（#FFFFFF）
- メインカラー：黒（線）、薄いオレンジ/黄色（強調・見出し背景）
- アクセント：薄い青、薄い緑、薄いピンク
- 強調：赤（×マーク、重要ポイント）、緑（✓マーク、OK）

## レイアウト
- グリッド状に情報を配置（1～4列）
- 各セルに「イラスト＋短いテキスト」のセット
- 見出しは黄色/オレンジの帯やマーカー風の背景
- 矢印は手描き風、曲線的

## 人物表現
- 頭身：2〜3頭身
- 髪：シンプルな塊で表現
- 服：青、グレーなど落ち着いた色のシンプルな服
- 表情：◯と線だけで表現（困った顔、笑顔、考え中など）
- ポーズ：説明的なジェスチャー（指さし、腕組み、PC操作など）

## テキスト
- フォント：丸ゴシック風、手書き風
- サイズ：大きめ、読みやすさ重視
- 配置：イラストの横または下に短いキャプション
- 強調：黄色マーカー風のハイライト、太字

## 避けるべき要素
- リアルな人物描写
- グラデーション
- ドロップシャドウ
- 複雑な背景
- 3D表現

---

## NotebookLM / Nano Banana Pro でスライド全体に適用するとき

1. **NotebookLM にソースとして追加する単体ファイル**: [`docs/N1_NotebookLM/NotebookLM_マスタースタイル_cute-illustration.md`](../docs/N1_NotebookLM/NotebookLM_マスタースタイル_cute-illustration.md)（ミラー: `215_神・大家さん倶楽部/N1_NotebookLM/`）。運用の文脈は [`運用まとめ_会話からの記録.md` の §3.5](../docs/N1_NotebookLM/運用まとめ_会話からの記録.md) を参照。
2. **NotebookLM** でノートにソースを入れたあと、**チャットの最初**で「登録済みマスタースタイルに従うこと」「Studio で生成する**すべてのスライド画像**がこのスタイルに従うこと」と明示する（全文のコピペは上記 MD 内にも記載）。
3. **Studio** を開き、画像モデルに **Nano Banana Pro**（利用可能なら）を選ぶ。スライドごとに §3.5 の短い「追い一文」を足してもよい。
4. **公開 HTML** は `docs/css/slides-cute.css` を使うデッキ（例: `*_cute.html`）と見た目を揃える。全体フローは [`.cursor/commands/dx-slides-from-outline.md`](dx-slides-from-outline.md) を参照。

## 人に渡す時に変える所

- 個人の値は無い。色・線・頭身などの好みは、相手の見た目の決まりに合わせて本文を直す
- NotebookLM に入れる単体ファイル `docs/N1_NotebookLM/NotebookLM_マスタースタイル_cute-illustration.md` … 本文を直したら、こちらも同じ内容にそろえる

## 入れる物の一覧

- 画像を作れる AI（NotebookLM の Studio など）
- 公開 HTML にそろえる時は `docs/css/slides-cute.css`
