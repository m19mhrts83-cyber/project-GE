# TASK — 317 コメント起動係

- status: running
- executor: jarvis
- updated: 2026-12-06

## 依頼

プラン「コメント常駐起動」初回実装: 見える化（Builder／FlowForge／ダッシュ）＋ Phase A dispatch／launchd／GHA L1 冗長＋ Phase B フック。

## 完了条件

- [x] 社員フォルダ・registry・設計 MD
- [ ] Builder 組織図に 317
- [ ] FlowForge フロー URL
- [ ] `/agent-team` Production に 317
- [ ] `jarvis_comment_dispatch.py` Phase A
- [ ] launchd インストール手順
- [ ] GHA failover
- [ ] Phase B 許可リストフック

## 毎回のFB対応PR

317は作成段階で公開用に伏せ、コミット前に検査し、本文先頭にマージ区分を付けてPRを開く。300ラス隊長が毎晩21:10の既存のまとめで確認し、条件を満たせばマージ、その他は松野さんへ上げる。[区分・検査コマンド・判断条件](./CLAUDE.md#fb対応pr)
