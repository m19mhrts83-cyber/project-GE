# tests/ — 611

完了条件のチェックリスト。実行ツールが変わっても同じチェックで揃える。

`python3 -m unittest scripts/tests/test_resource_611.py scripts/tests/test_resource_611_trial.py`

運用口の外部送信・DB書込は差し替えて検証。実データは `run --dry-run` だけで確かめる。
