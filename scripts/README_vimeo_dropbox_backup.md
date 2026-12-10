# Vimeo → Dropbox 退避（運営の PC で動かす形）

神大家の講座動画（Vimeo・約500本、ほぼ講師の個人アカウント所有）を、運営の Dropbox にも確保するための道具。
比較表と運営向けの手順書は OneDrive `P806_神大家AI推進/6.協議・相談の記録/20261211_Vimeo退避の効率化/`。

## 前提（2026-12-11 方針変更）

- **動かすのは運営（トークンを受け取った人）の PC**。開発側（松野・AI）はトークンも動画も受け取らない・見ない
- トークンは動画の持ち主 → 運営の担当者の間だけで受け渡す。実行のたびに画面に出ない入力で貼るか、その PC の環境変数 `VIMEO_ACCESS_TOKEN`。ファイル・ログには書かない
- 保存先は運営の Dropbox の、開発側と共有していないフォルダ（WeStudy の共有フォルダには置かない）
- 通信先は Vimeo だけ（`api.vimeo.com` と Vimeo のダウンロード用リンク）。ダウンロード用リンクにはトークンを付けない
- トークンの範囲は `public` `private` `video_files` だけ（変更・削除の範囲は付けない）。終わったら持ち主が削除する

## ファイル

| ファイル | 用途 |
| --- | --- |
| `scripts/vimeo_dropbox_backup.ps1` | **主**。Windows（PowerShell 5.1 / 7）。インストール不要。UTF-8（BOM 付き）で保存（5.1 で日本語を化けさせないため。BOM を消さない） |
| `scripts/vimeo_dropbox_backup.py` | 従。Mac（Python 3 標準ライブラリだけ） |
| `scripts/tests/test_vimeo_dropbox_backup_ps1.py` | 偽の Vimeo（127.0.0.1）に向けて pwsh で実際に動かすテスト。pwsh が無ければ飛ばす（GitHub の ubuntu ランナーにはある） |
| `scripts/tests/test_vimeo_dropbox_backup.py` | Python 版のテスト |

どちらも同じ記録の形（`<保存先>/_meta/inventory.json`・`state.json`）なので、途中で Windows と Mac を入れ替えても続きから進む。

## 動き

| モード（ps1） | Python 版 | 中身 |
| --- | --- | --- |
| `-Mode estimate` | `inventory` | 一覧を取り、本数・合計容量・合計時間・保存先の空きを出す。ダウンロードしない |
| `-Mode try1` | `download --limit 1` | 1本だけ保存して試す（ps1 は成否にかかわらず1本で止める） |
| `-Mode all` | `download` | 済みを飛ばして残りを全部。1本ずつリンクを取り直し、元ファイル（source）→無ければ一番大きい画質。`.part` に落とし、大きさが合ってから本名へ。止まったら同じ操作で続きから（`.part` も続きから） |
| `-Mode summary` | `summary` | 済み・未了・失敗・保存できないの本数と容量（Vimeo に接続しない） |

- 保存先の空きが 5GB を割る前に止まる（Dropbox で済みの分を「オンラインのみ」にしてから再開）
- Vimeo の回数制限（`X-RateLimit-*`）・429・5xx は待って再試行。401（トークン違い・削除済み）と 403（範囲・プラン不足）はその場で止める
- `-Limit N`・`-MaxGB X`（Python 版は `--limit`・`--max-gb`）で1回の量を区切れる

## 実行例

Windows（スタート →「PowerShell」と入力して開く）:

```powershell
cd $HOME\Downloads
powershell -ExecutionPolicy Bypass -File .\vimeo_dropbox_backup.ps1 -Mode estimate -Dest "$HOME\Dropbox\Vimeo退避"
powershell -ExecutionPolicy Bypass -File .\vimeo_dropbox_backup.ps1 -Mode try1 -Dest "$HOME\Dropbox\Vimeo退避"
powershell -ExecutionPolicy Bypass -File .\vimeo_dropbox_backup.ps1 -Mode all -Dest "$HOME\Dropbox\Vimeo退避"
```

Mac（ターミナル）:

```bash
python3 vimeo_dropbox_backup.py inventory --dest ~/Dropbox/Vimeo退避
python3 vimeo_dropbox_backup.py download --dest ~/Dropbox/Vimeo退避 --limit 1
python3 vimeo_dropbox_backup.py download --dest ~/Dropbox/Vimeo退避
```

## テストの回し方（開発側）

```bash
python3 -m unittest scripts/tests/test_vimeo_dropbox_backup.py scripts/tests/test_vimeo_dropbox_backup_ps1.py
# pwsh を入れていない Mac では、公式の tar.gz を作業用フォルダに展開して PWSH_PATH=<展開先>/pwsh を付ける
```

偽の API への向け替え（`VIMEO_API_BASE_FOR_TEST`）は `http://127.0.0.1:<port>` だけ受け付ける。ほかの宛先にトークンが飛ぶことはない。

## まだ確かめていないこと

- Windows PowerShell 5.1 の実機での動作（テストは PowerShell 7 で実施。5.1 で使えない書き方は避けた）
- 動画の持ち主のプラン。無料では持ち主でも自分の動画を落とせない。API の `download` 欄が使えるプランは、ヘルプが旧プラン名で書いており、2026年10月の新プランとの対応は分からない
- 元ファイル（source）が残っているか（アップロード前に「元ファイルを保存」を有効にした有料アカウントだけ）
- 実際の合計容量と、運営の Dropbox の空き
