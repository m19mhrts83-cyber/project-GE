"""Google OAuth トークン保存の共通口（スコープを落とさない）。

問題（2026-11-10 調査）: 各スクリプトが「自分に必要な狭いスコープ」で token を読み、
期限切れで refresh したあと `creds.to_json()` をそのまま上書きしていた。refresh_token 自体の
許可（例: estate の gmail.send）は Google 側で生きているのに、ファイルの `scopes` が
gmail.readonly だけに書き換わり、ヘルスチェックや送信側が「送信許可が切れた」と判断していた。

対策（2026-12-29 改定）: refresh_token が同じ（＝同じ許可）で、今回の creds の scopes が既存より
狭いときは、ファイルを書かない。google-auth は読み込み時に指定した scopes を refresh に送るので、
受け取る access token も狭い。以前の「scopes の記録だけ合流して保存」は、記録は 3 つのままで
中の access token だけ読み取り専用になり、期限が切れるまで（約1時間）ほかの処理の送信が 403 になった
（12/29 23:37・estate）。狭い処理はメモリ上の token で動くので、保存しなくても困らない。
新しく同意し直した（refresh_token が変わった）ときは、そのまま保存する。
値はログに出さない。
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any


def _scope_set(data: dict[str, Any]) -> set[str]:
    raw = data.get("scopes") or []
    return set(raw.split() if isinstance(raw, str) else raw)


def narrows_scopes(new_json: str, existing: dict[str, Any] | None) -> bool:
    """同じ refresh_token のまま、保存すると許可が減るなら True。

    scopes の指定なしで refresh した token（new が空）は許可が絞られないので False。
    """
    data = json.loads(new_json)
    if not existing or not data.get("refresh_token") or data.get("refresh_token") != existing.get("refresh_token"):
        return False
    new = _scope_set(data)
    return bool(new) and not _scope_set(existing) <= new


def save_creds_keep_scopes(path: str | os.PathLike, creds: Any) -> bool:
    """creds.to_json() を保存する（一時ファイル→置き換え）。許可が減るなら書かずに False。"""
    p = Path(path)
    existing = None
    if p.is_file():
        try:
            existing = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            existing = None
    text = creds.to_json()
    if narrows_scopes(text, existing):
        return False
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=p.name + ".", dir=str(p.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        try:
            os.chmod(tmp, p.stat().st_mode & 0o777 if p.exists() else 0o600)
        except OSError:
            pass
        os.replace(tmp, p)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return True
