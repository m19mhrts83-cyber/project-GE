# -*- coding: utf-8 -*-
"""年の総括の載せ方（アイテム788）: 点検と台帳の形。通信はしない。"""
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import private_materials_publish as pub  # noqa: E402


def plan(items, extra=()):
    return {"year": "2026", "title": "t", "sections": [{"id": "a", "title": "A", "items": items}],
            "extra": list(extra)}


class BuildTest(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def test_links_and_keys(self):
        (self.dir / "a.html").write_text('<a href="sub/b.pdf"><a href="https://x.example/"><a href="#t">')
        (self.dir / "b.pdf").write_bytes(b"pdf")
        a = {"path": "v1/a.html", "src": "a.html", "title": "A"}
        _, _, bad = pub.build(plan([a]), self.dir)
        self.assertEqual(bad, ["リンク切れ: v1/a.html → sub/b.pdf"])
        m, blobs, bad = pub.build(plan([a], [{"path": "v1/sub/b.pdf", "src": "b.pdf"}]), self.dir)
        self.assertEqual(bad, [])
        self.assertEqual({f["key"] for f in m["files"].values()}, set(blobs))
        self.assertTrue(all(k.isascii() and k.startswith("2026/") for k in blobs))
        self.assertNotIn("src", m["sections"][0]["items"][0])

    def test_parent_and_encoded_links(self):
        known = {"v1/a.html", "v1/まとめ.pdf"}
        body = '<a href="../a.html"><a href="../%E3%81%BE%E3%81%A8%E3%82%81.pdf"><img src="data:x">'
        self.assertEqual(pub.broken_links("v1/p/i.html", body, known), [])

    def test_unquoted_and_parts(self):
        self.assertEqual(pub.broken_links("v1/a.html", "<a href=b.pdf>x</a><a href='#t'>", set()), ["b.pdf"])
        body = ('<img src=a.png><img srcset="b.png 1x, https://x.example/c.png 2x"><img src="data:image/png;base64,x">'
                '<link rel="stylesheet" href="d.css"><p style="background:url(e.png)"><style>p{mask:url(#m)}'
                'q{background:url("f.png")}</style><script src="https://x.example/g.js"></script><use href="#h">')
        self.assertEqual(pub.outside_parts(body), ["a.png", "b.png", "d.css", "e.png", "f.png"])

    def test_same_path(self):
        for n in ("a.pdf", "b.pdf"):
            (self.dir / n).write_bytes(n.encode())
        one = {"path": "v1/a.pdf", "src": "a.pdf", "title": "A"}
        self.assertEqual(pub.build(plan([one, one]), self.dir)[2], [])
        self.assertEqual(len(pub.build(plan([one, {**one, "src": "b.pdf"}]), self.dir)[2]), 1)

    def test_missing_and_unknown_type(self):
        (self.dir / "x.exe").write_bytes(b"x")
        _, _, bad = pub.build(plan([{"path": "x.exe", "src": "x.exe", "title": "x"},
                                    {"path": "n.pdf", "src": "n.pdf", "title": "n"}]), self.dir)
        self.assertEqual(len(bad), 2)


if __name__ == "__main__":
    unittest.main()
