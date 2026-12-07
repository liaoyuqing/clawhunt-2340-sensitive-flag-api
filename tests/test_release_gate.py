"""AC1 - a project with pending flags cannot become ready (409 + unresolved count)."""
from __future__ import annotations

from tests.conftest import EDITOR, SUPERVISOR


def _gate(client, pid):
    return client.patch(f"/api/ip/projects/{pid}", json={"status": "ready"}, headers=EDITOR)


def test_ready_with_pending_flags_returns_409_with_count(client, seed):
    pid, _flags, _assets = seed(flags=[{"fragment_text": "手机号 13800000000"}, {"fragment_text": "会员企业 A 的注册地址"}])
    r = _gate(client, pid)
    assert r.status_code == 409, r.text
    body = r.json()["detail"]
    assert body["code"] == "project_not_ready"
    assert body["unresolved_count"] == 2
    assert body["pending_count"] == 2
    assert body["need_license_count"] == 0
    # the project really stayed in draft
    assert client.get(f"/api/ip/projects/{pid}").json()["status"] == "draft"


def test_need_license_also_blocks_ready(client, seed):
    pid, flags, _ = seed(flags=[{"fragment_text": "某品牌商标" * 1, "flag_type": "third_party_brand"}])
    client.post(f"/api/ip/sensitive-flags/{flags[0]}/dispose", json={"disposition": "need_license", "note": "已向品牌方申请授权"}, headers=EDITOR)
    r = _gate(client, pid)
    assert r.status_code == 409
    body = r.json()["detail"]
    assert body["unresolved_count"] == 1
    assert body["need_license_count"] == 1
    assert body["pending_count"] == 0


def test_ready_succeeds_after_every_flag_is_disposed(client, seed):
    pid, flags, _ = seed(flags=[{"fragment_text": "手机号 13800000000"}, {"fragment_text": "合作方顾问真实姓名"}])
    assert client.get(f"/api/ip/projects/{pid}/readiness").json()["unresolved_count"] == 2
    r1 = client.post(f"/api/ip/sensitive-flags/{flags[0]}/dispose", json={"disposition": "keep", "note": "该号码为公开客服电话"}, headers=EDITOR)
    assert r1.status_code == 200
    r2 = client.post(f"/api/ip/sensitive-flags/{flags[1]}/dispose", json={"disposition": "remove"}, headers=EDITOR)
    assert r2.status_code == 200
    ready = client.get(f"/api/ip/projects/{pid}/readiness").json()
    assert ready == {**ready, "ready": True, "unresolved_count": 0, "pending_count": 0, "need_license_count": 0}
    r = _gate(client, pid)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "ready"
    assert r.json()["ready_at"] is not None


def test_draft_transition_is_never_blocked(client, seed):
    pid, _flags, _ = seed(flags=[{"fragment_text": "手机号 13800000000"}])
    r = client.patch(f"/api/ip/projects/{pid}", json={"status": "draft"}, headers=EDITOR)
    assert r.status_code == 200


def test_publish_is_gated_by_the_same_rule(client, seed):
    pid, _flags, _ = seed(flags=[{"fragment_text": "手机号 13800000000"}])
    r = client.patch(f"/api/ip/projects/{pid}", json={"status": "published"}, headers=EDITOR)
    assert r.status_code == 409
    assert r.json()["detail"]["unresolved_count"] == 1


def test_pending_only_mode_lets_need_license_pass(client, seed, db_engine, settings):
    """The gate policy is configurable: with RELEASE_GATE_BLOCKING=pending_only only pending blocks."""
    from fastapi.testclient import TestClient

    from app.main import create_app

    pid, flags, _ = seed(flags=[{"fragment_text": "某品牌 logo 画面", "flag_type": "third_party_brand"}])
    client.post(f"/api/ip/sensitive-flags/{flags[0]}/dispose", json={"disposition": "need_license", "note": "已向品牌方申请授权"}, headers=EDITOR)
    strict = create_app(settings)
    with TestClient(strict) as c:
        assert c.patch(f"/api/ip/projects/{pid}", json={"status": "ready"}, headers=EDITOR).status_code == 409
    lenient_settings = type(settings)(**{**settings.__dict__, "release_gate_blocking": "pending_only"})
    with TestClient(create_app(lenient_settings)) as c:
        assert c.patch(f"/api/ip/projects/{pid}", json={"status": "ready"}, headers=SUPERVISOR).status_code == 200


def test_unknown_project_returns_404(client):
    import uuid

    r = client.patch(f"/api/ip/projects/{uuid.uuid4()}", json={"status": "ready"}, headers=EDITOR)
    assert r.status_code == 404