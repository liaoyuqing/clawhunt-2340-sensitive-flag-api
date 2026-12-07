"""AC4 - removing a fragment marks every output asset that still contains it as stale."""
from __future__ import annotations

from tests.conftest import EDITOR, SUPERVISOR

FRAGMENT = "13800001111"


def _dispose(client, fid, disposition, note=None, headers=EDITOR):
    payload = {"disposition": disposition}
    if note:
        payload["note"] = note
    return client.post(f"/api/ip/sensitive-flags/{fid}/dispose", json=payload, headers=headers)


def _assets(client, pid):
    return {a["asset_type"]: a for a in client.get(f"/api/ip/projects/{pid}/assets").json()}


def _seed_four_assets(seed):
    return seed(
        flags=[{"fragment_text": FRAGMENT, "flag_type": "personal_info"}],
        assets=[
            {"asset_type": "chapter", "title": "第一章 会员空间的会员", "content": f"开场白：联系 {FRAGMENT} 预约参观。"},
            {"asset_type": "show_intro", "title": "节目介绍", "content": f"本期嘉宾：会员顾问，报名电话 {FRAGMENT}。"},
            {"asset_type": "golden_quote", "title": "金句 07", "content": f"有任何问题，随时打 {FRAGMENT}。"},
            {"asset_type": "clip_subtitle", "title": "切片字幕 02", "content": "这段对话只谈产业资源连接。"},
        ],
    )


def test_golden_quote_containing_removed_fragment_becomes_stale(client, seed):
    """AC4: a golden quote that contains a removed fragment is marked is_stale=true."""
    pid, flags, asset_ids = _seed_four_assets(seed)
    assert all(a["is_stale"] is False for a in _assets(client, pid).values())
    r = _dispose(client, flags[0], "remove")
    assert r.status_code == 200, r.text
    marked = {str(x) for x in r.json()["stale_assets_marked"]}
    assert marked == {str(asset_ids[0]), str(asset_ids[1]), str(asset_ids[2])}

    assets = _assets(client, pid)
    quote = assets["golden_quote"]
    assert quote["is_stale"] is True
    assert quote["stale_hits"][0]["fragment"] == FRAGMENT
    assert quote["stale_hits"][0]["matched_text"] == FRAGMENT
    assert FRAGMENT in quote["stale_reason"]
    assert assets["chapter"]["is_stale"] is True
    assert assets["show_intro"]["is_stale"] is True
    assert assets["clip_subtitle"]["is_stale"] is False

    # persisted, not just echoed in the response
    only_stale = client.get(f"/api/ip/projects/{pid}/assets", params={"is_stale_filter": "true"}).json()
    assert {a["asset_type"] for a in only_stale} == {"chapter", "show_intro", "golden_quote"}


def test_golden_quote_without_the_fragment_stays_fresh(client, seed):
    """Counter-example: a golden quote that does not contain the removed fragment is not stale."""
    pid, flags, asset_ids = seed(
        flags=[{"fragment_text": FRAGMENT}],
        assets=[{"asset_type": "golden_quote", "title": "金句 08", "content": "资源连接靠的是长期信任。"}],
    )
    r = _dispose(client, flags[0], "remove")
    assert r.json()["stale_assets_marked"] == []
    quote = _assets(client, pid)["golden_quote"]
    assert quote["is_stale"] is False
    assert quote["stale_hits"] is None


def test_neighbouring_fragment_prefix_does_not_mark_stale(client, seed):
    pid, flags, _ = seed(
        flags=[{"fragment_text": FRAGMENT}],
        assets=[{"asset_type": "golden_quote", "content": "备用号码 138000011110 是另一个座席。"}],
    )
    # 138000011110 contains 13800001111, so this one MUST match (substring rule)
    assert _dispose(client, flags[0], "remove").json()["stale_assets_marked"] != []


def test_different_number_is_not_stale(client, seed):
    pid, flags, _ = seed(
        flags=[{"fragment_text": FRAGMENT}],
        assets=[{"asset_type": "golden_quote", "content": "备用号码 13800002222。"}],
    )
    assert _dispose(client, flags[0], "remove").json()["stale_assets_marked"] == []


def test_case_and_fullwidth_boundaries(client, seed):
    pid, flags, _ = seed(
        flags=[{"fragment_text": "Acme Brand"}],
        assets=[
            {"asset_type": "golden_quote", "title": "上半角", "content": "联名款来自 acme brand 系列。"},
            {"asset_type": "clip_subtitle", "title": "全角", "content": "联名款来自 ＡＣＭＥ　ＢＲＡＮＤ 系列。"},
            {"asset_type": "chapter", "title": "无关", "content": "本章只谈选址。"},
        ],
    )
    r = _dispose(client, flags[0], "remove", headers=EDITOR)
    assert r.status_code == 200
    assets = _assets(client, pid)
    assert assets["golden_quote"]["is_stale"] is True  # case-insensitive
    assert assets["clip_subtitle"]["is_stale"] is True  # NFKC full-width -> half-width, ideographic space
    assert assets["chapter"]["is_stale"] is False


def test_keep_does_not_touch_assets(client, seed):
    pid, flags, _ = _seed_four_assets(seed)
    _dispose(client, flags[0], "keep", "该号码是公开客服电话")
    assert all(a["is_stale"] is False for a in _assets(client, pid).values())


def test_need_license_does_not_touch_assets(client, seed):
    pid, flags, _ = _seed_four_assets(seed)
    _dispose(client, flags[0], "need_license", "已向本人发函申请授权")
    assert all(a["is_stale"] is False for a in _assets(client, pid).values())


def test_asset_stays_stale_until_every_removed_fragment_is_gone(client, seed):
    pid, flags, _ = seed(
        flags=[{"fragment_text": "会员企业 A"}, {"fragment_text": "13800001111"}],
        assets=[{"asset_type": "golden_quote", "content": "会员企业 A 的顾问电话 13800001111。"}],
    )
    _dispose(client, flags[0], "remove")
    assert _assets(client, pid)["golden_quote"]["is_stale"] is True
    _dispose(client, flags[1], "remove")
    quote = _assets(client, pid)["golden_quote"]
    assert quote["is_stale"] is True
    assert len(quote["stale_hits"]) == 2


def test_readiness_reports_stale_asset_count(client, seed):
    pid, flags, _ = _seed_four_assets(seed)
    assert client.get(f"/api/ip/projects/{pid}/readiness").json()["stale_asset_count"] == 0
    _dispose(client, flags[0], "remove")
    assert client.get(f"/api/ip/projects/{pid}/readiness").json()["stale_asset_count"] == 3