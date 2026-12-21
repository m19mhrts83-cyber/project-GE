# TASK — 613 Zaim鮮度・二重取込係

規格: [`30_共通Agentフォルダ規格_BCP`](../../30_共通Agentフォルダ規格_BCP_20261017.md)

| 項目 | 値 |
|---|---|
| task_id | アイテム520（余り枠シリーズ③・試運転 → 運用） |
| agent_id | 613 |
| executor | Orca 定時（事前チェック `scripts/precheck_zaim_613.py`）＋ claude_code |
| status | 運用（2026-12-21〜・読むだけの見張りを定時に） |
| started_at | 2026-12-21 |
| finished_at | |

## 定時（運用・2026-12-21〜）

- **定時: 毎日 13:00 JST**（12:00 の CSV 取込 `launchd/zaim_csv_weekly_runner.sh` の後）。Orca の定時に**事前チェック**をつける（登録は大佐）
- 事前チェック: `cd ~/git-repos && python3 scripts/precheck_zaim_613.py`（試運転を1回流し、`~/.jarvis_state/613/latest.json` の前回と比べる）
  - 終了コード **0＝AI を起こす／1＝見送り**。最後の行は `seen=<CSV の行数> new=<起こす理由の数> ...`
  - 起こすのは**変化があった時だけ**: failures が1件以上／取込の失敗／鮮度の問題が新しく出た・件数が増えた・遅れの口座が入れ替わった／型B（未判断）の候補が増えた／CSV 検証 ng／読めない・形が変わった
  - 前回と同じ問題だけ（例: 再認証待ちの連携切れ・遅れが続いている）なら見送り
- 起きた時: `python3 scripts/jarvis_zaim_freshness_613.py status` と `latest.json` を読み、**#ops** に短く1通（1行目 `【613 Zaim鮮度・二重取込係：見張り】…`、5行まで。件数・状態名だけ。口座名・店名・金額は書かない）
- 読むだけ: Zaim・Supabase・本番の表に書かない・消さない・まとめない。launchd は変えない

## 依頼（試運転のとき）

試運転を回す: `python3 scripts/jarvis_zaim_freshness_613.py trial`（読むだけ・dry-run）。手順・範囲は [CLAUDE.md](./CLAUDE.md) §6b。入力は ~/git-repos/.jarvis_state の既存の書き出し（なければ `--sample`）。

## 完了条件

- [ ] 期待する成果物が `output/`（または記した外部パス）にある
- [ ] `python3 -m unittest scripts/tests/test_zaim_freshness_613.py` が通る
- [ ] `~/.jarvis_state/613/` に run の記録がある（口座名・店名・金額なし）
- [ ] 必要なとき Slack `#report`／`#consult`／`#ops` に報告
- [x] 事前チェック `scripts/precheck_zaim_613.py`・テスト `scripts/tests/test_precheck_zaim_613.py`（見送り・起こす・読めない）
- [ ] Orca 定時（毎日13:00・事前チェックつき）の登録（大佐）

## 成果物

- `scripts/jarvis_zaim_freshness_613.py`・`scripts/tests/test_zaim_freshness_613.py`
- `~/.jarvis_state/613/`（ログ・リポの外）

## メモ・障害

- 2026-12-21 松野さんの選択「上げる（読むだけの見張りを定時に）」で運用へ。上げたのは**読むだけの見張り**だけ。二重取込の判断・反映（n05・n08〜n23）は未実装のまま
- 12/21 の試運転3回は失敗0。連携切れ3・遅れ1 は再認証待ちの本当の状態で毎日出るため、事前チェックで「前回と同じ」は見送りにした
