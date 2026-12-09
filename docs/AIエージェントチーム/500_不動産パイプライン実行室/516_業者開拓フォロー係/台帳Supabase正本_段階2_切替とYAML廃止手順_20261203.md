# 業者開拓台帳の Supabase 正本化・段階2（切替と YAML・B64 をやめる手順・2026-12-03）

対象: S2 地場業者（re）・S9 管理会社（mgmt）。S4 修繕台帳は今回の範囲外（YAML のまま）。

## 現在の状態（2026-12-09）

**YAML 台帳（re / mgmt）は廃止。正本は Supabase の業者表だけ。** 松野さん了承 12/8。

| 項目 | 状態 |
|---|---|
| 最後の写し | 済。非公開リポ `project-GE-private` のブランチ `archive/kurashift-vendor-ledger-20261209` の `archive/kurashift_vendor_ledger_20261209/`（表から書き戻し・re 514・mgmt 93・全列一致） |
| YAML 無しの動作確認 | 済。下の「廃止の記録」 |
| Mac の YAML 2本の改名 | 松野さん実行待ち（エージェントの権限では止まる） |
| Secret 2本の削除 | 松野さん実行待ち（同上） |

実行待ちの2つ（Mac のターミナルで）:

```bash
cd ~/git-repos
mv -n config/kurashift_re_vendor_list.yaml config/kurashift_re_vendor_list.yaml.retired-20261209
mv -n config/kurashift_mgmt_vendor_list.yaml config/kurashift_mgmt_vendor_list.yaml.retired-20261209
gh secret delete KURASHIFT_RE_VENDOR_LIST_B64 -R m19mhrts83-cyber/project-GE
gh secret delete KURASHIFT_MGMT_VENDOR_LIST_B64 -R m19mhrts83-cyber/project-GE
```

下の「何が変わるか」「切替の順番」「切替の記録」は切替時（12/3）の記録。

## 何が変わるか

| 項目 | 段階1まで | 段階2（`JARVIS_VENDOR_LEDGER_BACKEND=supabase`） |
|---|---|---|
| 正本 | `config/kurashift_{re,mgmt}_vendor_list.yaml` | `kurashift_re_vendors` / `kurashift_re_mgmt_vendors`（＋設定 `kurashift_vendor_list_settings`） |
| 読む道具 | YAML を読む | `load_list()` が表から読む（形は YAML と同じ） |
| 書く道具 | YAML を書き、sync で表へ全行投影 | `save_list()` が**変わった社・列だけ**表を更新（消えた社は消さない） |
| `--mark` / `--apply-marks` | YAML を直接書き換え | 記録表 `kurashift_vendor_marks` へ INSERT（`source=orca`、日報メールは `hawk`）してすぐ反映 |
| YAML→表 sync | 15分〜毎回全行 upsert | 何もしない（上書き事故防止） |
| GHA 見守り | B64 Secret から YAML を復元 | 表を直接読む（re/mgmt の B64 は使わない） |
| B64 Secret 追従 | 台帳が変わるたび `gh secret set` | re/mgmt はしない |

- 列に無い YAML のキー（`nurture_last_sent_at` など）は `ledger_extra`（jsonb）に入り、読むと元のキーに戻る。
- `notes` は 1000 字、`last_result` は 500 字で切っていた（旧 sync）。段階2は全文。
- `--mark` の振る舞いは `--apply-marks` と同じ規則になる: すでに送信済みの社へ `contacted` を再度付けても日付は変えない。
  変えたい時は `--note` に日付を書くのではなく、松野さん判断で表を直す（今まで `--mark` は毎回今日の日付で上書きしていた）。
- テストや取込で台帳のパスを指定した時（`LIST_PATH` 差し替え・`path=` 指定）は常に YAML。

## 切替の順番（大佐／Mac）

1. マイグレーション `apps/jarvis-dashboard/supabase/migrations/20261203_kurashift_vendor_ledger_stage2.sql` を本番へ適用（列と設定表を足すだけ）。
   **PR のマージより先に**（マージ後の YAML sync が新しい列を書くため）。
2. PR をマージし、Mac の main を最新にする。
3. Mac で移し替えと照合（値は出ない。件数・状態の集計・列ごとの不一致件数だけ）:
   ```bash
   cd ~/git-repos && set -a && source .env.jarvis_private && set +a
   ~/selenium_env/venv/bin/python scripts/jarvis_vendor_ledger_migrate.py --apply   # 終了コード 0 で一致
   ```
4. 切替: `.env.jarvis_private` に `JARVIS_VENDOR_LEDGER_BACKEND=supabase` を足す。GitHub のリポ変数
   `JARVIS_VENDOR_LEDGER_BACKEND=supabase`（Settings → Variables。`kurashift-vendor-outreach-stall.yml` が読む）。
   3 と 4 の間に YAML が書かれたら、もう一度 3 を流す。
5. 確認（YAML を読まずに動くか）: YAML を一時的に別名にして（消さない）次を流し、エラーが無いこと。
   ```bash
   mv config/kurashift_re_vendor_list.yaml{,.stage2-hold}; mv config/kurashift_mgmt_vendor_list.yaml{,.stage2-hold}
   py=~/selenium_env/venv/bin/python
   $py scripts/jarvis_kurashift_vendor_list.py --summary
   $py scripts/jarvis_kurashift_mgmt_vendor_list.py --summary
   $py scripts/jarvis_vendor_outreach_stall_runner.py --dry-run --lane all
   $py scripts/jarvis_kurashift_vendor_marks_apply.py --dry-run
   $py scripts/jarvis_vendor_nurture_due.py --dry-run
   $py scripts/jarvis_grok_bucho_mail_apply.py --dry-run
   $py scripts/jarvis_vendor_ledger_store.py          # 件数と状態の集計
   gh workflow run kurashift-vendor-outreach-stall.yml -f dry_run=true -f lane=all
   mv config/kurashift_re_vendor_list.yaml{.stage2-hold,}; mv config/kurashift_mgmt_vendor_list.yaml{.stage2-hold,}
   ```

## 切替の記録（2026-12-03 JST 早朝・Claude）

- 移し替え直前の照合: re 510・mgmt 88、件数・状態の集計・全列・設定が YAML と表で一致（終了コード 0）。
- YAML を外した作業ツリーで確認: 台帳 `--summary`・`--next`・`--mark --dry-run`・stall runner・定期情報・日報メール取込・生存確認・照合・問合せ窓口・記録表の反映がすべて表から動いた。
- 切替: Mac `.env.jarvis_private` に `JARVIS_VENDOR_LEDGER_BACKEND=supabase`、GitHub リポ変数に同じ値。GHA 見守りの dry-run は「S2/S9 は表から直接読む（B64 不使用）」で成功。
- YAML ファイルと B64 Secret は消していない（切替時点の内容のまま残る）。

## 元に戻す（YAML 正本へ）

2026-12-09 の廃止で、この戻し方は通常は使わない。戻すと決めた時は、**表 → YAML の書き戻しが先**（古い写しを正本にしない）。

1. `jarvis_vendor_ledger_migrate.py --export-yaml`（終了コード 0 で表と一致）。
2. `.env.jarvis_private` の `JARVIS_VENDOR_LEDGER_BACKEND` の行と、GitHub リポ変数を消す。
3. GHA 見守りの re/mgmt の B64 Secret と workflow の env 2行を戻す（Secret を削除した後は作り直し）。

## 廃止の記録（2026-12-09・Claude）

- 事前確認（大佐）: 記録表は hawk 74・orca 17、未反映 0、失敗 2（12/2 の日報本文の書き損じ ID。台帳とは無関係）。切替後の台帳の不具合の報告なし。
- 書き戻し前の差: 12/2 で止まった YAML より表が re +4社・mgmt +5社。`--export-yaml` 後は全列一致（終了コード 0）。
- **訂正**: 旧手順の「YAML は非公開リポ（`private_data_sync.py`）に写っている」は誤り。`config/private_sync_paths.txt` に台帳の行は無く、非公開リポの履歴にも一度も入っていなかった。今回の専用ブランチが最初の写し。
- 写しを非公開リポの main に置かない理由: `private_data_sync.py restore` は main のファイルを Mac の同じ場所へ書き戻すため。ブランチはマージしない。
- 表の予備は、毎晩の `supabase-nightly-backup.yml`（非公開リポ）にも入る。
- YAML の無い作業ツリーで確認: `--summary`・`--next 3`・`--mark --dry-run`（re / mgmt）、記録表の反映 dry-run、stall runner dry-run（s2 / s9）、定期情報 dry-run がすべて表から動いた。
- GHA 見守り dry-run（run 48192323558）: 「S2/S9 は表から直接読む（B64 不使用）」で成功。
- 環境変数なしで台帳を保存しようとした時は、見本から YAML を作り直さずに止める（`save_list`）。
- 残り（任意）: YAML 投影の sync 2本・secret sync・stall の YAML 復元など、切替前の分岐の削除。

## 日報メールの --mark が入らなかった件（2026-12-06）

- 症状: 12/3〜12/5 の日報の管理会社（mgmt-）送信が台帳に入らず pending のまま → 516 見守りが「送った記録が無い」と誤検知（該当 4 社は 12/6 に手で反映済み）。
- 原因: 段階2（Supabase 正本）ではなく、**日報メール本文の固定幅の折り返し**。mgmt- の id は長いので
  `--mark mgmt-… --status` と `contacted --note "…"` の 2 行に分かれ、1 行ずつ読む取込で落ちていた（失敗にもならず黙って消えた）。
  re（S2）側も note の途中で折り返され、note の日付・discovered_url が欠けていた（id は短いので行は入っていた）。
- 直し: `jarvis_kurashift_vendor_list.parse_mark_lines` が、ちぎれた --mark 行を次の行と継いでから読む
  （空行・別の `--mark`・`📎` 見出しで止める）。継いでも `--status` の値が無い行は「飛ばした行」として結果とログに残す。
  `--at YYYY-MM-DD` が行にあれば送信日に使う（無ければ note の日付 → メールの日付）。
  note に ` | ` を含む再掲（`… | discovered_url:…`）が毎回 notes に重ねて足される問題も直した（冪等）。
- 確認: 実メール（12/1〜12/6）を Supabase 正本のまま dry-run で読み、mgmt 行がすべて解析されること・
  すでに反映済みの社は状態・日付が変わらず notes の追記だけになることを確かめた（台帳には書いていない）。
