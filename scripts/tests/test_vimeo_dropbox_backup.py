#!/usr/bin/env python3
"""Vimeo → Dropbox 退避の試作のテスト（ネットワーク・実アカウント不要。偽の API で動かす）。"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import vimeo_dropbox_backup as v  # noqa: E402


def _video(vid: str, name: str, downloads: list[dict], folder: str | None = "講座A") -> dict:
    return {
        "uri": f"/videos/{vid}",
        "name": name,
        "duration": 600,
        "parent_folder": {"name": folder} if folder else None,
        "privacy": {"view": "disable"},
        "download": downloads,
    }


VIDEOS = [
    _video("101", "第1回: 物件選び", [
        {"quality": "hd", "rendition": "1080p", "type": "video/mp4", "size": 300, "width": 1920, "link": "https://dl/101-1080"},
        {"quality": "source", "rendition": "source", "type": "video/quicktime", "size": 900, "link": "https://dl/101-src"},
    ]),
    _video("102", "第2回/融資", [
        {"quality": "sd", "rendition": "540p", "type": "video/mp4", "size": 100, "width": 960, "link": "https://dl/102-540"},
        {"quality": "hd", "rendition": "720p", "type": "video/mp4", "size": 200, "width": 1280, "link": "https://dl/102-720"},
    ], folder=None),
    _video("103", "リンク無し", []),
]


class FakeApi:
    def __init__(self, videos: list[dict], status_for: dict[str, int] | None = None):
        self.videos = {v.video_id_of(x): x for x in videos}
        self.status_for = status_for or {}
        self.calls: list[str] = []
        self.auth_seen: set[str] = set()

    def __call__(self, url: str, headers: dict[str, str]) -> v.Response:
        self.calls.append(url)
        self.auth_seen.add(headers.get("Authorization", ""))
        path = url.replace(v.API_BASE, "").split("?")[0]
        if path == "/me/videos":
            if "page=2" in url:
                return v.Response(200, {}, json.dumps({"data": list(self.videos.values())[2:], "paging": {"next": None}}).encode())
            return v.Response(200, {}, json.dumps({"data": list(self.videos.values())[:2], "paging": {"next": "/me/videos?page=2"}}).encode())
        vid = path.rsplit("/", 1)[-1]
        if vid in self.status_for:
            return v.Response(self.status_for.pop(vid), {}, b"")
        return v.Response(200, {}, json.dumps(self.videos[vid]).encode())


class FakeDownloader:
    """size 通りの中身を書く。fail_once に入れた id は途中まで書いて例外。"""

    def __init__(self, sizes: dict[str, int], fail_once: set[str] | None = None):
        self.sizes = sizes
        self.fail_once = set(fail_once or ())
        self.offsets: list[tuple[str, int]] = []

    def __call__(self, url: str, part: Path, offset: int) -> int:
        self.offsets.append((url, offset))
        total = self.sizes[url]
        if url in self.fail_once:
            self.fail_once.discard(url)
            part.write_bytes(b"x" * (total // 2))
            raise ConnectionError("通信が切れた")
        with open(part, "ab" if offset else "wb") as f:
            f.write(b"x" * (total - offset))
        return part.stat().st_size


SIZES = {"https://dl/101-src": 900, "https://dl/102-720": 200}


class TestPick(unittest.TestCase):
    def test_prefers_source(self):
        self.assertEqual(v.pick_download(VIDEOS[0])["rendition"], "source")

    def test_largest_when_no_source(self):
        self.assertEqual(v.pick_download(VIDEOS[1])["rendition"], "720p")

    def test_none_without_links(self):
        self.assertIsNone(v.pick_download(VIDEOS[2]))

    def test_relpath_is_safe(self):
        self.assertEqual(v.target_relpath(VIDEOS[0], v.pick_download(VIDEOS[0])), "講座A/101_第1回_ 物件選び.mov")
        self.assertEqual(v.target_relpath(VIDEOS[1], v.pick_download(VIDEOS[1])), "102_第2回_融資.mp4")


class TestToken(unittest.TestCase):
    def test_reads_only_the_key(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / ".env"
            p.write_text("# c\nOTHER=1\nexport VIMEO_ACCESS_TOKEN='abc'\n", encoding="utf-8")
            self.assertEqual(v.read_env_file(p, v.TOKEN_ENV), "abc")
            self.assertIsNone(v.read_env_file(p, "MISSING"))


class TestFlow(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dest = Path(self.tmp.name)
        self.api = FakeApi(VIDEOS)
        self.client = v.VimeoClient("tok", fetch=self.api, sleep=lambda s: None)
        rows = [v.inventory_row(x) for x in self.client.iter_videos()]
        v.save_json(self.dest / v.META_DIR / v.INVENTORY_FILE, {"videos": rows, "summary": v.summarize_inventory(rows)})
        self.rows = rows

    def tearDown(self):
        self.tmp.cleanup()

    def test_inventory_follows_paging_and_sums(self):
        s = v.summarize_inventory(self.rows)
        self.assertEqual((s["videos"], s["downloadable"], s["source_files"], s["total_bytes"]), (3, 2, 1, 1100))
        self.assertEqual(self.api.auth_seen, {"bearer tok"})

    def test_download_then_resume_after_failure(self):
        dl = FakeDownloader(SIZES, fail_once={"https://dl/101-src"})
        r1 = v.run_download(self.client, self.dest, downloader=dl, disk_free=lambda p: 10**12)
        self.assertEqual((r1["downloaded"], r1["failed"], r1["no_link"]), (1, 1, 1))
        self.assertTrue((self.dest / "講座A/101_第1回_ 物件選び.mov.part").is_file())

        r2 = v.run_download(self.client, self.dest, downloader=dl, disk_free=lambda p: 10**12)
        self.assertEqual((r2["downloaded"], r2["skipped_done"]), (1, 1))
        self.assertIn(("https://dl/101-src", 450), dl.offsets)  # 途中から続けた
        self.assertEqual((self.dest / "講座A/101_第1回_ 物件選び.mov").stat().st_size, 900)

        s = v.build_summary(self.dest)
        self.assertEqual((s["done"], s["no_link"], s["pending"], s["done_bytes"]), (2, 1, 0, 1100))

    def test_limit_and_disk_guard(self):
        dl = FakeDownloader(SIZES)
        r = v.run_download(self.client, self.dest, limit=1, downloader=dl, disk_free=lambda p: 10**12)
        self.assertEqual(r["downloaded"], 1)
        r = v.run_download(self.client, self.dest, downloader=dl, disk_free=lambda p: v.DISK_MARGIN_BYTES)
        self.assertEqual(r["downloaded"], 0)

    def test_size_mismatch_is_failure(self):
        dl = FakeDownloader({"https://dl/101-src": 800, "https://dl/102-720": 200})
        r = v.run_download(self.client, self.dest, downloader=dl, disk_free=lambda p: 10**12)
        self.assertEqual(r["failed"], 1)
        self.assertFalse((self.dest / "講座A/101_第1回_ 物件選び.mov").exists())

    def test_retries_on_429(self):
        api = FakeApi(VIDEOS, status_for={"101": 429})
        c = v.VimeoClient("tok", fetch=api, sleep=lambda s: None)
        self.assertEqual(v.video_id_of(c.get_video("101")), "101")


if __name__ == "__main__":
    unittest.main()
