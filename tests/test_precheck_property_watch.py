"""precheck_property_watch.py のテスト（ネットにつながない。fetch を差し替える）。物件は架空。"""
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("ppw", ROOT / "scripts/precheck_property_watch.py")
ppw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ppw)

LEDGER = """version: 1
updated: 2026-12-19
sites:
  - id: techpro
    name: 架空テクプロ
    url: https://example.invalid/tp.json
    prefectures: [愛知県, 岐阜県]
    key_prefix: tp
    access: [public_json]
    status: active
  - id: rita
    name: 架空リタ
    url: https://example.invalid/rita
    prefectures: [愛知県]
    key_prefix: rita
    access: [public_html, members_only]
    status: active
  - id: chunichi_home
    name: 架空候補
    url: https://example.invalid/chh
    key_prefix: chh
    status: candidate
"""

RITA_HTML = """<table><tr>
<td><div><a href="./s_r_101/index.html"><img></a></div></td>
<td><span>会員限定</span><a href="./s_r_102/index.html"><img></a></td>
<td><div><a href="./s_r_103/index.html"><img></a></div></td>
</tr><tr>
<td class="pad"><span class="shosai_yachin">1,200万円</span></td>
<td class="pad"><span class="shosai_yachin">900万円</span></td>
<td class="pad"><span class="shosai_yachin">1億2,000万円</span></td>
</tr></table>"""


def tp_json(price_a=500, price_b=800):
    return json.dumps([
        {"id": "a1", "pref": "愛知県", "price": price_a},
        {"id": "b2", "pref": "岐阜県", "price": price_b},
        {"id": "c3", "pref": "東京都", "price": 100},
    ]).encode("utf-8")


@pytest.fixture
def env(tmp_path, monkeypatch):
    sites = tmp_path / "sites.yaml"
    sites.write_text(LEDGER, encoding="utf-8")
    seen = tmp_path / "seen.json"
    calls = []
    pages = {"https://example.invalid/tp.json": tp_json(),
             "https://example.invalid/rita": RITA_HTML.encode("cp932")}

    def fake_fetch(url, headers=None):
        calls.append(url)
        if url not in pages:
            raise OSError("no net")
        return pages[url]

    monkeypatch.setattr(ppw, "fetch", fake_fetch)
    return {"sites": sites, "seen": seen, "calls": calls, "pages": pages}


def run(env, write=False, today="2026-12-19"):
    return ppw.run(str(env["seen"]), str(env["sites"]), write=write, today=today)


def test_parse_price_man():
    assert ppw.parse_price_man("4,300万円") == 4300
    assert ppw.parse_price_man("2億5,800万円") == 25800
    assert ppw.parse_price_man("3億円") == 30000
    assert ppw.parse_price_man(780) == 780
    assert ppw.parse_price_man("価格未定") is None


def test_simple_yaml_matches_real_ledger():
    text = (ROOT / "config/property_watch_sites.yaml").read_text(encoding="utf-8")
    d = ppw._parse_simple_yaml(text)
    ids = {s["id"]: s for s in d["sites"]}
    assert set(ids) == {"techpro", "rita", "chunichi_home"}
    assert ids["techpro"]["status"] == "active" and ids["rita"]["status"] == "active"
    assert ids["chunichi_home"]["status"] == "trial"
    assert ids["chunichi_home"]["trial_until"] == "2027-01-02"
    assert ids["techpro"]["prefectures"] == ["愛知県", "岐阜県", "三重県"]
    assert ids["rita"]["access"] == ["public_html", "members_only"]
    try:
        import yaml
    except ImportError:
        return
    assert ppw._norm(yaml.safe_load(text)) == ppw._norm(d)


def test_legacy_record_loads_and_migrates(env):
    env["seen"].write_text(json.dumps({"seen": ["tp:a1", "rita:s_r_999"], "note": "x",
                                       "last_run": "2026-12-18"}), encoding="utf-8")
    rec = ppw.load_record(env["seen"])
    assert rec["seen"] == ["tp:a1", "rita:s_r_999"]
    assert rec["note"] == "x" and rec["last_run"] == "2026-12-18"
    assert rec["items"]["tp:a1"]["first_seen"] is None
    assert rec["items"]["tp:a1"]["price_man"] is None
    assert ppw.load_seen(env["seen"]) == {"tp:a1", "rita:s_r_999"}
    # 一番古い形（list だけ）も読める
    env["seen"].write_text(json.dumps(["tp:a1"]), encoding="utf-8")
    assert set(ppw.load_record(env["seen"])["items"]) == {"tp:a1"}


def test_default_is_read_only(env):
    env["seen"].write_text(json.dumps({"seen": ["tp:a1"]}), encoding="utf-8")
    before = env["seen"].read_text(encoding="utf-8")
    line, code = run(env)
    assert env["seen"].read_text(encoding="utf-8") == before
    assert line.startswith("seen=4 new=3 ")
    assert code == 0


def test_write_migrates_and_fills_prices(env):
    env["seen"].write_text(json.dumps({"seen": ["tp:a1"], "note": "n", "last_run": "r"}), encoding="utf-8")
    line, _ = run(env, write=True)
    rec = json.loads(env["seen"].read_text(encoding="utf-8"))
    assert rec["seen"] == ["tp:a1"] and rec["note"] == "n" and rec["last_run"] == "r"
    it = rec["items"]["tp:a1"]
    assert it["first_seen"] is None and it["last_seen"] == "2026-12-19"
    assert it["price_man"] == 500
    assert it["price_history"] == [{"date": "2026-12-19", "price_man": 500}]
    assert rec["items"]["tp:b2"]["first_seen"] == "2026-12-19"
    assert "tp:c3" not in rec["items"]  # 県が外
    assert "rita:s_r_102" not in rec["items"]  # 会員限定
    assert rec["items"]["rita:s_r_101"]["price_man"] == 1200
    assert rec["items"]["rita:s_r_103"]["price_man"] == 12000
    assert "price_changed=0 recheck=0 no_price=0 dup=0" in line


def test_price_change_and_recheck(env):
    env["seen"].write_text(json.dumps({"seen": ["tp:a1", "tp:b2", "rita:s_r_101", "rita:s_r_103"]}),
                           encoding="utf-8")
    run(env, write=True, today="2026-12-18")
    ppw.set_decision(env["seen"], "tp:a1", "skip", "利回りが基準未満", "値下げで基準を超えたら")
    ppw.set_decision(env["seen"], "tp:b2", "skip", "立地", None)  # recheck_if なし
    env["pages"]["https://example.invalid/tp.json"] = tp_json(price_a=450, price_b=700)
    line, code = run(env, write=False)
    assert line.startswith("seen=4 new=0 price_changed=2 recheck=1 ")
    assert code == 0  # 再判定があるので起こす
    # 値上げは recheck に数えない
    env["pages"]["https://example.invalid/tp.json"] = tp_json(price_a=550, price_b=800)
    line, code = run(env, write=True)
    assert "price_changed=1 recheck=0" in line
    assert code == 1
    it = json.loads(env["seen"].read_text(encoding="utf-8"))["items"]["tp:a1"]
    assert [h["price_man"] for h in it["price_history"]] == [500, 550]
    assert it["decision"] == "skip" and it["recheck_if"]


def test_only_active_sites_are_fetched(env):
    run(env)
    assert env["calls"] == ["https://example.invalid/tp.json", "https://example.invalid/rita"]
    env["calls"].clear()
    env["sites"].write_text(LEDGER.replace("status: active\n  - id: rita", "status: removed\n  - id: rita"),
                            encoding="utf-8")
    line, _ = run(env)
    assert env["calls"] == ["https://example.invalid/rita"]
    assert line.startswith("seen=2 new=2 ")


def test_errors_and_missing_reader(env):
    env["sites"].write_text(LEDGER.replace("status: candidate", "status: active"), encoding="utf-8")
    del env["pages"]["https://example.invalid/rita"]
    line, code = run(env)
    assert line.startswith("seen=2 new=2 error=rita,chunichi_home price_changed=0")
    assert code == 0


def test_broken_ledger_is_error_not_empty(env):
    env["sites"].write_text("version: 1\n", encoding="utf-8")
    line, code = run(env)
    assert line.startswith("seen=0 new=0 error=sites_config")
    assert code == 0
    assert env["calls"] == []


def test_rita_price_misalignment_counts_no_price(env):
    env["pages"]["https://example.invalid/rita"] = RITA_HTML.replace(
        '<td class="pad"><span class="shosai_yachin">900万円</span></td>', "").encode("cp932")
    env["seen"].write_text(json.dumps({"seen": []}), encoding="utf-8")
    line, _ = run(env)
    assert "no_price=2" in line


def test_main_cli(env, capsys):
    code = ppw.main(["--seen", str(env["seen"]), "--sites", str(env["sites"])])
    out = capsys.readouterr().out.strip().splitlines()[-1]
    assert out.startswith("seen=4 new=4 ")
    assert code == 0
    assert not env["seen"].exists()
