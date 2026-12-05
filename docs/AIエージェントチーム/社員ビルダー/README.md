# 社員ビルダー（工程を見る・社員を作る）— 第1弾 2026-12-06

ダッシュボードの `/agent-team/[id]` で、社員フォルダの `flow.json` から **工程表・フロー図・▶工程の再生・「社員を作る」プロンプト** を出す仕組み。
プロンプトは AI を呼ばずにテンプレート差し込みで作る（同じ `flow.json` から、画面と CLI で同じ文）。

- 決定（2026-12-06 松野さん）: 工程は会話で `flow.json` を直す（画面は見るだけ）／第1弾は 613（見る→プロンプト）と 311（FlowForge から移す試し）／FlowForge は読むだけの保管、磨き上げはチャッピーで `flow.json` を点検／配布は別リポ（今回は作らない）、profile の土台だけ。
- 設計書（Mac のみ）: `~/.jarvis_reports/agent_builder_design_20261206.md`（本体）・`agent_builder_flow_20261206.md`・`agent_builder_prompts_20261206.md`
- 出どころ: プロンプトの構成（並びと進め方）は池田朋弘さん（Workstyle Evolution）のハンズオン「自分専用AIエージェントチーム構築術」の配布プロンプトの型を参考。本文は自作で、原文は写していない。

## 置き場

| 物 | 場所 | 作り手 |
|---|---|---|
| 工程の正本 | 社員フォルダの `flow.json` | 会話（Claude Code）→ PR |
| 形（契約） | `config/agent_flow.schema.json` | 壊れた flow.json はテスト・sync で止まる |
| 生成器 | `scripts/agent_builder_prompt.py` | プログラム（AI 不使用） |
| FlowForge から移す | `scripts/agent_flow_from_flowforge.py`（読むのは `jarvis_flowforge_share_fetch.py`） | プログラム。主体は全部「未確認」、空欄は「未記入」 |
| 画面用の写し | `apps/jarvis-dashboard/data/agentFlows/<id>.json`・`index.ts`・`builder.json` | 生成器（手で直さない） |
| 変数の見本 | `config/profile.example.yaml`（自分用は `config/profile.yaml`、Git に入れない） | 人 |
| 導入の聞き取り | [`導入の聞き取りプロンプト.md`](./導入の聞き取りプロンプト.md)（画面は `/agent-team/setup`） | 自作（型は参考） |
| テスト | `scripts/tests/test_agent_builder.py` | — |

## 使い方

```bash
python3 scripts/agent_builder_prompt.py --agent 613              # 自分用プロンプト（見本の profile で差し込み）
python3 scripts/agent_builder_prompt.py --agent 613 --mode share # 配布用（変数のまま）
python3 scripts/agent_builder_prompt.py --agent 613 --profile config/profile.yaml  # 自分の値で（画面には出さない）
python3 scripts/agent_builder_prompt.py --agent 613 --mermaid    # 図の元の文字
python3 scripts/agent_builder_prompt.py --export                 # 画面用の写しを作る（status sync でも作る）
python3 scripts/agent_flow_from_flowforge.py --agent 311         # FlowForge の閲覧リンクから下書きへ（既にあれば止まる）
```

## 直す流れ（画面に何もしなくても反映）

1. 社員詳細の工程の「この工程を直す（依頼文をコピー）」→ Claude Code に貼って会話で直す
2. `flow.json` の差分を PR（`review_log` に日付・中身・元のスレッドのリンクを1行足す）
3. main にマージ → GitHub Actions `agent-team-sync` の `flows` が写しを作り直して commit → Vercel が再ビルド
   - PR のチェックは、flow.json が契約に合わない時だけ赤。写しの作り直し忘れは警告だけ（マージ後に自動で直る）

磨き上げ（別の目）は社員詳細の「チャッピーに点検を頼む文をコピー」を ChatGPT／Codex に貼る。指摘は最大7件・工程番号つき・1往復で返る形。返ってきた指摘を Claude Code に貼って `flow.json` の差分にする。

## 既存社員を作り直さないガード

- 画面: registry に id がある・フォルダがある社員は「社員を作る（既存のため差分だけ）」。停止の社員はボタンを出さない
- プロンプト: 差分モードを明記（フォルダを作り直さない・既存ファイルを上書きしない・番号を振り直さない）
- スクリプト: `agent_flow_from_flowforge.py` は行き先に flow.json があれば何も書かずに止める（上書きの選択肢なし）
- 第2弾の `agent_scaffold.py`（フォルダのひな形）は未実装

## 他の人に渡す時に変える所（直書きの残り・2026-12-06）

画面の新しい部分（工程表・プロンプト・導入ページ）は、リポの場所・報告先・フォルダを `config/profile.example.yaml` から出す。次は **残っている直書き**（今回は直していない）:

| 場所 | 中身 | 理由・次の一手 |
|---|---|---|
| `scripts/jarvis_agent_team_status_sync.py` | FlowForge のログイン用メール・ログイン名の断片・Drive の置き場（業務アカウントのドメイン入り）・GitHub の URL・FlowForge の URL | `agentTeam.json` に入り CI でも同じ値が要る。profile は CI に無いので、見本へ寄せるか env へ移すかを決めてから |
| `apps/jarvis-dashboard/data/agentTeam.json` | 上の値の写し（FlowForge の編集 URL にログイン用メールが入る行が多数） | sync を直せば消える |
| `components/agent-team/AgentTeamClient.tsx` 運用タブ | 報告先の絞り込み `#report`・`#consult`・`#ops` | profile の見本と同じ一般名。値を変える人は `chat.channels` と合わせて直す |
| `apps/jarvis-dashboard/app/agent-team/[id]/page.tsx`（flow.json の無い社員の旧カード） | FlowForge の案内文（ログイン名は agentTeam.json から読むように直した） | FlowForge を読むだけにしたので、移し終えたらカードごと消せる |
| 社員フォルダの CLAUDE.md・scripts（多数） | 個人のパス・チャンネル ID など | 設計書 §7 の洗い出し（`personal_value_scan.py`・第2弾） |

## 第1弾でやっていない事（残り）

- 判断ログ（採用済みの基準）の読込: プロンプトには「未取得（基準なしと扱わない）」と出す
- 311 の空欄（入力・出力・成功／失敗・主体）の埋め込み: 実物を見て工兵が埋める（300 ラス隊長の持ち場、点検は大佐）
- レーン単位のプロンプト分割、`agent_scaffold.py`、直書きの洗い出しスクリプト、配布用の別リポ
- ダッシュボード全体にダークテーマが無い（OS がダークでも明るい表示のまま読める）
