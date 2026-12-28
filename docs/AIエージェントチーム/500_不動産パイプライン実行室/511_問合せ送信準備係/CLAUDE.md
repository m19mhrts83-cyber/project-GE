# 問合せ送信準備係

ID: **511**。Slack **Yes**（または Aレーン）のあと、既存 KURASHIFT 問合せ送信を実行する。  
Grok 調査の再発明はしない。

## AIオートメーション（作業フロー）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/511](https://jarvis-dashboard-amber.vercel.app/agent-team/511)と、このフォルダの [`flow.json`](./flow.json)（図は [`flow.md`](./flow.md)）
- FlowForge は移行期間の参考・読むだけ: [flow_Gr7OKXW7L1ElR7yW_XbBCbNH](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_Gr7OKXW7L1ElR7yW_XbBCbNH)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

- **FlowForge（移行期間の参考・読むだけ）**: [flow_Gr7OKXW7L1ElR7yW_XbBCbNH](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_Gr7OKXW7L1ElR7yW_XbBCbNH)
- **実行本線**: Mac CLI ＋ `kurashift_jobs`（Cursor 不要）— [`flow.md`](./flow.md)
- 正本: [`23_物件進行ゲート_Grok調査_20261012.md`](../../23_物件進行ゲート_Grok調査_20261012.md)
- 上限時: [`24_Jarvis上限時_物件進行ゲート_次善策_20261012.md`](../../24_Jarvis上限時_物件進行ゲート_次善策_20261012.md)
- CLI: `scripts/jarvis_property_gate_511.py`
- 受信: `/api/slack/consult-action`（jarvis-dashboard）

## 1. 役割

- やること:
  - Yes／A → `re_deal_inquiry_send`（B の Yes＝対外了承。追加チャット確認なし）
  - No → inquiry クローズ（見送り）
  - 失敗（To 未解決等）を `#consult` に短く返す
  - 二重送信防止
- やらないこと: 調査やり直し・Yes なしの送信（A／Tier3 除く）

## 2. 動き出す合図

- [x] 何かが届いたら（Slack Yes／consult-action）
- [x] 人が頼む（`--deal-id --yes` / `--no`）
- [ ] 時間（送信自体はイベント駆動）

## 3. 実行権限

| 方法 | 使う？ | 内容 |
|---|---|---|
| CLI | ○ | gate_511 |
| Gmail API | ○ | 問合せ送信（job worker） |
| Slack | ○ | 結果1行 |
| Vercel API | ○ | consult-action |
| Cursor 会話 | △ | 必須ではない |

## 4. 報告先

| 種別 | 行き先 |
|---|---|
| 送信結果 | `#consult`（主）／`#report` |
| 要判断（To 欠落） | `#consult` |

### Slack 書き出し（FRIDAY／Jarvis 共通）

| ch | いつ |
|---|---|
| `#report` | 完了・定型・生存確認 |
| `#consult` | 要判断。末尾「次の担当」3行必須 |
| `#ops` | 障害・失敗・枠切れ |

`#consult` 末尾: `次: Grokで続行 | Jarvisに依頼 | 人判断のみ` ＋ `担当メモ` ＋ `橋渡し`  
正本: [`38_Slack書き出し_FRIDAY_Jarvis_20261018.md`](../../38_Slack書き出し_FRIDAY_Jarvis_20261018.md) · [`36_`](../../36_Slack_consult手渡し_次の担当_20261018.md)

## 5–6. 手順

```bash
cd ~/git-repos && set -a && source .env.jarvis_private && set +a
~/selenium_env/venv/bin/python scripts/jarvis_property_gate_511.py --deal-id UUID --yes
~/selenium_env/venv/bin/python scripts/jarvis_property_gate_511.py --deal-id UUID --no
~/selenium_env/venv/bin/python scripts/jarvis_property_gate_511.py --deal-id UUID --yes --dry-run
```

## 7. 改善ログ

| 日付 | 変更 |
|---|---|
| 2026-10-09 | Phase C スタブ |
| 2026-10-12 | Yes/No → 既存 re_inquiry 接続。状態＝運用確認中 |
| 2026-10-12 | **作業フロー更新**: consult-action／ジョブ／冪等を `flow.md` に反映 |
| 2026-12-28 | **同じ物件の別案件を送信前に見る**: 業者の返信から別の案件が出来て、見送り済みの物件へ第一問合せをもう一度送った件の再発防止。`jarvis_kurashift_re_inquiry.py` の送信は、同じ物件の別案件（指紋が同じ、または同じ値段・地名で送る宛先と同じ業者のドメイン）が見送り（passed）なら `sibling_passed`、同じ業者へ送信済みなら `sibling_sent` で止める。自分たちの問合せ依頼の控えの行は数えない。読めない時も止める（`sibling_check_failed`）。通すのは `--force` だけ。判定は `scripts/jarvis_kurashift_re_sibling_deals.py`。取込側は 117 の CLAUDE.md の同日の行 |
| 2026-12-28 | **Slack ゲートの Yes でも先に止める**: `apps/jarvis-dashboard/lib/propertyGateAction.ts` の `applyGate` は、送信ジョブを積む前に同じ判定（`lib/siblingDeals.ts`。送る先は送信側と同じ contact_email → reply_to → from の最初に使えるドメイン）をする。あわせて「同じ業者」の見方を送信側も含めて直した: 別案件で実際に送った宛先と、返信の形の別案件の差出だけで見る（ポータルの新着メールの差出は、同じサイトから別の物件が何通も来るので業者とみなさない。#1523 の判定では同じ値段・地名のポータル物件を誤って止め得た）。止めた時は「送信中」にせず、ジョブも積まず、`summary_json.property_gate.send_blocked`（理由・別案件 id・時刻・経路）と出来事 `note`（`action=gate_send_blocked`）を残す。保留リマインド（114 `jarvis_property_gate_lib.py`）と判断ページに「⚠️ 送れませんでした（理由）」を出す。後で Yes が通れば印は消える。最後の関門は今まで通り送信側 |

### 問合せ催促の下書き（2026-12-19・毎朝 08:10 定時）

※ 催促の確認カードは、`SLACK_CHANNEL_PURCHASE` がある時だけ #物件購入 のその物件のスレッドに出る（アイテム740。決まりは 516 の CLAUDE.md の 4b）。空なら今までどおり #consult。#report の報告は変えない。

7日返事待ちを1物件1回だけ催促下書きにし、既存メール窓口の個別了承で送る。
催促後7日も返事なしなら見送り候補を報告するだけ。113の内見催促は別対象。
下書きは1日5件まで（設定 `dailyDraftLimit`）。返事待ちになった日が新しい順、残りは翌日以降。
設定・実行・結果不明時の照合は [inquiry_reminder.md](./inquiry_reminder.md)。定時は GHA `inquiry-reminder-daily.yml` 毎朝 08:10 JST（`--apply`・送信しない）。

## 人に渡す時に変える所

値はここに書かない（本物は `.env.jarvis_private` か GHA Secret。変数の名前の見本は `config/personal.example.env`、書き方の手本は `docs/人に渡せる作り_書き方の手本_20261212.md`）。

- 問合せの送信元の Gmail と署名 … 相手の物にする（送信は KURASHIFT の仕事 `re_deal_inquiry_send` が行う）
- 仲介の宛先 … 相手の案件のデータ（リポには置かない）
- ボタンの署名鍵 `PROPERTY_GATE_ACTION_TOKEN`・`MAIL_ACTION_TOKEN` … 送る側と画面側で同じ値にする
- 催促の日数・1日の件数 … [`inquiry_reminder.md`](./inquiry_reminder.md) の設定（既定は7日・1日5件）
- 停止 … 変数 `JARVIS_PROPERTY_GATE_DISABLE`
- 送ってよいかを決める人 … Yes のボタンが対外送信の了承になる。相手の決まりを先に決める

## 入れる物の一覧

- Mac の Python 環境（runner の既定は `~/selenium_env/venv/bin/python`）。足す物: `google-api-python-client`・`google-auth-httplib2`・`google-auth-oauthlib`・`supabase`・`pyyaml`・`requests`
- Gmail の認可（GHA は Secret `GMAIL_CREDENTIALS_B64`・`GMAIL_ESTATE_TOKEN_B64`・`GMAIL_ADMIN_TOKEN_B64`。中身の型は書かない）
- Supabase（`JARVIS_SUPABASE_URL`・`JARVIS_SUPABASE_SERVICE_ROLE_KEY`）と KURASHIFT の表・Mac の job worker（`scripts/jarvis_kurashift_job_worker.py`）
- Slack アプリ（Bot とボタンの受け口）と `apps/jarvis-dashboard`
- GHA の定時: `.github/workflows/inquiry-reminder-daily.yml`（毎朝 08:10・下書きまで）

- 催促ready下書きの控え修復（同じtriage ID・再確認・DB記録失敗時の再実行）は[メール控え経路](../../../メール送信_控えの経路_20261228.md)を参照。修復CLIは送信しない。
