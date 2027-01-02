"""値段の点を書く段（scripts/jarvis_re_property_price_points.py）の決まりを確かめる。値・題名は作り物。"""
import importlib.util
import pathlib

import pytest

SPEC = importlib.util.spec_from_file_location(
    "pp", pathlib.Path(__file__).resolve().parents[1] / "scripts" / "jarvis_re_property_price_points.py")
pp = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(pp)

P1, P2 = "11111111-0000-0000-0000-000000000001", "11111111-0000-0000-0000-000000000002"


def deal(i, at, price=1000, gid=None, title="テスト物件A 1,000万円", url=None, frm="業者A <a@example.com>", account="mail_admin"):
    sj = {"from": frm}
    if gid:
        sj["gmail_id"] = gid
    if url:
        sj["listing_url"] = url
    return {"id": f"d{i}", "title": title, "price_man": price, "first_seen_at": at, "source": account, "summary_json": sj,
            "property_fingerprint": None}


def run(deals, links, existing=(), props=((P1, "KB-0001"),), test=False):
    return pp.build_rows([{"property_id": p, "property_no": n} for p, n in props], links, {d["id"]: d for d in deals},
                         list(existing), "price-T", test)


def L(pid, *ids):
    return [{"property_id": pid, "deal_id": f"d{i}"} for i in ids]


def test_same_delivery_is_one_observation_with_all_sources():
    # 同じ gmail_id の写しと、10分以内の同じ題名・差出の写し（別の箱）は観測1回
    ds = [deal(1, "2026-12-01T00:00:00+00:00", gid="g1"), deal(2, "2026-12-01T00:00:00+00:00", gid="g1", account="mail_estate"),
          deal(3, "2026-12-01T00:05:00+00:00", gid="g2", account="mail_estate")]
    out = run(ds, L(P1, 1, 2, 3))
    assert out["stats"]["deliveries"] == 1 and len(out["rows"]) == 1
    r = out["rows"][0]
    assert [s["deal_id"] for s in r["sources"]] == ["d1", "d2", "d3"]
    assert r["obs_key"] == "mail:g1" and r["kind"] == "first" and r["point_only"] and r["researcher"] == "mail"


def test_other_delivery_keeps_its_own_time_and_price():
    ds = [deal(1, "2026-12-01T00:00:00+00:00", price=1000, gid="g1"), deal(2, "2026-12-20T00:00:00+00:00", price=900, gid="g9")]
    rows = run(ds, L(P1, 1, 2))["rows"]
    assert [(r["observed_at"], r["asking_price_jpy"]) for r in rows] == [
        ("2026-12-01T00:00:00+00:00", 10000000), ("2026-12-20T00:00:00+00:00", 9000000)]
    assert [r["kind"] for r in rows] == ["first", "recheck"]


def test_copy_with_other_price_is_not_the_same_delivery():
    ds = [deal(1, "2026-12-01T00:00:00+00:00", price=1000), deal(2, "2026-12-01T00:03:00+00:00", price=950)]
    assert len(run(ds, L(P1, 1, 2))["rows"]) == 2


def test_confirmed_only_when_listing_number_matches_exactly():
    u1 = "https://www.homes.co.jp/bukkendetail/index/123456/"
    ds = [deal(1, "2026-11-01T00:00:00+00:00", gid="g1", url=u1),
          deal(2, "2026-12-01T00:00:00+00:00", gid="g2", price=900, url=u1 + "?from=mail"),           # 同じ番号 → 確かめ済み
          deal(3, "2026-12-05T00:00:00+00:00", gid="g3", url="https://www.homes.co.jp/bukkendetail/index/1234567/"),  # 番号が違う
          deal(4, "2026-12-09T00:00:00+00:00", gid="g4")]                                                # 番号が無い
    rows = run(ds, L(P1, 1, 2, 3, 4))["rows"]
    assert [(r["listing_key"], r["listing_confirmed"]) for r in rows] == [
        ("homes:123456", False), ("homes:123456", True), ("homes:1234567", False), (None, False)]


def test_price_and_candidate_key_never_confirm():
    # 神大家の地域・No.・題名と値段が同じでも、掲載の番号が無ければ確かめ済みにしない
    t = "【神大家】物件紹介メール (テスト地域1 No.10) テストの戸建 500万円"
    ds = [deal(1, "2026-11-01T00:00:00+00:00", price=500, gid="g1", title=t), deal(2, "2026-11-03T00:00:00+00:00", price=500, gid="g2", title=t)]
    rows = run(ds, L(P1, 1, 2))["rows"]
    assert all(not r["listing_confirmed"] and r["listing_key"] is None for r in rows)
    assert rows[0]["candidate_key"] == rows[1]["candidate_key"] and rows[0]["candidate_key"].startswith("kd:")


def test_related_pair_in_two_properties_is_never_chained():
    # 「関係あり」の2つの物件（341・368 の型）は、同じ掲載の番号でも物件をまたいでつながない
    u = "https://www.kenbiya.com/pp1/s/tokyo/re_abc123/"
    ds = [deal(1, "2026-11-20T00:00:00+00:00", gid="g1", url=u), deal(2, "2026-12-20T00:00:00+00:00", gid="g2", price=930, url=u)]
    rows = run(ds, L(P1, 1) + L(P2, 2), props=((P1, "KD-0001"), (P2, "KD-0002")))["rows"]
    assert [(r["property_id"], r["listing_confirmed"], r["kind"]) for r in rows] == [(P1, False, "first"), (P2, False, "first")]


def test_confirmed_against_existing_point():
    u = "https://www.rakumachi.jp/syuuekibukken/area/prefecture/dimAll/?base_property_id=998877"
    ex = [{"obs_id": 5, "property_id": P1, "obs_key": "mail:g0", "observed_at": "2026-10-01T00:00:00+00:00", "listing_key": "rakumachi:998877",
           "sources": [{"gmail_id": "g0", "account": "mail_admin", "deal_id": "d0"}], "is_test": False}]
    rows = run([deal(1, "2026-11-01T00:00:00+00:00", gid="g1", url=u)], L(P1, 1), existing=ex)["rows"]
    assert rows[0]["listing_key"] == "rakumachi:998877" and rows[0]["listing_confirmed"] and rows[0]["kind"] == "recheck"


def test_late_copy_supersedes_with_all_sources_and_rerun_writes_nothing():
    ds = [deal(1, "2026-12-01T00:00:00+00:00", gid="g1"), deal(2, "2026-12-01T00:00:00+00:00", gid="g1", account="mail_estate")]
    ex = [{"obs_id": 7, "property_id": P1, "obs_key": "mail:g1", "observed_at": "2026-12-01T00:00:00+00:00", "researcher": "mail",
           "kind": "first", "point_only": True, "listing_state": "listed", "price_basis": "asking", "asking_price_jpy": 10000000,
           "listing_key": None, "listing_confirmed": False, "candidate_key": None, "unknown_reasons": {}, "is_test": False,
           "sources": [{"gmail_id": "g1", "account": "mail_admin", "deal_id": "d1"}]}]
    out = run(ds, L(P1, 1, 2), existing=ex)
    assert out["stats"]["late_copy"] == 1
    r = out["rows"][0]
    assert r["obs_key"] == "mail:g1:v2" and r["supersedes_obs_id"] == 7 and len(r["sources"]) == 2 and r["point_only"]
    ex2 = ex + [{**r, "obs_id": 8}]
    ex2 = [e for e in ex2 if e["obs_id"] == 8]          # 置き換えられた行は view に出ない
    assert run(ds, L(P1, 1, 2), existing=ex2)["rows"] == []


def test_ended_and_missing_price():
    ds = [deal(1, "2026-12-01T00:00:00+00:00", gid="g1", title="＊受付終了＊テスト物件A", price=None)]
    r = run(ds, L(P1, 1))["rows"][0]
    assert r["listing_state"] == "ended" and r["asking_price_jpy"] is None and "asking_price_jpy" in r["unknown_reasons"]


def test_test_mode_marks_rows_and_keys():
    r = run([deal(1, "2026-12-01T00:00:00+00:00", gid="g1")], L(P1, 1), test=True)["rows"][0]
    assert r["is_test"] is True and r["obs_key"] == "test:price-T:mail:g1" and r["write_batch"] == "price-T"


def test_two_listing_numbers_in_one_row_are_not_decided():
    d = deal(1, "2026-12-01T00:00:00+00:00", gid="g1", url="https://www.homes.co.jp/bukkendetail/index/111111/")
    d["summary_json"]["inquiry_url"] = "https://www.athome.co.jp/kodate/6000001234/"
    assert run([d], L(P1, 1))["rows"][0]["listing_key"] is None


@pytest.mark.parametrize("key,ok", [("homes:123", True), ("kenbiya:re_ab_1", True), ("kd:x|1|y", False), ("suumo:1-2", False)])
def test_listing_key_shape_matches_table_rule(key, ok):
    assert bool(pp.LISTING_KEY_RE.match(key)) is ok


def test_apply_needs_batch_and_mode(monkeypatch):
    monkeypatch.setattr(pp.sys, "argv", ["x", "--apply"])
    with pytest.raises(SystemExit):
        pp.main()
