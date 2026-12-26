# TASK — 615 円動向報告係

規格: [`30_共通Agentフォルダ規格_BCP`](../../30_共通Agentフォルダ規格_BCP_20261017.md)

| 項目 | 値 |
|---|---|
| task_id | アイテム520（余り枠シリーズ③・試運転） |
| agent_id | 615 |
| executor | claude_code（試運転）／gha（本線 yen-rate-watch.yml・月木 08:00） |
| status | 運用確認（2026-12-22。決定を本線へ反映し、反映後の GHA 手動実行が通った） |
| started_at | 2026-12-21 |
| finished_at | |

## 依頼

試運転を回す: `python3 scripts/jarvis_yen_trial_615.py trial`（読むだけ・dry-run）。手順・範囲は [CLAUDE.md](./CLAUDE.md) §6b。入力は公開の相場（Yahoo→Frankfurter・無料・キー不要）。`--sample` で架空の値でも動く。本線は GHA（月・木）で稼働中で、この TASK では触らない。

## 完了条件

- [ ] 期待する成果物が `output/`（または記した外部パス）にある
- [ ] `python3 -m unittest scripts/tests/test_yen_trial_615.py` が通る
- [ ] `~/.jarvis_state/615/` に run の記録がある
- [x] 未決の問い（`flow.json` の `decisions` Q1〜Q8）を松野さんが決める（2026-12-22 回答・#ai-hub スレッド）
- [x] 決定を本線へ反映（検証・#ops・急変 ±3%・一部成功）。テスト `scripts/tests/test_yen_validate_615.py`
- [x] 判断ログ（owner_decisions）に8件
- [x] 反映後の GHA 手動実行で検証の段が通った（n=517・正常で投稿なし）→ registry を運用確認へ（Q8・2026-12-22）
- [ ] 必要なとき Slack `#report`／`#consult`／`#ops` に報告

## 成果物

- `scripts/jarvis_yen_trial_615.py`・`scripts/tests/test_yen_trial_615.py`
- `scripts/jarvis_yen_validate_615.py`（本線と試運転の共通の検証）・`scripts/tests/test_yen_validate_615.py`
- `flow.json`（n01〜n13・未決は `mark`）
- `~/.jarvis_state/615/`（ログ・リポの外）

## メモ・障害

- 2026-12-21 試運転は読むだけ。送信0・削除0・本番の表への書き込み0。定時は登録していない。registry の状態（設計中）は変えていない（Q8）
- 
- 2026-12-22 Q1〜Q8 の決定を反映。本線の取得直後に検証を足し、検証失敗と急変 ±3% を `#ops`（GHA は actions/cache で state を持ち越す）。dry-run 1回: ok・失敗0・送信0。registry は試運転のまま（Q8）
- 2026-12-22 反映後の GHA 手動実行（https://github.com/m19mhrts83-cyber/project-GE/actions/runs/50969405645）で検証の段が通った。状態を運用確認へ（Q8）
