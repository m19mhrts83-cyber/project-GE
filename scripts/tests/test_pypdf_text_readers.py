"""pypdf で PDF の文字を読む4本が、版を上げても同じ結果を返すかの試験（アイテム570）。

PDF は試験の中で一から組み立てる架空の物だけ（日本語の文字は ToUnicode で引ける形にする）。
CI は 3.9 では pypdf 6.21.x、3.14 では 7.x が入るので、両方の系で同じ試験が通ることを見る。
"""
from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

try:
    import pypdf  # noqa: F401

    HAVE_PYPDF = True
except ImportError:  # pragma: no cover - CI では入れている
    HAVE_PYPDF = False


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, REPO / rel)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def build_pdf(pages: list[list[tuple[float, float, str]]], width: int = 612, height: int = 792) -> bytes:
    """(x, y, 文字列) を置いた PDF を返す。字形は持たず、ToUnicode で文字に戻せる形だけ作る。"""
    chars = sorted({c for page in pages for _, _, t in page for c in t})
    cid = {c: i + 1 for i, c in enumerate(chars)}
    bfchar = "\n".join(f"<{cid[c]:04X}> <{c.encode('utf-16-be').hex().upper()}>" for c in chars)
    cmap = (
        "/CIDInit /ProcSet findresource begin\n12 dict begin\nbegincmap\n"
        "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def\n"
        "/CMapName /Fake-UCS def\n/CMapType 2 def\n"
        "1 begincodespacerange\n<0000> <FFFF>\nendcodespacerange\n"
        f"{len(chars)} beginbfchar\n{bfchar}\nendbfchar\n"
        "endcmap\nCMapName currentdict /CMap defineresource pop\nend\nend\n"
    ).encode()

    objs: list[bytes] = []  # 1 始まりの番号で参照する

    def add(body: bytes) -> int:
        objs.append(body)
        return len(objs)

    def stream(data: bytes) -> bytes:
        return b"<< /Length %d >>\nstream\n" % len(data) + data + b"\nendstream"

    catalog = add(b"")  # 後で埋める
    pages_id = add(b"")
    tounicode = add(stream(cmap))
    descendant = add(
        b"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /FakeGothic"
        b" /CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) /Supplement 0 >> /DW 1000 >>"
    )
    font = add(
        b"<< /Type /Font /Subtype /Type0 /BaseFont /FakeGothic /Encoding /Identity-H"
        b" /DescendantFonts [%d 0 R] /ToUnicode %d 0 R >>" % (descendant, tounicode)
    )
    kids = []
    for page in pages:
        ops = []
        for x, y, t in page:
            hexs = "".join(f"{cid[c]:04X}" for c in t)
            ops.append(f"BT /F1 10 Tf 1 0 0 1 {x:g} {y:g} Tm <{hexs}> Tj ET")
        content = add(stream("\n".join(ops).encode()))
        kids.append(
            add(
                b"<< /Type /Page /Parent %d 0 R /MediaBox [0 0 %d %d]"
                b" /Resources << /Font << /F1 %d 0 R >> >> /Contents %d 0 R >>"
                % (pages_id, width, height, font, content)
            )
        )
    objs[catalog - 1] = b"<< /Type /Catalog /Pages %d 0 R >>" % pages_id
    objs[pages_id - 1] = b"<< /Type /Pages /Kids [%s] /Count %d >>" % (
        b" ".join(b"%d 0 R" % k for k in kids),
        len(kids),
    )

    out = bytearray(b"%PDF-1.7\n")
    offsets = []
    for i, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root %d 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, catalog, xref)
    return bytes(out)


def lines_page(lines: list[str], top: float = 750, step: float = 20) -> list[tuple[float, float, str]]:
    return [(50, top - i * step, t) for i, t in enumerate(lines)]


@unittest.skipUnless(HAVE_PYPDF, "pypdf が無い")
class PypdfReadersTest(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.dir = Path(self._td.name)

    def tearDown(self) -> None:
        self._td.cleanup()

    def write(self, name: str, data: bytes) -> Path:
        p = self.dir / name
        p.write_bytes(data)
        return p

    def test_builder_roundtrip(self) -> None:
        reader = pypdf.PdfReader(self.write("a.pdf", build_pdf([lines_page(["架空の表", "2026/10"]), lines_page(["二枚目"])])))
        self.assertEqual(len(reader.pages), 2)
        self.assertEqual(reader.pages[0].extract_text().splitlines(), ["架空の表", "2026/10"])
        self.assertEqual(reader.pages[1].extract_text(), "二枚目")

    def test_rent_deposit_pdf_text(self) -> None:
        ing = _load("jarvis_rent_deposit_ingest", "scripts/jarvis_rent_deposit_ingest.py")
        pdf = self.write(
            "statement.pdf",
            build_pdf([lines_page(["送金明細（架空）", "101 ¥10,000"]), lines_page(["102 ¥11,000"])]),
        )
        self.assertEqual(ing.pdf_text(pdf).splitlines(), ["送金明細（架空）", "101 ¥10,000", "102 ¥11,000"])

    def test_tax_annual_salary(self) -> None:
        tax = _load("jarvis_tax_annual_income", "scripts/jarvis_tax_annual_income.py")
        pdf = self.write("r.pdf", build_pdf([lines_page(["収入金額等", "給与", "区分", "ア", "1,234,567", "雑"])]))
        self.assertEqual(tax.extract_salary_gross_yen(pdf), 1234567)

    def test_orix_latest_month(self) -> None:
        orix = _load(
            "orix_repayment_pdf_postprocess",
            "215_kamiooya/C1_cursor/tax_docs_tools/orix_repayment_pdf_postprocess.py",
        )
        pdf = self.write(
            "o.pdf",
            build_pdf(
                [
                    lines_page(
                        [
                            "対象期間 （自） 2025/10/01～ 2026/04/30",
                            "2026/022026/02/10",
                            "2026/032026/03/10",
                            "作成日 2026/04/30",
                        ]
                    )
                ]
            ),
        )
        text = orix.extract_pdf_text(pdf)
        self.assertEqual(orix.latest_month_from_glued_rows(text), (2026, 3))
        self.assertEqual(orix.parse_period_start_end(text), ((2025, 10), (2026, 4)))

    def test_kc_loan_positions_and_rows(self) -> None:
        kc = _load("kc_loan_ref_parse", "scripts/kc_loan/kc_loan_ref_parse.py")
        if not kc.pypdf_version_ok(pypdf.__version__):
            self.skipTest("6.18.1 より前は位置がずれるので els_from_pdf は止まる（test_kc_loan_version_guard）")
        page = [
            (10, 700, "区分"),
            (100, 700, "借入先"),
            (10, 650, "新規"),
            (100, 650, "架空銀行"),
            (300, 650, "1,000"),
            (1010, 650, "10:30"),
        ]
        pdf = self.write("k.pdf", build_pdf([page], width=1200))
        els = list(kc.els_from_pdf(str(pdf)))
        self.assertEqual([(pn, round(x), round(y), t) for pn, x, y, t in els], [(0, x, y, t) for x, y, t in page])
        rows = kc.parse(str(pdf))
        self.assertEqual(len(rows), 1)
        self.assertEqual(
            {k: rows[0][k] for k in ("kubun", "lender", "amount", "time", "page")},
            {"kubun": "新規", "lender": "架空銀行", "amount": "1,000", "time": "10:30", "page": 0},
        )

    def test_kc_loan_version_guard(self) -> None:
        kc = _load("kc_loan_ref_parse", "scripts/kc_loan/kc_loan_ref_parse.py")
        for ver, ok in [("6.13.0", False), ("6.18.0", False), ("6.18.1", True), ("6.21.4", True), ("7.4.2", True), ("7.0.0rc1", True), ("7", True)]:
            self.assertEqual(kc.pypdf_version_ok(ver), ok, ver)
        pdf = self.write("g.pdf", build_pdf([[(10, 700, "区分")]]))
        real = pypdf.__version__
        try:
            pypdf.__version__ = "6.13.0"
            with self.assertRaises(RuntimeError):
                list(kc.els_from_pdf(str(pdf)))
        finally:
            pypdf.__version__ = real


if __name__ == "__main__":
    unittest.main()
