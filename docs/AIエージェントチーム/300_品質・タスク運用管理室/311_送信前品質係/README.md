# 【運用確認】送信前品質係 — 一目でわかる1枚

## 作業フロー（FlowForge）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/311](https://jarvis-dashboard-amber.vercel.app/agent-team/311)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- FlowForge は移行期間の参考・読むだけ: [flow_jTD-Wasy2tAaUlkDk_1EFdTk](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_jTD-Wasy2tAaUlkDk_1EFdTk)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

DX向けデモのため、**変更前フローは上書きせず残す**。本線の磨きは改訂版。

**書き込み（編集）は `/flows/…` のみ。** `/share/…` は閲覧専用（読み取り専用と出る）。  
編集は **Chrome の既定プロフィール**で開く（FlowForge は最初に保存したブラウザを持ち主として扱う。2026-11-21）。  
他のブラウザで `/flows/…` を開くと、同じ ID の空のフローができて同期失敗になる。詳細: [`54b_`](../../54b_FlowForge読取プロキシ_OpenAPI_20261106.md)

| 版 | 用途 | 編集（書き込み可） | 閲覧専用 |
|---|---|---|---|
| **改訂版（本線）** | きっかけ起動・3点ゲート | [編集で開く](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_jTD-Wasy2tAaUlkDk_1EFdTk) | [閲覧](https://flowforge-259747770348.asia-northeast1.run.app/share/tzFi37vNihjDMlGW) |
| **変更前（デモ用）** | 紹介・比較用。触らない | [編集で開く](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_AKQv6lgUEtudWlE5fQUhQnh2) | [閲覧](https://flowforge-259747770348.asia-northeast1.run.app/share/LAPAAYJTXS-4Opu8) |

| 項目 | 内容 |
|---|---|
| 役割 | 対外文面の送信前ゲート（宛先等のOK／NGのみ。送信しない） |
| 文面の誤字・トーン | **やらない**（Jarvis送信プレビュー＝`jarvis-outbound-confirm`） |
| 合図 | **都度起動** — 入口 A（inbox MD・15分 poll）／B（CLI）→ 合流後は **AI**（人待ちなし）。送信だけ人 |
| 実装 | Phase1〜3 済（CLI／poll／上流キック）。`PROGRESS.md` |
| 点検 | 宛先一致・本人名義・運営宛禁止（3点のみ） |
| 権限の境界 | 読む・点検＝可／送信＝人（送信直前のみ人が見る） |
| 報告 | NG・要確認は Slack `#consult`（OK は投稿しない） |
| 相談 | Slack `#consult`（NG＋理由1行） |
| 指示書 | [CLAUDE.md](./CLAUDE.md) |
| フローメモ | [flow.md](./flow.md) |
