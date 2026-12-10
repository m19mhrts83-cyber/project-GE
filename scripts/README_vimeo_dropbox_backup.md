# Vimeo → Dropbox 退避（試作）

神大家の講座動画（Vimeo・約500本、ほぼ講師の個人アカウント所有）を Dropbox にも確保するための試作。
比較と運営向けの説明は OneDrive `P806_神大家AI推進/6.協議・相談の記録/20261211_Vimeo退避の効率化/`。

- スクリプト: `scripts/vimeo_dropbox_backup.py`（標準ライブラリだけ。追加の AI API は使わない）
- テスト: `scripts/tests/test_vimeo_dropbox_backup.py`（偽の API で動かす。ネットワーク・実アカウント不要）
- 状態: **試作。実アカウントではまだ動かしていない**（2026-12-11）

## しくみ（案A: 所有者が読み取り用のトークンを発行）

| 工程 | 実行者 | 中身 | 保存先 |
| --- | --- | --- | --- |
| 1 inventory | プログラム | `GET /me/videos` で一覧（100本ずつ）。本数・合計容量・合計時間・元ファイルの有無を集計 | `<dest>/_meta/inventory.json` |
| 2 download | プログラム | 1本ずつ `GET /videos/{id}` でリンクを取り直し（リンクは時間で切れる）、元ファイル（source）→無ければ一番大きい画質を `.part` に落とす。サイズ一致を確かめてから本名に変える | `<dest>/<Vimeoのフォルダ名>/<動画ID>_<題名>.<拡張子>` |
| 記録 | プログラム | 1本ごとに `done / failed / no_link` を書く。止まっても同じコマンドで続きから（途中の `.part` は Range で続き） | `<dest>/_meta/state.json` |
| 3 summary | プログラム | 済み・未了・失敗・リンク無しの本数と容量 | 画面 |

- 保存先 `--dest` は Mac の Dropbox 同期フォルダの中を指定する。Dropbox へのアップロードは Dropbox アプリに任せる（Dropbox のトークンは要らない）
- 保存先の空きが 5GB を割りそうなら止める。済みの分を Finder で「オンラインのみ」にしてから再開する
- API の残り回数（`X-RateLimit-Remaining`）が少なければ戻るまで待つ。429・5xx は待って再試行
- 401（トークン無効・取り消し済み）と 403（範囲かプラン不足）はその場で止める

## トークン

- 名前: `VIMEO_ACCESS_TOKEN`。環境変数か `--env-file <.env>` から読む。**値は表示もログ出力もしない**。リポ・Slack・MD に書かない
- 範囲: `public` `private` `video_files` だけ（`upload` `edit` `delete` は付けない＝動画を変えたり消したりできない）
- 置き場の候補: `~/git-repos/.env.jarvis_private` か、作業用の別 `.env`（どちらにするかは未決定）
- 終わったら所有者が Vimeo の開発者ページでトークン（またはアプリごと）を消す

## 使い方（Mac）

```bash
# 1) 一覧と容量だけ（ダウンロードしない）。まずこれで容量を見て保存先を決める
python3 scripts/vimeo_dropbox_backup.py inventory --dest "<Dropbox内の保存先>" --env-file ~/git-repos/.env.jarvis_private

# 2) 少しだけ試す（3本・または 20GB まで）
python3 scripts/vimeo_dropbox_backup.py download --dest "<同じ保存先>" --env-file ~/git-repos/.env.jarvis_private --limit 3
python3 scripts/vimeo_dropbox_backup.py download --dest "<同じ保存先>" --env-file ~/git-repos/.env.jarvis_private --max-gb 20

# 3) 状況
python3 scripts/vimeo_dropbox_backup.py summary --dest "<同じ保存先>"
```

同じ `download` をくり返せば、済みを飛ばして続きから進む。失敗した動画も次の実行で再挑戦する。

## 無料アカウントで試せること

アカウントの作成・登録はしていない（松野さんの無料アカウントの有無は未確認）。試すなら:

1. 松野さんの Vimeo 無料アカウントに 3分程度の動画を1本上げる
2. 開発者ページでアプリを作り、`public` `private` `video_files` のトークンを発行して `.env` に入れる
3. `inventory` が一覧・時間を出せるかを見る
4. `download` は、無料プランでは自分の動画を落とせない（Vimeo ブログ）ため、`no_link` になるのが期待どおり。
   ダウンロードそのものの確認には有料プラン（所有者のアカウント）が要る
5. 終わったらトークンを消す

## まだ確かめていないこと

- 所有者のアカウントのプラン（2026年10月の新プラン Free / Creator / Core / Professional / Studio のどれか）
- API の `download` 欄が使えるプラン。Vimeo ヘルプは旧名（Standard・Advanced・Pro・Business・Premium・Enterprise）で書いていて、新プランとの対応は未確認
- 元ファイル（source）が残っているか。アップロード前に「元ファイルを保存」を有効にしていた有料アカウントだけに残る。無ければ一番大きい画質（例 1080p）を落とす
- 実際の合計容量（inventory で分かる）と Dropbox 側の空き容量
