# Jarvis Dashboard — 地場業者返信下書き（Bot2 連携）

> 2026-12-09: 本文の `kurashift_{re,mgmt}_vendor_list.yaml` は廃止。台帳と設定の正本は Supabase の業者表・`kurashift_vendor_list_settings`。

更新: 2026-08-22

## 位置づけ

| 経路 | アプリ | 下書き・送信 |
|---|---|---|
| パートナー（LEAF 等） | **jarvis-dashboard** `/partner` | DraftWorkbench → estate 送信 |
| 一般メール（admin） | **jarvis-dashboard** `/general` | 同上 |
| 地場業者返信（Bot2 問合せ後） | **jarvis-dashboard** `/general` | **同じ DraftWorkbench**（milestone・ブロックしない） |
| 具体物件の第一問合せ | **trade-desk** KURASHIFT deals | 2段確認 UI |
| Bot2 初回 Web 問合せ | Grok Bot2 | 都度承認不要（委任済み） |

業者返信は **KURASHIFT 専用 UI ではなく**、既存の Dashboard メール下書きフローに載せる。

## 流れ

```mermaid
flowchart LR
  bot2[Bot2 初回問合せ] --> vendor[地場業者]
  vendor --> estate[estate 受信]
  estate --> triage[vendor_reply_triage]
  triage --> dash[Dashboard general]
  dash --> send[確認後 estate 送信]
  send --> yaml[vendor_catchup → YAML]
  estate --> match[property_mail_match]
  match --> deals[deals / Grok]
```

## Mac コマンド

```bash
cd ~/git-repos && set -a && source .env.jarvis_private && set +a

# estate 返信 → Dashboard general（下書き付き）＋ Slack #consult 操作カード
~/selenium_env/venv/bin/python scripts/jarvis_kurashift_vendor_reply_triage.py \
  --push --mark-inbound-replied --slack

# Slack だけ再投稿（pending・未投稿分）
~/selenium_env/venv/bin/python scripts/jarvis_vendor_reply_slack_post.py --from-triage

# Web 送信後 → 業者 YAML synced
~/selenium_env/venv/bin/python scripts/jarvis_triage_vendor_catchup.py
```

朝バンドル `jarvis_morning_mac_refresh.py` に組込済み（`--slack` 付き）。  
**Slack 本線**: `docs/KURASHIFT_業者返信_Slack操作_20261019.md`（送信／編集／返信なしボタン）。

## Dashboard 操作

1. **KURASHIFT** `/realestate/vendors` の「返信あり」行 → **返信を見る ↗**（または **要確認 ↗**）
2. またはホーム / **general（その他）** または `/mail/{id}` を開く
3. ラベル **「地場業者返信（milestone）」** を確認
4. テンプレ初稿を編集 → Gemini/Cursor 見直し可
5. **送信確認モーダル** → estate から返信

`vendors` に triage が無いときは **general ↗**（一覧で探す）。Mac で triage push が必要なら:

```bash
~/selenium_env/venv/bin/python scripts/jarvis_kurashift_vendor_reply_triage.py --push --mark-inbound-replied
```

## 正本

| 項目 | パス |
|---|---|
| 返信テンプレ | `config/kurashift_re_vendor_reply_template.yaml` |
| 業者リスト | `config/kurashift_re_vendor_list.yaml` |
| 取込 | `scripts/jarvis_kurashift_vendor_reply_triage.py` |
| YAML 同期 | `scripts/jarvis_triage_vendor_catchup.py` |
| 裁き方 | `config/grok_vendor_outreach_format.md` §返信 |

## 注意

- **auto_pass**（物件が条件外）≠ 業者ブロック
- 物件 PDF 付き返信は `property_mail_match --apply` も併走（morning refresh 内）
- OneDrive `5.やり取り.md` 追記は **パートナー専用**。業者返信は YAML + triage のみ
- 業者のメルマガ（一斉配信の読み物）は取り込まない（2026-11-21 松野さん「メルマガ。リアクション不要」）。件名・本文の「メルマガ／配信停止／毎号／今回の記事は／本メールでは…お届け」等で判定（`is_vendor_newsletter`）。Slack にも Dashboard にも出さず、stderr に `# skip newsletter` だけ残す
