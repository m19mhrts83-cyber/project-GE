"""中日ホームの読み取りと試行の集計のテスト（ネットなし。fetch を差し替える）。物件は架空。"""
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("ppw_chh", ROOT / "scripts/precheck_property_watch.py")
ppw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ppw)

LEDGER = """version: 1
updated: 2026-12-19
sites:
  - id: chunichi_home
    name: 架空ホーム
    url: https://example.invalid/sale/result
    detail_url: https://example.invalid/sale/detail/
    key_prefix: chh
    status: trial
    added_on: 2026-12-19
    trial_until: 2027-01-02
    trial_yield_min: 13
    trial_min_reads: 3
"""

LIST_URL = "https://example.invalid/sale/result?limit=90&page="
DETAIL = "https://example.invalid/sale/detail/"


def row(pid, kind, price="1,000"):
    return (f'<div class="result-item"><a href="/sale/detail/{pid}" class="img"></a>'
            f'<div class="crui_name">{kind}</div><dl class="kakaku"><dt class="title">価格</dt>'
            f'<dd class="value" title=""><span class="num">{price}</span><span class="unit">万円</span></dd></dl></div>')


def page(total, rows):
    return ('<div class="bk-count"><span class="noBundle"><span class="text-target">該当物件数</span>'
            f'<span class="count">{total}</span><span class="text-count">件</span></span></div>'
            + "".join(rows)).encode("utf-8")


def detail(kind="その他(収益)", full="14.0%", cur="-", upd="2026/12/01"):
    return (f"<table><tr><th>価格</th><td>1,000万円</td></tr><tr><th>物件種別</th><td>{kind}</td></tr>"
            f"<tr><th>現況利回り</th><td>{cur}</td></tr><tr><th>満室時利回り</th><td>{full}</td></tr>"
            f"<tr><th>情報更新日</th><td>{upd}</td></tr></table>").encode("utf-8")


@pytest.fixture
def env(tmp_path, monkeypatch):
    sites = tmp_path / "sites.yaml"
    sites.write_text(LEDGER, encoding="utf-8")
    pages = {
        LIST_URL + "1": page(3, [row("900001-1", "その他(収益)"), row("900001-2", "土地")]),
        LIST_URL + "2": page(3, [row("900001-3", "アパート", "2,000")]),
        DETAIL + "900001-1": detail(full="9.5%"),
        DETAIL + "900001-3": detail(kind="アパート", full="12.0%", cur="10.0%"),
    }
    calls = []

    def fake_fetch(url, headers=None):
        calls.append(url)
        if url not in pages:
            raise OSError("no net")
        return pages[url]

    monkeypatch.setattr(ppw, "fetch", fake_fetch)
    return {"sites": sites, "seen": tmp_path / "seen.json", "pages": pages, "calls": calls}


def run(env, today, write=True):
    return ppw.run(str(env["seen"]), str(env["sites"]), write=write, today=today)


def rec(env):
    return json.loads(env["seen"].read_text(encoding="utf-8"))


def test_list_and_detail_parse():
    total, rows = ppw.parse_chunichi_list(page(2, [row("900001-1", "一戸建て", "1億2,000")]).decode())
    assert total == 2 and rows == [{"id": "900001-1", "kind": "一戸建て", "price_man": 12000}]
    d = ppw.parse_chunichi_detail(detail(full="13.2%", cur="11%", upd="2026/1/5").decode())
    assert d == {"kind": "その他(収益)", "yield_full": 13.2, "yield_current": 11.0, "updated_on": "2026-01-05"}
    assert ppw.is_revenue("その他") and ppw.is_revenue("マンション一棟")
    assert not ppw.is_revenue("土地") and not ppw.is_revenue("中古一戸建て")


def test_first_run_is_baseline_with_paging(env):
    line, code = run(env, "2026-12-19")
    assert line.startswith("seen=2 new=0 price_changed=0")
    assert "trial=chunichi_home:listed=3,revenue=2,new=0,ge13=0" in line
    assert code == 1
    r = rec(env)
    assert r["trials"]["chunichi_home"]["baseline_keys"] == ["chh:900001-1", "chh:900001-3"]
    assert "chh:900001-2" not in r["items"]  # 土地は数えるだけ
    it = r["items"]["chh:900001-3"]
    assert it["yield_full"] == 12.0 and it["yield_current"] == 10.0
    assert it["kind"] == "アパート" and it["updated_on"] == "2026-12-01"
    assert LIST_URL + "2" in env["calls"]


def test_detail_only_for_new_or_price_change(env):
    run(env, "2026-12-19")
    env["calls"].clear()
    env["pages"][LIST_URL + "2"] = page(4, [row("900001-3", "アパート", "1,800"), row("900001-4", "ビル")])
    env["pages"][DETAIL + "900001-4"] = detail(kind="ビル", full="13.5%")
    line, code = run(env, "2026-12-20")
    details = [u for u in env["calls"] if "/detail/" in u]
    assert sorted(details) == [DETAIL + "900001-3", DETAIL + "900001-4"]
    assert line.startswith("seen=3 new=1 price_changed=1")
    assert "new=1,ge13=1" in line
    assert code == 0


def test_failure_vs_zero_hits(env):
    env["pages"][LIST_URL + "1"] = page(0, [])
    line, code = run(env, "2026-12-19")
    assert "error=" not in line
    assert "trial=chunichi_home:listed=0,revenue=0" in line
    env["pages"][LIST_URL + "1"] = b"<html>maintenance</html>"
    line, code = run(env, "2026-12-20")
    assert "error=chunichi_home" in line and "trial=chunichi_home:error" in line
    assert code == 0
    runs = rec(env)["trials"]["chunichi_home"]["runs"]
    assert runs["2026-12-19"]["ok"] is True and runs["2026-12-20"] == {"ok": False}


def test_missing_yield_counts_no_material(env):
    env["pages"][DETAIL + "900001-1"] = detail(full="-")
    del env["pages"][DETAIL + "900001-3"]
    run(env, "2026-12-19")
    assert rec(env)["trials"]["chunichi_home"]["runs"]["2026-12-19"]["no_material"] == 2


def test_trial_not_read_after_until(env):
    line, _ = run(env, "2027-01-03", write=False)
    assert env["calls"] == [] and line.startswith("seen=0 new=0")


def report(env, today):
    return ppw.trial_report(str(env["seen"]), str(env["sites"]), "chunichi_home", today=today)


def test_trial_report_lines(env):
    lines, v = report(env, "2026-12-19")
    assert v == "保留"  # 記録なし
    run(env, "2026-12-19")
    env["pages"][LIST_URL + "2"] = page(4, [row("900001-3", "アパート", "2,000"), row("900001-4", "ビル")])
    env["pages"][DETAIL + "900001-4"] = detail(kind="ビル", full="13.5%")
    run(env, "2026-12-20")
    lines, v = report(env, "2026-12-20")
    assert v == "途中: 保留（読めた回が3回未満）"
    env["pages"][LIST_URL + "1"] = b"broken"
    run(env, "2026-12-21")
    env["pages"][LIST_URL + "1"] = page(4, [row("900001-1", "その他(収益)"), row("900001-2", "土地"),
                                            row("900001-1", "その他(収益)")])
    run(env, "2026-12-22")
    lines, v = report(env, "2027-01-03")
    assert "読めた回=3 失敗回=1 新着=1 13%以上(満室想定)=1 うちほかの入口に無い=0 未確認=1 重複=1" in lines[1]
    assert v == "保留（基準通過のほかの入口の確認待ち）"
    ppw.set_other_source(str(env["seen"]), "chh:900001-4", "no")
    assert report(env, "2027-01-03")[1] == "継続（ほかの入口に無い基準通過あり）"
    ppw.set_other_source(str(env["seen"]), "chh:900001-4", "yes")
    assert report(env, "2027-01-03")[1] == "外す（基準通過0件）"


def test_cli_trial_report(env, capsys):
    run(env, "2026-12-19")
    assert ppw.main(["--seen", str(env["seen"]), "--sites", str(env["sites"]),
                     "--trial-report", "chunichi_home"]) == 0
    out = capsys.readouterr().out
    assert "読めた回=1" in out and "判定:" in out
