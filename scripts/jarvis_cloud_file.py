"""OneDrive／Google Drive（CloudStorage）上のファイルを安全に読む小さな共通関数。

macOS のファイルオンデマンドでは、まだダウンロードされていないプレースホルダを読むと
OSError [Errno 11] Resource deadlock avoided（EDEADLK）が出る。数秒後に再試行すると
読めることが多いが、読めなくても 1 ファイルのせいでジョブ全体を落とさない。

    from jarvis_cloud_file import read_text_cloud, copy_cloud

    text = read_text_cloud(path)        # 読めなければ None（stderr に 1 行）
    ok = copy_cloud(src, dst)           # 失敗なら False
    r = sync_file_cloud(src, dst)       # 写す側の推奨。同じなら書かない・その場で書く（下の説明）

関連: jarvis_energy_cf_collect.py（ローカルコピー経由で読む先行例）

launchd から起動したプロセスは「未ダウンロードのファイルを取りに行く」設定が OFF
（getiopolicy_np = 1）で始まり、何度再試行しても EDEADLK になる（ターミナルは ON = 2）。
このモジュールを import した時点でプロセスの設定を ON にする（2026-11-14、311 が
10/24〜11/14 に同じ下書きで止まり続けた原因）。
"""

from __future__ import annotations

import shutil
import sys
import time
from pathlib import Path

# <sys/resource.h>
_IOPOL_TYPE_VFS_MATERIALIZE_DATALESS_FILES = 3
_IOPOL_SCOPE_PROCESS = 0
_IOPOL_MATERIALIZE_DATALESS_FILES_ON = 2


def enable_dataless_materialization() -> bool:
    """macOS: このプロセスで Drive／OneDrive の未ダウンロードファイルを読めるようにする。"""
    if sys.platform != "darwin":
        return False
    try:
        import ctypes

        libc = ctypes.CDLL(None, use_errno=True)
        rc = libc.setiopolicy_np(
            _IOPOL_TYPE_VFS_MATERIALIZE_DATALESS_FILES,
            _IOPOL_SCOPE_PROCESS,
            _IOPOL_MATERIALIZE_DATALESS_FILES_ON,
        )
        return rc == 0
    except Exception:  # noqa: BLE001 — 失敗しても従来どおり再試行で動く
        return False


enable_dataless_materialization()

DEFAULT_ATTEMPTS = 3
DEFAULT_WAIT_SEC = 2.0


def read_text_cloud(
    path: Path,
    *,
    encoding: str = "utf-8",
    errors: str = "replace",
    attempts: int = DEFAULT_ATTEMPTS,
    wait_sec: float = DEFAULT_WAIT_SEC,
) -> str | None:
    last: OSError | None = None
    for i in range(max(1, attempts)):
        try:
            return Path(path).read_text(encoding=encoding, errors=errors)
        except FileNotFoundError:
            return None
        except OSError as exc:
            last = exc
            if i + 1 < attempts:
                time.sleep(wait_sec)
    print(f"# cloud read skip: {path.name}: {last}", file=sys.stderr)
    return None


def read_text_retry(
    path: Path,
    *,
    encoding: str = "utf-8",
    attempts: int = 5,
    wait_sec: float = DEFAULT_WAIT_SEC,
) -> str:
    """read_text_cloud の「読めなければ例外」版。取込のように、読めない = 失敗にしたい所で使う。

    EDEADLK／EAGAIN（未ダウンロードの実体化待ち）だけを再試行し、ファイルが無い等は即座に投げる。
    """
    import errno

    for i in range(max(1, attempts)):
        try:
            return Path(path).read_text(encoding=encoding)
        except OSError as exc:
            if exc.errno not in (errno.EDEADLK, errno.EAGAIN, errno.EINTR) or i + 1 >= attempts:
                raise
            time.sleep(wait_sec)
    raise AssertionError("unreachable")


def copy_cloud(
    src: Path,
    dst: Path,
    *,
    attempts: int = DEFAULT_ATTEMPTS,
    wait_sec: float = DEFAULT_WAIT_SEC,
) -> bool:
    last: OSError | None = None
    for i in range(max(1, attempts)):
        try:
            shutil.copy2(src, dst)
            return True
        except OSError as exc:
            last = exc
            if i + 1 < attempts:
                time.sleep(wait_sec)
    print(f"# cloud copy skip: {src.name}: {last}", file=sys.stderr)
    return False


# ---------------------------------------------------------------------------
# Drive に「写す」側の共通関数（2026-12-21、アイテム571）
#
# Drive「★AIエージェントチーム」に「名前 2.md」が 100 件たまった。どれも macOS の File Provider が
# 同じ名前の衝突で横へ寄せた印（xattr com.apple.fileprovider.before-bounce）付きだった。
# 書き手は jarvis_agent_team_drive_sync.py と jarvis_agent_team_status_sync.py だけで、
#   - 同じ中身でも毎回書く（status_sync）
#   - 印ファイルを毎回消してから作り直す（status_sync）
#   - copy2 で元の古い日時に戻す（両方）
#   - 読めない時は比べずに上書きする（drive_sync）
#   - 子ワークツリーの古い中身でも書く（両方。中身の違う写し5件はどれも古い版）
#   - 2つの処理が同時に書く（status_sync が最後に drive_sync を呼ぶ・6:10 の launchd と重なる）
# の形で同じ名前へ書き込みが重なっていた。以下はそれを避ける書き方。
# 一時ファイル＋rename は Drive では「別ファイルを作って元を消す」になり衝突を増やすので使わない。
# ---------------------------------------------------------------------------


def _read_bytes_retry(path: Path, *, attempts: int, wait_sec: float) -> bytes | None:
    last: OSError | None = None
    for i in range(max(1, attempts)):
        try:
            return Path(path).read_bytes()
        except FileNotFoundError:
            raise
        except OSError as exc:
            last = exc
            if i + 1 < attempts:
                time.sleep(wait_sec)
    print(f"# cloud compare skip: {Path(path).name}: {last}", file=sys.stderr)
    return None


def sync_file_cloud(
    src: Path,
    dst: Path,
    *,
    attempts: int = DEFAULT_ATTEMPTS,
    wait_sec: float = DEFAULT_WAIT_SEC,
) -> str:
    """src を dst へ写す。戻り値: "same"（同じなので書かない）／"written"／"skipped"（Drive 側が
    読めず比べられない＝上書きしない）／"failed"（書けなかった）。

    - 中身が同じなら書かない
    - 書く時は同じファイルへその場で書く（消して作り直さない・rename しない）
    - 日時は元へ戻さない（copy2 を使わない。古い日時の上書きは衝突の元）
    """
    return write_bytes_cloud(Path(src).read_bytes(), dst, attempts=attempts, wait_sec=wait_sec)


def write_bytes_cloud(
    data: bytes,
    dst: Path,
    *,
    attempts: int = DEFAULT_ATTEMPTS,
    wait_sec: float = DEFAULT_WAIT_SEC,
) -> str:
    """data を dst へ。sync_file_cloud と同じ決まり（同じなら書かない・その場で書く）。"""
    dst = Path(dst)
    if dst.exists():
        try:
            cur = _read_bytes_retry(dst, attempts=attempts, wait_sec=wait_sec)
        except FileNotFoundError:
            cur = b"\0missing"
        if cur is None:
            return "skipped"
        if cur == data:
            return "same"
    last: OSError | None = None
    for i in range(max(1, attempts)):
        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            with open(dst, "wb") as f:  # 既存ならその場で切り詰めて書く（同じ Drive 項目のまま）
                f.write(data)
            return "written"
        except OSError as exc:
            last = exc
            if i + 1 < attempts:
                time.sleep(wait_sec)
    print(f"# cloud write skip: {dst.name}: {last}", file=sys.stderr)
    return "failed"


def write_text_cloud(dst: Path, text: str, *, encoding: str = "utf-8") -> str:
    """文字列を dst へ。同じなら書かない。戻り値は sync_file_cloud と同じ。"""
    return write_bytes_cloud(text.encode(encoding), dst)


class CloudWriterLock:
    """同じ写し先へ書く処理を1つに限る（プロセス間・fcntl）。with で使うか release() を呼ぶ。"""

    def __init__(self, name: str, *, wait_sec: float = 900.0, lock_dir: Path | None = None) -> None:
        import tempfile

        d = Path(lock_dir) if lock_dir else Path(tempfile.gettempdir())
        self.path = d / f"jarvis_cloud_writer_{name}.lock"
        self.wait_sec = wait_sec
        self._fh = None

    def acquire(self) -> bool:
        import fcntl

        self.path.parent.mkdir(parents=True, exist_ok=True)
        fh = open(self.path, "a+")
        deadline = time.monotonic() + max(0.0, self.wait_sec)
        while True:
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                self._fh = fh
                return True
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    fh.close()
                    return False
                time.sleep(1.0)

    def release(self) -> None:
        if self._fh is not None:
            import fcntl

            try:
                fcntl.flock(self._fh.fileno(), fcntl.LOCK_UN)
            finally:
                self._fh.close()
                self._fh = None

    def __enter__(self) -> "CloudWriterLock":
        if not self.acquire():
            raise TimeoutError(f"lock busy: {self.path}")
        return self

    def __exit__(self, *exc: object) -> None:
        self.release()


def is_linked_worktree(repo: Path) -> bool:
    """repo が git の子ワークツリー（git worktree add で作った側）なら True。

    子ワークツリーは main より古い中身のことがあり、Drive の写しを古い版で上書きする
    （2026-12 の競合で中身の違う写し5件はどれも古い版だった）。
    """
    git = Path(repo) / ".git"
    return git.is_file()  # 子ワークツリーの .git は「gitdir: …」と書いたファイル。本体はディレクトリ
