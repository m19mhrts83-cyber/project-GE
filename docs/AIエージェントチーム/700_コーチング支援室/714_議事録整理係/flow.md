# フロー — 議事録整理係（714）素案

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/714](https://jarvis-dashboard-amber.vercel.app/agent-team/714)と、このフォルダの [`flow.json`](./flow.json)
- FlowForge は移行期間の参考・読むだけ: [flow_q41qaFFwQ_pX4m6qg04oLb3H](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_q41qaFFwQ_pX4m6qg04oLb3H)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

第2段階（動きの作り込み）のたたき。編成は第1段階（ビルダー）で追加済。  
作り方: [`06_社員の作り方_二段階_20261009.md`](../../06_社員の作り方_二段階_20261009.md)

- FlowForge（閲覧／編集）: [共有](https://flowforge-259747770348.asia-northeast1.run.app/share/HI4KOYwORPb7ZG1d)（flow_q41qaFFwQ_pX4m6qg04oLb3H。現在の定義は共有側。以下は旧素案）
- Flowforge 入口: https://flowforge-259747770348.asia-northeast1.run.app/
- 動きの例（型参考）: https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_uGZ3apXgbHVdZJfnuqYA8_QZ
- ビルダー共有: https://agent-team-builder-teal.vercel.app/s/uksxiDIzE1AEckKH （コーチ・俯瞰室）
- 更新: 2026-10-17（素案。scan／朝オープン／パートナー確認ついで配線済）

## いまの結論（文字1行）

スキャン → **候補提案のみ**（無言 Notion 作成なし）→ 了承後に Notion 電話面談 `_Inbox` ＋ Obsidian 索引1行。家族会議は除外（週次パスのまま）。

## 合流の考え方

入口は Genspark／JPR／明示依頼で違うが、**「残す価値ありを提案→了承後だけ正本化」一本**。  
家族会議は線を引かない（別係・週次）。

```mermaid
flowchart TD
  T1[パートナー確認ついで] --> Scan[jarvis_meeting_minutes_curate scan]
  T2[朝オープン soft-fail] --> Scan
  T3[人依頼「議事録整理」] --> Scan
  GS[Genspark list] --> Scan
  JPR[JPR m4a] --> Scan
  Scan -->|候補あり| Chat[チャット提案]
  Scan -->|候補なし| Skip[無出力で終了]
  Chat -->|了承| Apply[apply --run ID --select N]
  Apply --> Notion[Notion 電話面談 Inbox]
  Apply --> Obs[Obsidian 索引1行]
  Chat -->|Action候補| SB[sb_propose 任意]
  Fam[家族会議週次] -.->|除外| Scan
```

## ステップ一覧

| # | 内容 | 方法 | 人/AI | ツール例 |
|---|---|---|---|---|
| 1a | パートナー確認前半のついで | イベント | AI | `partner-email-check` → `scan --mark-prompted` |
| 1b | 朝オープン soft-fail | 起動 | AI | `jarvis_morning_mac_refresh` |
| 1c | （副）「議事録整理して」 | 人 | AI | Cursor / Jarvis |
| 2 | Genspark／JPR 候補スキャン | CLI | AI | `jarvis_meeting_minutes_curate.py scan` |
| 3 | 家族会議・既処理を除外 | CLI | AI | state／YAML |
| 4 | チャットに提案ブロック | チャット | AI | `📎 議事録整理（714）` |
| 5 | **了承待ち**（無言作成禁止） | 人 | **人が確かめる** | 番号 or 「起票して」系 |
| 6 | 了承後 Notion の置き場へ作成（承認した回の案。消えた・読めない時は書かずに止める） | API | AI | `apply --run <run_id> --select N`／`notion_phone_meeting.yaml` |
| 7 | Obsidian 索引1行（任意） | ファイル | AI | Literature／索引パス |
| 8 | state／`reports/` 更新 | ファイル | AI | `.jarvis_state/meeting_minutes_curate.json` |

**人が確かめる印**: 5＝残す／捨てる。Notion 作成は了承後のみ。  
**やらない**: 無言 Notion 作成、家族会議の二重正本化、秘密のチャット再掲、対外送信。

## FlowForge 作り込みメモ（別チャットへ渡す用）

- [ ] トリガー3本（パートナー確認／朝／人）→ scan → **人ゲート** → apply
- [ ] 「人了承ノード」を必須（自動 apply 禁止を色分け）
- [ ] 家族会議除外を注釈
- [ ] 停止条件（`JARVIS_MEETING_MINUTES_CURATE_DISABLE`／state `disabled`）をガードノードに
- [ ] 作成後: registry の `flowforge_url` と本ファイル先頭リンクを更新 → `jarvis_agent_team_status_sync.py`
- [ ] 共有URLを `config/flowforge_share_urls.json` に追記

## 手順メモ（実装本線・いま動くもの）

```bash
cd ~/git-repos && set -a && source .env.jarvis_private && set +a
export PATH="$HOME/.local/bin:$HOME/.genspark-tool-cli/bin:$PATH"
~/selenium_env/venv/bin/python scripts/jarvis_meeting_minutes_curate.py scan --mark-prompted
# 了承後のみ
~/selenium_env/venv/bin/python scripts/jarvis_meeting_minutes_curate.py apply --run <run_id> --select 1  # 番号は試運転の番号
```

（FlowForge 各ノードの磨きはここに追記）

## 試運転（2026-12-30）

`python3 scripts/jarvis_minutes_714_trial.py trial`（`--sample` で架空の見本）。控えを読み、Notion と 312 へ渡す予定を `~/.jarvis_state/714/` に出すだけ。工程ごとの定義と未決は `flow.json`。

2027-01-01 に Q1〜Q5 が決まった（松野さん・アイテム520）。段階は製作中だった。2027-01-02 に運用へ（本番1件を確認）。

| 問い | 決まったこと | 試運転での形 |
|---|---|---|
| Q1 | 本人の呼び名は非公開の `config/meeting_owner.private.json`（作成済み・git 管理外） | 本人の候補だけ 312 の予定へ |
| Q2 | 整理（下ごしらえ）は頼まれた時だけ。定時は作らない | 定時なし |
| Q3 | 了承の時に内容別の置き場の案を出す（_Inbox 固定をやめる） | 承認用 md と Notion の予定 JSON に案と選べる置き場を書くだけ。一覧は `config/meeting_places.private.json`（見本 `config/meeting_places.example.json`）。無い・当たらない・同点は _Inbox が案 |
| Q4 | 直近14日・5件。見送った会議は二度と出さない | `skip 番号`／`skip --id`・取消 `unskip --id`・一覧 `skipped`。記録は `~/.jarvis_state/714/skipped.json`（0600） |
| Q5 | 朝の候補は知らせない | Slack へ送らない |

## 話者の名前付け（Speakly 録音・アイテム364・2026-12-08〜 手動で1回通した段階）

道具: `scripts/jarvis_speakly_label.py`（venv `~/.venvs/speaker_id`。今の python に依存が無ければ自動でその venv で起動し直す・手元 CPU・外部 AI/API へ音声も文字も送らない）。
置き場はすべて `~/.jarvis_state/speaker_id/`（0700。公開リポには置かない）。定時実行はまだ無い（置くのは 001 シャア大佐）。定時の前さばきは `~/.local/bin/speakly-label-precheck`（下の S0）。

| # | 内容 | 実行者 | 種類 | 入力 → 保存先 | 成功／部分成功／失敗 |
|---|---|---|---|---|---|
| S0 | 定時の前さばき：未処理の録音があれば S1〜S6 を回し、未回答の聞く事項が新しく増えた時だけ終了コード 0（増えない 1・失敗 2）。出力は件数だけ。AI は呼ばない | `speakly-label-precheck` → `precheck` | プログラム | 詳細は `logs/precheck.log` | 0 の時だけ S7（聞く）へ進む |
| S1 | 未処理の録音を拾う（書き込み中＝更新5分以内は飛ばす） | `run` | プログラム | Speakly `meeting-recordings/` の直下と1本ずつのフォルダの中の `*.opus`＋`*.transcript.jsonl`（読むだけ）→ `state.json`（録音ID・大きさ・更新時刻） | 処理済みで変化なしは飛ばす |
| S2 | 時刻を合わせる（書き起こしが音声より長い録音だけ） | `run` → 手元 mlx-whisper | プログラム（手元 ASR） | → `work/<録音ID>.asr.json` | 合わせられない時は `needs_align`（md を出さない・次回やり直し） |
| S3 | 区間ごとに声紋 → 群に分ける（2〜4群） | `run`（SpeechBrain ECAPA） | プログラム | → `cache/<録音ID>.npz` | 1本の失敗は `failed` で記録し、ほかは続ける |
| S4 | 名簿と照合（群：0.6以上＝名前／0.5〜0.6＝聞く／未満＝知らない声。区間：群の差0.1未満などは「迷い」。名前の付いた群の中でも、区間が別の登録者に0.1以上近ければその人、差0.1未満なら迷い＝1つの群に2人が混ざる講座の録音への対処） | `run` | プログラム | `voiceprints/roster.json`＋1人1ファイル | 名簿が壊れていたら止める（空として扱わない） |
| S5 | 名前入り書き起こし md を出す | `run` | プログラム | → 出力先（既定 `~/.jarvis_state/speaker_id/out/`。`--out-dir`／`SPEAKER_ID_OUT_DIR`／`config.json` の `out_dir` で差し替え。最終の置き場は4者協議中） | 保存の成功と、使う側の画面への反映確認は別 |
| S6 | 知らない声の聞く事項をまとめる（録音の前後15分の予定名から名前の候補） | `run` → `orca calendar list`（既定＋`config.json` の追加アカウント） | プログラム＋外部サービス（読むだけ） | → `pending_questions.json` | カレンダーが読めない時は `calendar.status=error` を残す（予定なし扱いにしない） |
| S7 | 松野さんが答える | 人（聞き方のボタン化は 001 大佐が受け持つ） | 人 | `pending_questions.json` の `options` | 「わからない」は `--skip`（今回だけ・声紋は足さない） |
| S8 | 答えを名簿へ足し、その録音と未回答の録音を付け直す | `answer <qid> --name <名前>` | プログラム | → `voiceprints/`・出力先の md・`pending_questions.json`（answered と日時） | 付け直しは S4→S5→S6 へ戻る（声紋の計算はしない） |
| S9 | 人ごとに声紋を消す | `forget <名前>` | 人の指示 → プログラム | `voiceprints/` から削除 | 出力済みの md は残る（`run --force` で付け直す） |

戻り: S8 → S4（その録音と、聞く事項が残る録音だけ）。無条件の繰り返し・自動の名前付けの追加はしない。

```bash
P=~/.venvs/speaker_id/bin/python
speakly-label-precheck; echo $?                       # 定時用（件数だけ）
$P scripts/jarvis_speakly_label.py run                 # 未処理だけ
$P scripts/jarvis_speakly_label.py pending             # 聞く事項
$P scripts/jarvis_speakly_label.py answer <qid> --name <名前>   # または --skip
$P scripts/jarvis_speakly_label.py roster | forget <名前>
```
