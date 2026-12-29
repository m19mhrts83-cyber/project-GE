# フロー（AIオートメーション／Flowforge 写し）

<!-- flow-source:begin（自動・scripts/agent_flow_source_links.py。手で直さない） -->
- **フローの正**: [Jarvis ダッシュボード /agent-team/516](https://jarvis-dashboard-amber.vercel.app/agent-team/516)と、このフォルダの [`flow.json`](./flow.json)
- FlowForge は移行期間の参考・読むだけ: [flow_dCheumorewDolXnfpksSuWKu](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_dCheumorewDolXnfpksSuWKu)
- 本文で FlowForge を「本線」「正本」と書いた所は、移行期間の参考として読む（2026-12-06〜）
<!-- flow-source:end -->

第2段階（動きの作り込み）の正。編成は第1段階（ビルダー）で先に固める。  
作り方: [`06_社員の作り方_二段階_20261009.md`](../../06_社員の作り方_二段階_20261009.md)

- Flowforge 入口: https://flowforge-259747770348.asia-northeast1.run.app/
- **この体のフロー**: [業者開拓 見守り（516／GHA16:00）](https://flowforge-259747770348.asia-northeast1.run.app/flows/flow_dCheumorewDolXnfpksSuWKu)（設計図。実行エンジンではない）
- **役割分担（B'）**: 実行=番頭さん（S2・2026-12-13〜／S9・2026-12-18〜）／ホーク（S4）／見守り=516（検知・報告）。二重実行しない。S2・S9 のバッチ・キューが届いたらホークは触らず番頭さんへ
- **見守り本線**: GHA `kurashift-vendor-outreach-stall.yml`（平日16:00 JST・`--skip-refill`）
- **補給保険（Mac）**: `scripts/jarvis_vendor_outreach_stall_runner.py --lane all`（Drive outbox）

## 型（Day2サンプルと同型）

1. 起動（合図）
2. 取得・確認
3. まとめ
4. Slack へ報告

## 手順メモ

1. **起動**
   - 時間: **GHA 平日16:00**（見守り・sync_meta）／Mac 朝 soft-fail・夕方 `--evening`（補給＋週次ゲート）
   - 届いたら: inbox poll 後フック（S2/S4/S9 再生成依頼）
   - 失敗見回り: `needs_refill` / stale marks / bridge NG
   - 日報メールの `--mark` 取込: `mgmt-`=管理会社台帳／`repair-`=修繕台帳／他=RE台帳。失敗行があるメールは処理済みにせず再取込（2026-11-25）
2. **取得・確認**
   - S2/S9 は Supabase の業者表、S4 は YAML の pending/discovered と日次枠
   - GHA は S2/S9 を表から直接読み、S4 だけ Secret（gzip|B64）から YAML を作る。inbox 消化は Mac
3. **まとめ**
   - **GHA**: `--skip-refill`（Drive 書かない）。sync_meta＋Slack のみ
   - **Mac**: 不足時 outbox_to_teams/re:
     - S2 → `action: s2_batch`
     - S4 → `action: s4_queue`
     - S9 → `action: s9_precheck`
   - 対外送信はしない（定型送信は S2・S9＝番頭さん・S4＝ホーク。了承なしで送る・11/17）
   - **S2 の停滞時**は送信再開ではなく追加バッチ（`-r2`）。送り手は箱からしか送らないため。外すのは送った社（mark あり）と保留中の社だけ。渡したが送られなかった社は候補に戻して先頭へ（2026-12-13。以前の「過去28日に渡した社は除外」は戻った社まで外して候補が痩せていた）
   - **同じ社を2日渡して、最後に渡してから24時間 mark なし**→保留（書き込み前に判定。`#consult` に1回・14日後に再挑戦）。2回渡した社は猶予中も再投入せず次の社へ（2026-11-06・11-30 改定）。接触済みと同じドメインの `discovered` 社は「重複の疑い」で外す
   - **同じ束を重ねない（2026-12-25）**: `re/` に残る同じ種類の最新の版と中身（社の並び・経路・今日の上限・S2 は週）が同じなら、新しい MD を足さない。前の版は動かさない（処理後に `90_archive` へ移すのは受け手）。渡した回数とクールダウンは従来どおり数えるので、2日で保留→次の社へ進む
   - **未実行（2026-12-25）**: 確認ダイアログが通らない・完了画面が出ない社は `--status pending --note "未実行 YYYY-MM-DD 確認ダイアログ"`（日付は試した日）。1日目は候補のまま、別の日にもう一度未実行なら台帳が自動で skip にし、次の社で埋める。メール・電話には回さない
   - **保留は人の判断待ちにしない**: 送り手（S2 は番頭さん `<@U0CM0MLFBGT>`）が `#consult` スレに社ごとに「社名・何が気になるか・どうすれば送れるか」1行。理由が無ければ次の再依頼で送る（11/18 方針・12/13 文面）
4. **Slack**
   - **週次** `#report`（healthy・タイトル「Grokサポート見守り｜業者開拓」・レーン擬似表）
   - **即時** `#ops`（異常・枯渇）。S2 の「次:」は番頭さんをメンション
   - 要ボスのみ `#consult`（定型の送信は要ボスにしない。保留の相談は送り手宛て）

## 業者返信の全文表示とやり取りフォルダ（2026-12-04 松野さん依頼）

業者からの返信メール（estate）は朝の取込 `jarvis_kurashift_vendor_reply_triage.py --push --mark-inbound-replied --slack`（Mac 朝バンドル）が拾う。その中で次の3つを足した。

| 番号 | 工程 | 実行者／道具 | 入力 → 出力 | 成功／失敗 |
|---|---|---|---|---|
| 1 | 取込（既存） | プログラム／Gmail estate → Supabase `triage_items` | 業者からの最新メール → 業者返信の行 | 失敗は朝バンドルの soft-fail |
| 2 | やり取りフォルダ同期（新） | プログラム／`scripts/jarvis_vendor_thread_folder.py` | estate Gmail のその業者との送受信 → OneDrive `26_パートナー社への相談/V_<業者名>/5.やり取り.md` と `payload.vendor_thread` | 業者ごとに失敗を数える。失敗しても 3 は出す |
| 3 | Slack `#consult` に全文（変更） | プログラム／`jarvis_vendor_reply_slack_post.py`（516 の顔） | 受信本文を全文（引用・署名は省略、3000 字ごとに分割）＋返信 N 回 | 投稿済み印 `slack_vr_posted_at` |
| 4 | 判断（既存） | 人（松野さん）／Slack ボタン・ダッシュボード | 送信／返信なし／担当待ち | 送信は松野さんのボタンだけ |
| 5 | ダッシュボードのスレッド表示（新） | プログラム／jarvis-dashboard `/mail/[id]` | estate Gmail を読んで「この業者とのやり取り」を新しい順に | Gmail が読めない時は取込済みの行だけで表示し、そう書く |

決めたこと（変えるならここ）:

- **共用の自動配信アドレスは対象外**（2026-12-05）: アットホームの `noreplyto@…` のように複数の会社が同じアドレスで送る差出人は、2 のフォルダ同期にも 5 のスレッド表示にも使わない（他社のメールが混ざるため）。5 はその旨だけを表示する。
- **「松野さんの応答」の数え方**: その業者から最初にメールが届いた後に、estate から**その業者宛てに送ったメール**の数。最初の問合せ（S2 送付）は数えない。Slack の「この草案で送信」も Gmail 送信なので数える。メルマガ（一斉配信）と二重配信は数えない・載せない。
- **しきい値**: 既定 3 回。`config/kurashift_re_vendor_reply_template.yaml` の `settings.thread_folder_min_replies`、環境変数 `JARVIS_VENDOR_THREAD_MIN_REPLIES`、`--min-replies` の順に上書き。
- **置き場所**: 既存のパートナーやり取りと同じ `215_神・大家さん倶楽部/C2_ルーティン作業/26_パートナー社への相談/` の下に `V_<業者名>`。P 番号（連絡先一覧の名簿）には足さない（足すと業者返信カードが出なくなる）。
- **書き方**: 既存の 5.やり取り.md と同じ見出し（`### 日時｜業者名｜相手から返信/自分から送信｜要約`、新しい順、`---` 区切り）。見出しの下に `<!-- gmail:<id> -->` を入れて二重追記を防ぐ。一度作った業者は件数に関係なく以後も追記。
- 手で回す: `scripts/jarvis_vendor_thread_folder.py --check`（設定の確認だけ）／`--dry-run`（既定）／`--apply`／`--email <業者アドレス>`。止める: 取込に `--no-thread-folder`。

## やらないこと

- FlowForge を実行エンジンにする（設計図・ラベル用）
- GHA から Drive outbox を書く
- 部長ボックスへの「再生成して」再依頼の洪水（Mac 自律 refill に寄せる）
- FlowForge 内で YAML を手編集する二重経路
- 業者返信の自動送信（スレッド同期・全文表示は読むだけ。送るのは松野さんのボタンだけ）
