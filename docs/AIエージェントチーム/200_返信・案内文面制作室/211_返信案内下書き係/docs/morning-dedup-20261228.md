# 211 朝便: 同日重複防止と候補件数の調査

## 実装

- Mac: `launchd/reply_draft_211_runner.sh` → `jarvis_reply_draft_211.py --morning --with-fetch`。
- GHA: `jarvis-reply-draft-211.yml` → `jarvis_gha_reply_draft_211.py` → Graph materialize → night_triage → 同じ211入口の `--apply --report`。
- 社員 `scripts/` は案内だけで、別の投稿実装はない。
- 正本保存後の hub 投稿だけを、既存 `sync_meta` の自由文字列主キー `reply_draft_211:morning_slack:<JST日付>` で排他。
  PostgREST `on_conflict=key` と `resolution=ignore-duplicates,return=representation` で、返却行がある実行だけ投稿する。
- 表・列・DB関数・enum等の許可値は追加しない。既存の `job_ok:reply_211` や heartbeat の値も変えない。
- 起案0・要確認0では印を置かない。2回目も起案・PUT・311引渡し・実行記録を継続。
  GHA の `Finish`、見積B相談、失敗通知は変更しない。
- 共有ストア障害時は hub 投稿を保留し、`#ops` とローカル実行記録へ失敗を残して終了コード1。
- 投稿権を先に確保するため、確保後のプロセス停止・Slack失敗・応答喪失では印を保持する。
  これは二重投稿防止を優先する方式であり、必ず1回届く保証ではない。復旧は Slack 到達状況と日付印の確認後に人が判断する。
- `--dry-run` は共有印を GET するだけで `send` / `duplicate` を出す。送信・印の作成・正本保存はしない。
  GHA ラッパの既存 dry-run は triage queue 保存等を実施するため、純粋な無書込検証には下記の隔離テストを使う。

## 古い候補スキップ: 事実

2026-12-28 に以下を読取確認した（本文・宛先は本資料へ転記しない）。

- Mac `~/Library/Logs/jarvis_reply_draft_211/morning.out.log` の直近実行は起案1・見積B0・古い候補4。
- GHA [run 52208470508](https://github.com/m19mhrts83-cyber/project-GE/actions/runs/52208470508) は11:18 JST開始、同じく起案1・見積B0だが古い候補0。前2回の開始は10:48／11:32 JST。
- Mac の現在の queue を211フィルタに通すと古い候補4を再現。4件とも受信日時は時刻のない日付文字列で、status=pending。
- Mac queue は継続利用。GHA は checkout 上に queue を作り、workflow に queue 復元はない。
  private-data は非公開リポを重ねるが、`config/private_sync_paths.txt` は queue.json を同期対象にしていない。
- `jarvis_night_triage.load_queue()` の期限切れ処理は `%Y/%m/%d %H:%M` でのみパースする。
  古い日付だけの入力は処理を抜け、同じ日付に時刻を足した入力だけ skipped に変わることを隔離実験で確認。
- 一方、211の `_parse_received()` は日付だけも読む。そのため、この4件はpendingに残り、211側で古い候補として数えられる。
- GHA の当該ログは素材4フォルダ・新規候補3を示す。共有の全候補件数を数えているわけではなく、それぞれのローカル queue の件数である。

## 推測

Mac で過去に蓄積した日付のみの候補が自動期限切れから漏れ、毎朝4件と数え直されている。
GHA は新規queueから現在の素材で候補抽出するため、同じ過去候補を持たず0になると考えられる。
現在のMac状態とコードはこの説明に一致する。

## 未確認・改善案（今回未実装）

- 各朝便の直前queue全体は保存されておらず、4件それぞれの初回生成時点や当該GHAの終了queueとのID照合は未確認。
- 案: triage の期限切れ処理でも日付のみを読めるようにし、Macの既存候補を整える。
  候補件数の意味を「今回抽出」と「蓄積済み」に分けるかは別途判断する。
- 案: 同日2回目で起案件数等が増えた場合のみ追報する。比較対象と増加条件を決めてから別変更とし、今回は一律同日抑止。

## 検証

`python -m unittest scripts.tests.test_reply_draft_211_daily_notice scripts.tests.test_reply_draft_211_closed`

共有ストアを模した隔離テスト: 2経路の同日抑止、16並列の確保で勝者1件、UTC/JST日境界、翌日初回、
dry-run読取のみ・2回目duplicate、共有ストア障害、Slack失敗時の印保持・ops、2回目もapply/311/実行記録継続、
対象0件で印を作らないこと、GHAラッパの共通入口を確認。既存のクローズ案件・見積Bテストも実行する。
本番Supabaseは対象キーをGETし読取可・当日印なしを確認しただけで、印の作成もSlack実投稿もしていない。
