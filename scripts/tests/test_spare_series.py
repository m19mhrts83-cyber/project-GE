"""余り枠④⑤⑥。架空の入力・通信とCLIはモック、更新・送信は行わない。"""
import base64
import io
import json
import os
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import spare_series as ss
import spare_window as sw


class SeriesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name) / "repo"
        self.root = Path(self.tmp.name) / "state"
        self.root.mkdir()
        (self.repo / "scripts").mkdir(parents=True)
        (self.repo / "launchd").mkdir()
        (self.repo / "scripts/a.py").write_text("# " + "/Users/" + "sample/run\nheadless=False\nload_dotenv()\n")
        (self.repo / "launchd/b.sh").write_text("#!/bin/sh\necho hello\n")
        self.files = ["scripts/a.py", "launchd/b.sh"]

    def test_handover_scoring_and_no_source_leak(self):
        items = ss.handover_items(self.repo, self.files)
        self.assertEqual(items[0]["id"], "scripts/a.py")
        self.assertGreater(items[0]["score"], items[1]["score"])
        self.assertNotIn("sample/run", json.dumps(items))
        self.assertIn("画面・ロック解除への依存", items[0]["reasons"])

    def test_tests_and_usage_reduce_score_and_symlinks_excluded(self):
        (self.repo / "scripts/README.md").write_text("usage")
        (self.repo / "scripts/out.py").symlink_to(self.repo / "scripts/a.py")
        files = self.files + ["scripts/README.md", "scripts/tests/test_a.py", "scripts/out.py"]
        items = ss.handover_items(self.repo, files)
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["score"], 13)

    def test_closed_window_does_not_claim_then_resume_and_mark(self):
        with patch.object(ss, "tracked", return_value=self.files):
            r = ss.inspect("handover", self.repo, self.root, claim=True, window={"open": False})
            self.assertFalse(r["open"])
            self.assertIsNotNone(r["next"])
            self.assertFalse((self.root / "handover.json").exists())
            r = ss.inspect("handover", self.repo, self.root, claim=True, window={"open": True})
            first = r["next"]["id"]
            self.assertTrue(r["open"])
            (self.repo / first).write_text("# fixed\n")
            self.assertEqual(ss.inspect("handover", self.repo, self.root)["next"]["id"], first)
            with self.assertRaises(ValueError):
                ss.mark("handover", self.root, "wrong", "tested")
            ss.mark("handover", self.root, first, "PR and test evidence")
            self.assertNotEqual(ss.inspect("handover", self.repo, self.root)["next"]["id"], first)
            self.assertIn(first, sw.read_json(self.root / "handover.json", {})["completed"])

    def test_requirements_and_version_comparison(self):
        req = self.repo / "requirements.txt"
        req.write_text("requests>=2\n# ignored\nPyYAML\n-r other.txt\npackage[extra]>=1\n")
        names = ss.requirement_names(self.repo, ["requirements.txt"])
        self.assertIn("pyyaml", names)
        self.assertIn("package", names)
        self.assertNotIn("ignored", names)
        self.assertEqual(ss.version("v1.4.316\n"), "1.4.316")
        self.assertGreater(ss.version_key("1.10.0"), ss.version_key("1.9.99"))
        self.assertEqual(ss.version_key("3.14"), ss.version_key("3.14.0"))

    def test_read_only_tool_probe_with_release_links_and_failures(self):
        spec = {"name": "gh", "command": ["gh", "--version"], "kind": "github",
                "source": "https://api.github.com/repos/cli/cli/releases/latest",
                "release_notes": "https://github.com/cli/cli/releases"}
        with patch.object(ss.shutil, "which", return_value="/bin/tool"), \
             patch.object(ss, "run", return_value="gh version 1.9.0") as run, \
             patch.object(ss, "fetch", return_value='{"tag_name":"v1.10.0"}'):
            r = ss.inspect_tool(spec)
            self.assertEqual(r["status"], "newer_available")
            self.assertEqual(r["latest"], "1.10.0")
            run.assert_called_once_with(["gh", "--version"])
        with patch.object(ss.shutil, "which", return_value=None), patch.object(ss, "fetch") as fetch:
            self.assertEqual(ss.inspect_tool(spec)["status"], "not_installed")
            fetch.assert_not_called()
        with patch.object(ss.shutil, "which", return_value="/bin/tool"), \
             patch.object(ss, "run", side_effect=ValueError("sensitive stderr")):
            r = ss.inspect_tool(spec)
            self.assertEqual(r["status"], "unavailable")
            self.assertNotIn("sensitive", json.dumps(r))

    def test_other_tool_sources_and_prerelease_fail_closed(self):
        fixtures = [("python", "Python 3.14.1", "3.14.1"),
                    ("node", '[{"version":"v25.0.0-alpha.1"},{"version":"v24.1.0"}]', "24.1.0"),
                    ("npm", '{"version":"2.0.1"}', "2.0.1"),
                    ("pypi", '{"info":{"version":"2.0.1"}}', "2.0.1")]
        for kind, raw, latest in fixtures:
            spec = {"name": "test", "command": ["test", "--version"], "package": "test", "kind": kind,
                    "source": "https://example.invalid", "release_notes": "https://example.invalid"}
            with patch.object(ss.shutil, "which", return_value="/bin/test"), \
                 patch.object(ss, "run", return_value="1.0.0"), \
                 patch.object(ss.importlib.metadata, "version", return_value="1.0.0"), \
                 patch.object(ss, "fetch", return_value=raw):
                self.assertEqual(ss.inspect_tool(spec)["latest"], latest)
        with patch.object(ss.importlib.metadata, "version", return_value="1.0.0"), \
             patch.object(ss, "fetch", return_value='{"info":{"version":"2.0.0rc1"}}'):
            self.assertEqual(ss.inspect_tool(spec)["status"], "unavailable")

    def test_python_allows_requires_python(self):
        cases = [(">=3.10", (3, 9, 6), False), (">=3.10", (3, 14, 5), True), (">=3.9", (3, 9, 6), True),
                 (">=3.7,!=3.8.*", (3, 8, 1), False), (">=3.7,!=3.8.*", (3, 9, 0), True),
                 ("<3.10", (3, 9, 6), True), ("<3.10", (3, 10, 0), False), ("~=3.9", (3, 12, 0), True),
                 ("~=3.9.1", (3, 10, 0), False), ("==3.*", (3, 11, 0), True), (None, (3, 9, 6), True),
                 ("", (3, 9, 6), True), (">=3.9; extra", (3, 9, 6), True)]
        for spec, py, ok in cases:
            self.assertEqual(ss.python_allows(spec, py), ok, (spec, py))

    def test_pypi_latest_for_running_python(self):
        # pip 26.1+ は Python 3.10+。3.9 では 26.0.1 までしか入らない（2026-12 の precheck 'pip:pip:21.2.4->26.3.1'）
        raw = json.dumps({"info": {"version": "26.3.1"}, "releases": {
            "26.0.1": [{"requires_python": ">=3.9", "yanked": False}],
            "26.1": [{"requires_python": ">=3.10", "yanked": False}],
            "26.3.1": [{"requires_python": ">=3.10", "yanked": False}],
            "26.2b1": [{"requires_python": ">=3.9", "yanked": False}],
            "26.0.2": [{"requires_python": ">=3.9", "yanked": True}]}})
        spec = {"name": "pip:pip", "package": "pip", "kind": "pypi",
                "source": "https://example.invalid", "release_notes": "https://example.invalid"}
        for py, expected in [((3, 9, 6), "26.0.1"), ((3, 14, 5), None)]:
            with patch.object(ss.importlib.metadata, "version", return_value="21.2.4"), \
                 patch.object(ss, "fetch", return_value=raw), \
                 patch.object(ss.sys, "version_info", py):
                r = ss.inspect_tool(spec)
            self.assertEqual(r["id"], "pip:pip:21.2.4->26.3.1")
            self.assertEqual(r.get("latest_for_this_python"), expected)

    def test_done_tool_version_skipped_but_new_release_eligible(self):
        old = {"id": "gh:1.0.0->2.0.0"}
        new = {"id": "gh:1.0.0->2.0.1"}
        state = {"completed": {old["id"]: {"evidence": "read"}}}
        self.assertEqual(ss.select([old, new], state), new)
        self.assertIsNone(ss.select([old], state))

    def test_selection_lock_is_nonblocking(self):
        with ss.locked(self.root):
            with self.assertRaises(BlockingIOError):
                with ss.locked(self.root):
                    self.fail("second selector acquired lock")

    def test_corrupt_state_never_forgets_completed_work(self):
        path = self.root / "handover.json"
        for text in ("{broken", "[]", '{"completed":[]}'):
            path.write_text(text)
            with self.assertRaises(ValueError):
                ss.inspect("handover", self.repo, self.root)


def card(cid, sig, name, label, extra="", owner="", stale=False):
    return ('<article class="kpi-card sig-%s" id="kpi-%s"><header class="kpi-card-head">'
            '<span class="kpi-sig sig-%s">%s<small>（理由）</small></span><h3>%s</h3></header>'
            '<div class="kpi-hero"><span class="kpi-big">12<!-- -->件</span></div>'
            '<p class="kpi-value-label">直近7日</p>%s%s'
            '<dl class="kpi-facts"><div><dt>目標</dt><dd>5件以下</dd></div>'
            '<div><dt>鮮度</dt><dd%s>2026/12/22 09:00</dd></div></dl>'
            '<details class="kpi-def"><summary>定義とデータ元</summary><p>数え方の説明</p>'
            '<p class="meta">データ元: 表A</p></details><a class="kpi-more" href="/x">詳しい画面へ →</a></article>'
            ) % (sig, cid, sig, label, name, extra, owner, ' class="kpi-stale"' if stale else "")


KPI_HTML = "".join([
    card("a_red", "red", "赤のカード", "🔴 要判断",
         '<div class="kpi-meter"><span class="kpi-meter-text">達成度 <strong>40%</strong><span class="meta">（目標 5件）</span></span></div>', stale=True),
    card("b_wait", "red", "人待ちのカード", "🔴 要判断", owner='<a class="kpi-owner" href="/y">操作 1件 →</a>'),
    card("c_yel", "yellow", "黄のカード", "🟡 注意", '<p class="kpi-issue">⚠ あわせて見る条件: 失敗 2件</p>'),
    card("d_ok", "green", "緑のカード", "🟢 順調"),
    card("e_none", "none", "未接続のカード", "⚪ 未接続"),
    card("f_tbd", "none", "目標未定のカード", "⚪ 目標未定"),
    card("red_streaks", "yellow", "続いている赤", "🟡 注意"),
])


def red_row(rid, title, stage, over=True):
    return ('<tr%s><td><a href="/kpi/red/%s"><strong>%s</strong></a></td><td>隊長</td><td>12/4</td>'
            '<td><strong>19<!-- -->日</strong>（3回） ⚠</td><td>止まっています</td><td>%s</td><td>12/26</td>'
            '<td><a href="https://example.invalid">#ops →</a></td></tr>') % (' class="red-over"' if over else "", rid, title, stage)


RED_HTML = ('<section>最後に集めた時刻 <!-- -->12/22 09:00</section><div><table class="prop-event-table"><thead><tr><th>信号</th></tr></thead><tbody>'
            + red_row("r1", "信号1", "🔴 ラス隊長が対応中")
            + red_row("r2", "信号2", "🙏 松野さんの判断待ち")
            + red_row("r3", "信号3", "🟡 黄に下げた", over=False)
            + '</tbody></table></div><details><table class="prop-event-table"><tbody>'
            + red_row("r9", "解消した信号", "✅ 解消") + '</tbody></table></details>')


class KpiSeriesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def items(self):
        cards = ss.parse_kpi_cards(KPI_HTML)
        reds, collected = ss.parse_red_streaks(RED_HTML)
        return ss.kpi_items(cards, reds, collected, "https://dash.invalid")

    def test_parse_card_fields(self):
        cards = {c["card_id"]: c for c in ss.parse_kpi_cards(KPI_HTML)}
        a = cards["a_red"]
        self.assertEqual(a["name"], "赤のカード")
        self.assertEqual(a["value"], "12件")
        self.assertEqual(a["target"], "5件以下")
        self.assertEqual(a["updated"], "2026/12/22 09:00")
        self.assertTrue(a["stale"])
        self.assertEqual(a["definition"], "数え方の説明")
        self.assertEqual(a["source"], "データ元: 表A")
        self.assertIn("40%", a["goal"])
        self.assertEqual(cards["b_wait"]["owner_wait"], "操作 1件 →")
        self.assertIn("失敗 2件", cards["c_yel"]["issue"])

    def test_parse_card_with_extra_attributes_and_classes(self):
        # 12/31 PR #1657 で data-kpi-fold が付き、0枚になった。属性の順番・追加と class の追加によらず読む（アイテム589）
        old = '<article class="kpi-card sig-red" id="kpi-a_red">'
        self.assertIn(old, KPI_HTML)
        want = ss.parse_kpi_cards(KPI_HTML)
        for new in ('<article class="kpi-card sig-red" id="kpi-a_red" data-kpi-fold="true">',
                    '<article class="kpi-card sig-red is-open" id="kpi-a_red" data-kpi-fold>',
                    '<article data-id="kpi-zzz" id="kpi-a_red" class="is-new kpi-card wide sig-red">'):
            self.assertEqual(ss.parse_kpi_cards(KPI_HTML.replace(old, new)), want, new)
        for other in ('<article class="note sig-red" id="kpi-x">x</article>', '<article class="kpi-card" id="kpi-x">x</article>',
                      '<article class="kpi-card sig-red">x</article>'):
            self.assertEqual(ss.parse_kpi_cards(other), [], other)

    def test_card_label_with_nested_word_span(self):
        # #1657 で印の言葉が kpi-sig の中の span に入った。未接続の判定に使うので中まで読む
        page = card("n", "none", "未接続", '⚪ <span class="kpi-sig-word">未接続</span>').replace("<small>（理由）</small>", "")
        self.assertEqual(ss.parse_kpi_cards(page)[0]["label"], "⚪ 未接続")

    def test_red_table_with_roles_and_phone_labels(self):
        # 12/28 から行に role、マスにスマホ用の項目名（kr-label）が付いた。0件にせず、項目名は値に混ぜない
        label = '<span class="kr-label" aria-hidden="true">%s</span>'
        page = (RED_HTML.replace("<tbody>", '<tbody role="rowgroup">').replace("<tr", '<tr role="row"')
                .replace('<table class="prop-event-table">', '<table role="table" class="prop-event-table kpi-red-table">')
                .replace("<td>隊長", '<td role="cell" class="kr-captain">' + label % "担当" + "隊長")
                .replace("<td>12/4", '<td role="cell" class="kr-first">' + label % "初めて赤" + "12/4")
                .replace("<td>12/26", '<td role="cell" class="kr-next">' + label % "次に見る日" + "12/26"))
        self.assertIn('<tr role="row" class="red-over">', page)
        self.assertEqual(ss.parse_red_streaks(page), ss.parse_red_streaks(RED_HTML))

    def test_unreadable_red_table_is_not_treated_as_no_red(self):
        def read(red):
            with patch.object(ss, "kpi_env", return_value={}), \
                 patch.object(ss, "fetch_kpi_pages", return_value=("", {"/kpi/all": KPI_HTML, "/kpi/red": red})):
                return ss.read_kpi()
        with self.assertRaisesRegex(ValueError, "kpi_reds_not_found"):
            read("<table class=\"other\"></table>")
        self.assertEqual(read('<p class="empty">今赤の信号はありません。</p>')[2], len(ss.parse_kpi_cards(KPI_HTML)))

    def test_red_streak_table_reads_open_rows_only(self):
        reds, collected = ss.parse_red_streaks(RED_HTML)
        self.assertEqual([r["red_id"] for r in reds], ["r1", "r2", "r3"])
        self.assertEqual(collected, "12/22 09:00")
        self.assertTrue(reds[1]["owner_wait"])
        self.assertTrue(reds[2]["lowered"])


    def test_red_collected_ignores_rsc_payload(self):
        # /kpi/red は <head> の RSC の JSON にも「最後に集めた時刻」がある。日時だけを拾う（アイテム589）
        rsc = ('<html><head><script>self.__next_f.push([1,"[\\"$\\",\\"span\\",null,{\\"children\\":'
               '[\\"最後に集めた時刻 \\",\\"12/22 19:53\\",\\"\\"]}]"])</script></head><body>')
        _, collected = ss.parse_red_streaks(rsc + RED_HTML + "</body></html>")
        self.assertEqual(collected, "12/22 09:00")

    def test_red_collected_none_when_no_time(self):
        _, collected = ss.parse_red_streaks('<section>最後に集めた時刻 <!-- -->—</section>')
        self.assertIsNone(collected)
    def test_order_red_streak_yellow_unconnected_and_skips_owner_wait(self):
        items, skipped = self.items()
        self.assertEqual([i["id"] for i in items], ["card:a_red", "red:r1", "card:c_yel", "red:r3", "card:e_none"])
        self.assertEqual({s["id"] for s in skipped}, {"card:b_wait", "red:r2"})
        self.assertEqual(items[0]["url"], "https://dash.invalid/kpi/all#kpi-a_red")
        self.assertEqual(items[0]["detail_url"], "https://dash.invalid/x")
        for key in ("definition", "value", "target", "updated"):
            self.assertTrue(items[0][key], key)

    def test_read_kpi_reads_cards_from_kpi_all_not_board(self):
        # 12/23 PR #1315 で /kpi はボード、カードは /kpi/all へ移った。ボードを読むと0枚で止まる（アイテム589）
        self.assertEqual(ss.KPI_PAGES, ("/kpi/all", "/kpi/red"))
        board = '<main><section class="board">ボード</section></main>'
        pages = {"/kpi": board, "/kpi/all": KPI_HTML, "/kpi/red": RED_HTML}
        fetched = {p: pages[p] for p in ss.KPI_PAGES}
        with patch.object(ss, "kpi_env", return_value={}), \
             patch.object(ss, "fetch_kpi_pages", return_value=("https://dash.invalid", fetched)):
            items, skipped, seen = ss.read_kpi()
        self.assertEqual(seen, len(ss.parse_kpi_cards(KPI_HTML)) + 3)
        self.assertEqual(items[0]["id"], "card:a_red")
        self.assertEqual(ss.parse_kpi_cards(board), [])

    def test_kpi_cards_page_is_where_dashboard_renders_cards(self):
        # カードの印（article.kpi-card と id="kpi-…"）は KPI_CARDS_PAGE の page.tsx にある。画面の引っ越しで食い違わないように
        app = Path(__file__).resolve().parents[2] / "apps" / "jarvis-dashboard" / "app"
        page = (app / ss.KPI_CARDS_PAGE.strip("/") / "page.tsx").read_text(encoding="utf-8")
        self.assertRegex(page, r'<article className=\{`kpi-card sig-\$\{c\.signal\}[^`]*`\} id=\{`kpi-\$\{c\.id\}`\}')
        red = (app / ss.KPI_RED_PAGE.strip("/") / "page.tsx").read_text(encoding="utf-8")
        self.assertIn(ss.KPI_NO_RED_TEXT, red)
        self.assertIn('className="kr-label"', red)
        self.assertIn('<details className="kpi-def">', page)
        self.assertIn('<a className="kpi-more"', page)
        self.assertNotIn("kpi-card sig-", (app / "kpi" / "page.tsx").read_text(encoding="utf-8"))

    def test_hold_seven_days_then_back_and_exclude(self):
        items, _ = self.items()
        now = datetime(2026, 12, 22, tzinfo=timezone.utc)
        ss.mark("kpi", self.root, "card:a_red", "Zaim の再ログインは本人", "waiting", now=now)
        state = ss.read_state(self.root / "kpi.json")
        eligible, held = ss.select_kpi(items, state, now=now + timedelta(days=6))
        self.assertEqual(eligible[0]["id"], "red:r1")
        self.assertEqual(held[0]["id"], "card:a_red")
        eligible, _ = ss.select_kpi(items, state, now=now + timedelta(days=7, seconds=1))
        self.assertEqual(eligible[0]["id"], "card:a_red")
        eligible, held = ss.select_kpi(items, state, exclude={"card:a_red"}, now=now + timedelta(days=8))
        self.assertEqual(eligible[0]["id"], "red:r1")
        ss.mark("kpi", self.root, "red:r1", "https://github.com/o/r/pull/1", "fixed", now=now)
        state = ss.read_state(self.root / "kpi.json")
        self.assertEqual(ss.select_kpi(items, state, now=now + timedelta(days=2))[0][0]["id"], "card:c_yel")
        self.assertEqual(ss.select_kpi(items, state, now=now + timedelta(days=4))[0][0]["id"], "red:r1")
        self.assertEqual(ss.select_kpi(items, state, now=now + timedelta(days=9))[0][0]["id"], "card:a_red")

    def test_mark_kpi_requires_result_and_clears_active(self):
        for bad in [("card:a", "ok", None), ("card:a", " ", "fixed"), ("bad id", "ok", "fixed")]:
            with self.assertRaises(ValueError):
                ss.mark("kpi", self.root, *bad)
        items, skipped = self.items()
        with patch.object(ss, "read_kpi", return_value=(items, skipped, 10)):
            r = ss.inspect("kpi", None, self.root, claim=True, window={"open": True})
        self.assertEqual(r["next"]["id"], "card:a_red")
        self.assertEqual(ss.read_state(self.root / "kpi.json")["active"]["id"], "card:a_red")
        with patch.object(ss, "read_kpi", side_effect=AssertionError("active なら読み直さない")):
            self.assertEqual(ss.inspect("kpi", None, self.root)["next"]["id"], "card:a_red")
        ss.mark("kpi", self.root, "card:a_red", "PR https://github.com/o/r/pull/2", "fixed")
        state = ss.read_state(self.root / "kpi.json")
        self.assertNotIn("active", state)
        self.assertEqual(state["completed"]["card:a_red"]["result"], "fixed")

    def run_main(self, argv):
        out = io.StringIO()
        with patch.dict(os.environ, {"SPARE_SERIES_DIR": str(self.root)}), redirect_stdout(out):
            code = ss.main(argv)
        return code, out.getvalue().strip().splitlines()[-1]

    def test_precheck_exit_codes_and_last_line(self):
        items, skipped = self.items()
        closed = {"open": False}
        with patch.object(ss, "read_kpi", return_value=(items, skipped, 10)), \
             patch.object(ss.spare_window, "status", return_value=closed):
            self.assertEqual(self.run_main(["precheck", "--series", "kpi"]), (1, "seen=10 new=5"))
            self.assertFalse((self.root / "kpi.json").exists())
        with patch.object(ss, "read_kpi", return_value=([], skipped, 10)), \
             patch.object(ss.spare_window, "status", return_value={"open": True}):
            self.assertEqual(self.run_main(["precheck", "--series", "kpi"]), (1, "seen=10 new=0"))
        with patch.object(ss, "read_kpi", side_effect=ValueError("kpi_redirected")), \
             patch.object(ss.spare_window, "status", return_value={"open": True}):
            self.assertEqual(self.run_main(["precheck", "--series", "kpi"]), (0, "seen=0 new=0 error=kpi_redirected"))
        with patch.object(ss, "read_kpi", side_effect=RuntimeError("secret body")), \
             patch.object(ss.spare_window, "status", return_value={"open": True}):
            out = io.StringIO()
            with patch.dict(os.environ, {"SPARE_SERIES_DIR": str(self.root)}), redirect_stdout(out):
                self.assertEqual(ss.main(["precheck", "--series", "kpi"]), 0)
            self.assertNotIn("secret", out.getvalue())
            self.assertIn('"reason": "kpi_unreadable"', out.getvalue())
        with patch.object(ss, "read_kpi", side_effect=ValueError("kpi_redirected")), \
             patch.object(ss.spare_window, "status", return_value=closed):
            self.assertEqual(self.run_main(["precheck", "--series", "kpi"])[0], 1)
        with patch.object(ss, "read_kpi", return_value=(items, skipped, 10)), \
             patch.object(ss.spare_window, "status", return_value={"open": True}):
            self.assertEqual(self.run_main(["precheck", "--series", "kpi"]), (0, "seen=10 new=5"))
        self.assertEqual(self.run_main(["mark", "--series", "kpi", "--id", "card:a_red",
                                        "--evidence", "本人の操作待ち", "--result", "waiting"])[0], 0)

    def test_invalid_exclude_config_is_state_error(self):
        (self.root / "config.json").write_text('{"kpi_exclude": "card:a"}')
        with self.assertRaises(ValueError):
            ss.inspect("kpi", None, self.root)

    def test_auth_cookie_matches_supabase_ssr(self):
        small = ss.auth_cookie("ref", {"access_token": "a"})
        name, value = small.split("=", 1)
        self.assertEqual(name, "sb-ref-auth-token")
        raw = value[len("base64-"):]
        self.assertEqual(json.loads(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))), {"access_token": "a"})
        big = ss.auth_cookie("ref", {"access_token": "x" * 5000})
        parts = big.split("; ")
        self.assertEqual([p.split("=", 1)[0] for p in parts], ["sb-ref-auth-token.0", "sb-ref-auth-token.1", "sb-ref-auth-token.2"])
        self.assertTrue(all(len(p.split("=", 1)[1]) <= ss.COOKIE_CHUNK for p in parts))

    def test_env_file_and_env_precedence(self):
        env_file = self.root / "e.env"
        env_file.write_text('JARVIS_DASHBOARD_URL="https://d.invalid"\nexport JARVIS_SUPABASE_URL=https://s.invalid\n'
                            "JARVIS_DASHBOARD_LOGIN_EMAIL='bot@example.invalid'\nJARVIS_DASHBOARD_PASSWORD=file\n"
                            "JARVIS_SUPABASE_ANON_KEY=k\nOTHER=x\n")
        with patch.dict(os.environ, {"SPARE_KPI_ENV_FILE": str(env_file), "JARVIS_DASHBOARD_PASSWORD": "env"}, clear=True):
            env = ss.kpi_env()
        self.assertEqual(env["JARVIS_DASHBOARD_PASSWORD"], "env")
        self.assertEqual(env["JARVIS_DASHBOARD_URL"], "https://d.invalid")
        self.assertEqual(env["JARVIS_DASHBOARD_LOGIN_EMAIL"], "bot@example.invalid")
        self.assertNotIn("OTHER", env)
        with patch.dict(os.environ, {"SPARE_KPI_ENV_FILE": str(self.root / "none.env")}, clear=True):
            with self.assertRaises(ValueError):
                ss.kpi_env()

    def test_login_redirect_and_empty_page_fail_closed(self):
        env = {"JARVIS_DASHBOARD_URL": "https://d.invalid", "JARVIS_SUPABASE_URL": "https://ref.supabase.invalid",
               "JARVIS_DASHBOARD_LOGIN_EMAIL": "b", "JARVIS_DASHBOARD_PASSWORD": "p", "JARVIS_SUPABASE_ANON_KEY": "k"}
        calls = []

        def http(url, data=None, headers=None, limit=0):
            calls.append((url, headers))
            if "/auth/v1/token" in url:
                return url, '{"access_token": "t"}'
            return "https://d.invalid/login", "<html></html>"
        with patch.object(ss, "http", side_effect=http):
            with self.assertRaises(ValueError):
                ss.fetch_kpi_pages(env)
        self.assertTrue(calls[1][1]["Cookie"].startswith("sb-ref-auth-token="))
        self.assertEqual(calls[1][0], "https://d.invalid/kpi/all")  # 最初に取りに行くのはカードの画面（ボードの /kpi ではない）
        with patch.object(ss, "fetch_kpi_pages", return_value=("https://d.invalid", {"/kpi/all": "<html></html>", "/kpi/red": ""})), \
             patch.object(ss, "kpi_env", return_value=env):
            with self.assertRaises(ValueError):
                ss.read_kpi()


if __name__ == "__main__":
    unittest.main()
