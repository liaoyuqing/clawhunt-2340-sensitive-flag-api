"""GET / POST of sensitive flags: context, filters, manual creation, OpenAPI contract."""
from __future__ import annotations

from tests.conftest import EDITOR, SUPERVISOR


def test_list_returns_fragment_with_context(client, seed):
    pid, _flags, _ = seed(
        flags=[
            {
                "fragment_text": "13800001111",
                "flag_type": "personal_info",
                "context_before": "报名请联系嘉宾助理，电话",
                "context_after": "，工作日九点后拨打。",
            }
        ]
    )
    body = client.get(f"/api/ip/projects/{pid}/sensitive-flags").json()
    assert body["total"] == 1
    item = body["items"][0]
    assert item["fragment_text"] == "13800001111"
    assert item["context_before"].endswith("电话")
    assert item["context_after"].startswith("，")
    assert item["disposition"] == "pending"
    assert body["counts"] == {"pending": 1, "keep": 0, "remove": 0, "need_license": 0}


def test_list_filters_by_disposition_and_type(client, seed):
    pid, flags, _ = seed(
        flags=[
            {"fragment_text": "片段一", "flag_type": "personal_info"},
            {"fragment_text": "片段二", "flag_type": "third_party_brand"},
            {"fragment_text": "片段三", "flag_type": "personal_info"},
        ]
    )
    client.post(f"/api/ip/sensitive-flags/{flags[0]}/dispose", json={"disposition": "remove"}, headers=EDITOR)
    assert client.get(f"/api/ip/projects/{pid}/sensitive-flags", params={"disposition": "pending"}).json()["total"] == 2
    assert client.get(f"/api/ip/projects/{pid}/sensitive-flags", params={"disposition": "remove"}).json()["total"] == 1
    personal = client.get(f"/api/ip/projects/{pid}/sensitive-flags", params={"flag_type": "personal_info"}).json()
    assert personal["total"] == 2
    both = client.get(
        f"/api/ip/projects/{pid}/sensitive-flags", params={"flag_type": "personal_info", "disposition": "pending"}
    ).json()
    assert both["total"] == 1 and both["items"][0]["fragment_text"] == "片段三"


def test_list_rejects_unknown_filter_value(client, seed):
    pid, _flags, _ = seed()
    r = client.get(f"/api/ip/projects/{pid}/sensitive-flags", params={"disposition": "deleted"})
    assert r.status_code == 422


def test_manual_flag_creation_lands_in_pending(client, seed):
    pid, _flags, _ = seed()
    r = client.post(
        f"/api/ip/projects/{pid}/sensitive-flags",
        json={"fragment_text": "某会员企业的办公地址", "flag_type": "personal_info", "note": "编辑复核时发现漏标"},
        headers=EDITOR,
    )
    assert r.status_code == 201, r.text
    created = r.json()
    assert created["disposition"] == "pending"
    assert created["source"] == "manual"
    assert created["flag_type"] == "personal_info"
    assert client.get(f"/api/ip/projects/{pid}/sensitive-flags").json()["total"] == 1
    # creation is audited too
    logs = client.get(f"/api/ip/projects/{pid}/flag-audit-logs").json()
    assert logs["items"][0]["action"] == "flag_created" and logs["items"][0]["actor_id"] == "u-editor-01"
    # and a manual flag blocks readiness exactly like a detected one
    assert client.patch(f"/api/ip/projects/{pid}", json={"status": "ready"}, headers=EDITOR).status_code == 409


def test_manual_flag_validation(client, seed):
    pid, _flags, _ = seed()
    blank = client.post(f"/api/ip/projects/{pid}/sensitive-flags", json={"fragment_text": "   ", "flag_type": "other"}, headers=EDITOR)
    assert blank.status_code == 422
    bad_type = client.post(f"/api/ip/projects/{pid}/sensitive-flags", json={"fragment_text": "x", "flag_type": "rumor"}, headers=EDITOR)
    assert bad_type.status_code == 422


def test_manual_flag_requires_identity(client, seed):
    pid, _flags, _ = seed()
    r = client.post(f"/api/ip/projects/{pid}/sensitive-flags", json={"fragment_text": "x", "flag_type": "other"})
    assert r.status_code == 401


def test_openapi_documents_the_contract(client):
    spec = client.get("/openapi.json").json()
    paths = spec["paths"]
    assert set(paths["/api/ip/sensitive-flags/{flag_id}/dispose"]["post"]["responses"]) >= {"200", "403", "404", "409", "422"}
    patch = paths["/api/ip/projects/{project_id}"]["patch"]
    assert "409" in patch["responses"]
    assert "Unresolved" in patch["responses"]["409"]["description"]
    dispose_schema = spec["components"]["schemas"]["FlagDisposeRequest"]
    assert set(dispose_schema["properties"]) >= {"disposition", "note"}
    assert dispose_schema["properties"]["disposition"]["enum"] == ["keep", "remove", "need_license"]
    flag_out = spec["components"]["schemas"]["FlagOut"]["properties"]
    assert {"context_before", "context_after", "fragment_text", "disposition"} <= set(flag_out)
    not_ready = spec["components"]["schemas"]["NotReadyError"]["properties"]["detail"]
    assert "unresolved_count" in str(not_ready)
    readiness = spec["components"]["schemas"]["ReadinessOut"]["properties"]
    assert {"unresolved_count", "pending_count", "need_license_count", "ready"} <= set(readiness)
    params = paths["/api/ip/projects/{project_id}/sensitive-flags"]["get"]["parameters"]
    assert {"disposition", "flag_type"} <= {p["name"] for p in params}