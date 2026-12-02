# 業者開拓台帳の Supabase 正本化・段階2（切替と YAML・B64 をやめる手順・2026-12-03）

対象: S2 地場業者（re）・S9 管理会社（mgmt）。S4 修繕台帳は今回の範囲外（YAML のまま）。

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

**値を消すだけでは戻さない。** 切替後の変更は表にだけあり、YAML は切替時点で止まっている。
そのまま env を消すと、YAML→表 sync が古い YAML で表を上書きしてしまう。順番:

1. 表 → YAML を書き戻す（今の YAML は `*.before-export-YYYYMMDDHHMM` に退避される。消さない）:
   ```bash
   cd ~/git-repos && set -a && source .env.jarvis_private && set +a
   ~/selenium_env/venv/bin/python scripts/jarvis_vendor_ledger_migrate.py --export-yaml   # 終了コード 0 で一致
   ```
2. `.env.jarvis_private` の `JARVIS_VENDOR_LEDGER_BACKEND=supabase` の行を消す。GitHub リポ変数 `JARVIS_VENDOR_LEDGER_BACKEND` を消す（または空にする）。
3. GHA 見守りは B64 Secret を読むので、YAML から Secret を作り直す（re は 64KB を超えて入らないため、Supabase からの上書き読みで補われる）。
4. `--export-yaml` の往復（表→YAML→照合）は 2026-12-03 に作業ツリーで一致を確認済み（本番の YAML には触れていない）。

## YAML と B64 Secret をやめる手順（消すのは大佐が了承を取ってから）

切替後 **1 週間**、#ops に台帳起因の失敗が無く、`jarvis_vendor_ledger_store.py` の件数が増え続けていること（＝表に書けている）を見てから。

1. 最後の控え: `config/kurashift_{re,mgmt}_vendor_list.yaml` は非公開リポ（`private_data_sync.py`）に写っている。
   加えて表は毎晩の予備（非公開リポの `supabase-nightly-backup.yml`・DB まるごと）に入る。
2. Mac のファイルを退避名へ（削除ではない）: `config/kurashift_{re,mgmt}_vendor_list.yaml` → `*.retired-YYYYMMDD`。
   `config/private_sync_paths.txt` から 2 行を外すかどうかは大佐判断（外しても非公開リポ側の履歴は残る）。
3. GitHub Secret `KURASHIFT_RE_VENDOR_LIST_B64` / `KURASHIFT_MGMT_VENDOR_LIST_B64` を削除し、
   `kurashift-vendor-outreach-stall.yml` の env から 2 行を外す（修繕の `KURASHIFT_REPAIR_VENDOR_LIST_B64` は残す）。
4. コードの後片付け PR（任意）: `jarvis_kurashift_vendor_sync.py` / `jarvis_kurashift_mgmt_vendor_sync.py` の YAML 投影、
   `jarvis_vendor_list_secret_sync.py` の re/mgmt、`jarvis_gha_vendor_outreach_stall.py` の re/mgmt 復元、
   example YAML の案内を削る。env が無い時に YAML へ戻る分岐は、その PR で「env 無しは止める」に変える。
5. 516 `CLAUDE.md` の「YAML 正本」表記を表へ書き換える。
