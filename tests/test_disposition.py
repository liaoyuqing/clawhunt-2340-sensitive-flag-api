"""Disposition state machine, note rules, permissions and the audit trail."""
from __future__ import annotations

from tests.conftest import EDITOR, SUPERVISOR


def _dispose(client, fid, disposition, note=None, headers=EDITOR):
    payload = {"disposition": disposition}
    if note is not None:
        payload["note"] = note
    return client.post(f"/api/ip/sensitive-flags/{fid}/dispose", json=payload, headers=headers)


# --- state machine -------------------------------------------------------------------------


def test_pending_to_each_terminal_state(client, seed):
    pid, flags, _ = seed(flags=[{"fragment_text": "片段一"}, {"fragment_text": "片段二"}, {"fragment_text": "片段三"}])
    r_keep = _dispose(client, flags[0], "keep", "公开信息可以保留")
    r_remove = _dispose(client, flags[1], "remove")
    r_need = _dispose(client, flags[2], "need_license", "已向权利人发函申请")
    assert (r_keep.status_code, r_keep.json()["flag"]["disposition"], r_keep.json()["previous_disposition"]) == (200, "keep", "pending")
    assert (r_remove.status_code, r_remove.json()["flag"]["disposition"]) == (200, "remove")
    assert (r_need.status_code, r_need.json()["flag"]["disposition"]) == (200, "need_license")
    assert r_need.json()["flag"]["version"] == 2


def test_need_license_to_keep_is_supervisor_only(client, seed):
    """AC3: a content editor hits 403 on need_license -> keep, a supervisor succeeds."""
    pid, flags, _ = seed(flags=[{"fragment_text": "合作品牌商标画面", "flag_type": "third_party_brand"}])
    assert _dispose(client, flags[0], "need_license", "已向品牌方申请授权").status_code == 200

    r_editor = _dispose(client, flags[0], "keep", "授权已到手，编辑改状态", headers=EDITOR)
    assert r_editor.status_code == 403, r_editor.text
    assert r_editor.json()["detail"]["code"] == "supervisor_role_required"
    assert client.get(f"/api/ip/projects/{pid}/sensitive-flags").json()["items"][0]["disposition"] == "need_license"

    # the editor cannot sneak the same change in through another write path
    r_editor_no_note = _dispose(client, flags[0], "keep", headers=EDITOR)
    assert r_editor_no_note.status_code in (403, 422)
    assert client.get(f"/api/ip/projects/{pid}/sensitive-flags").json()["items"][0]["disposition"] == "need_license"

    r_sup = _dispose(client, flags[0], "keep", "授权函已归档，主管确认", headers=SUPERVISOR)
    assert r_sup.status_code == 200, r_sup.text
    assert r_sup.json()["flag"]["disposition"] == "keep"
    assert r_sup.json()["flag"]["disposed_by"] == "u-sup-01"


def test_keep_and_remove_are_terminal(client, seed):
    pid, flags, _ = seed(flags=[{"fragment_text": "片段甲"}, {"fragment_text": "片段乙"}])
    _dispose(client, flags[0], "remove")
    _dispose(client, flags[1], "keep", "公开信息可以保留")
    r1 = _dispose(client, flags[0], "keep", "试图撤销删除决定", headers=SUPERVISOR)
    r2 = _dispose(client, flags[1], "remove", headers=SUPERVISOR)
    assert r1.status_code == 409 and r1.json()["detail"]["code"] == "invalid_disposition_transition"
    assert r2.status_code == 409


def test_pending_to_need_license_to_remove_is_rejected(client, seed):
    pid, flags, _ = seed(flags=[{"fragment_text": "片段丙"}])
    _dispose(client, flags[0], "need_license", "已向权利人发函申请")
    r = _dispose(client, flags[0], "remove", headers=SUPERVISOR)
    assert r.status_code == 409
    assert r.json()["detail"]["allowed"] == ["keep"]


def test_unknown_disposition_is_rejected(client, seed):
    pid, flags, _ = seed(flags=[{"fragment_text": "片段丁"}])
    r = _dispose(client, flags[0], "delete")
    assert r.status_code == 422


# --- note rule (AC2) -----------------------------------------------------------------------


def test_keep_without_note_returns_422(client, seed):
    """AC2: dispose as keep without a note -> 422."""
    pid, flags, _ = seed(flags=[{"fragment_text": "客服热线 400-000-0000"}])
    r = _dispose(client, flags[0], "keep")
    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    assert "note" in str(detail)
    assert client.get(f"/api/ip/projects/{pid}/sensitive-flags").json()["items"][0]["disposition"] == "pending"


def test_need_license_without_note_returns_422(client, seed):
    pid, flags, _ = seed(flags=[{"fragment_text": "未授权插图"}])
    assert _dispose(client, flags[0], "need_license").status_code == 422


def test_note_length_boundary_four_rejected_five_accepted(client, seed):
    pid, flags, _ = seed(flags=[{"fragment_text": "片段戊"}, {"fragment_text": "片段己"}])
    four = _dispose(client, flags[0], "keep", "号码公开")  # 4 characters
    assert four.status_code == 422, four.text
    assert "at least 5 characters" in str(four.json()["detail"])
    five = _dispose(client, flags[1], "keep", "号码已公开")  # exactly 5 characters
    assert five.status_code == 200, five.text


def test_note_whitespace_is_trimmed_before_counting(client, seed):
    pid, flags, _ = seed(flags=[{"fragment_text": "片段庚"}, {"fragment_text": "片段辛"}])
    padded = _dispose(client, flags[0], "keep", "  65  ")
    assert padded.status_code == 422
    assert _dispose(client, flags[1], "keep", "  号码已公开  ").status_code == 200  # 5 after strip


def test_remove_does_not_require_note(client, seed):
    pid, flags, _ = seed(flags=[{"fragment_text": "片段壬"}])
    assert _dispose(client, flags[0], "remove").status_code == 200


# --- permissions --------------------------------------------------------------------------


def test_missing_identity_returns_401(client, seed):
    pid, flags, _ = seed(flags=[{"fragment_text": "片段癸"}])
    r = client.post(f"/api/ip/sensitive-flags/{flags[0]}/dispose", json={"disposition": "remove"})
    assert r.status_code == 401


def test_unknown_role_returns_403(client, seed):
    pid, flags, _ = seed(flags=[{"fragment_text": "片段子"}])
    r = _dispose(client, flags[0], "remove", headers={"X-Actor-Id": "u-x", "X-Actor-Role": "guest"})
    assert r.status_code == 403


def test_unknown_flag_returns_404(client, seed):
    import uuid

    seed()
    r = _dispose(client, uuid.uuid4(), "remove")
    assert r.status_code == 404


# --- audit trail --------------------------------------------------------------------------


def test_every_disposal_writes_an_audit_log(client, seed):
    pid, flags, _ = seed(flags=[{"fragment_text": "合作品牌商标画面", "flag_type": "third_party_brand"}])
    first = _dispose(client, flags[0], "need_license", "已向品牌方申请授权")
    second = _dispose(client, flags[0], "keep", "授权函已归档，主管确认", headers=SUPERVISOR)
    assert first.json()["audit_log_id"] != second.json()["audit_log_id"]

    logs = client.get(f"/api/ip/projects/{pid}/flag-audit-logs", params={"flag_id": str(flags[0])}).json()
    assert logs["total"] == 2
    newest, oldest = logs["items"]
    assert (oldest["status_before"], oldest["status_after"]) == ("pending", "need_license")
    assert oldest["actor_id"] == "u-editor-01" and oldest["actor_role"] == "content_editor"
    assert (newest["status_before"], newest["status_after"]) == ("need_license", "keep")
    assert newest["actor_id"] == "u-sup-01" and newest["actor_role"] == "supervisor"
    assert newest["note"] == "授权函已归档，主管确认"
    assert newest["occurred_at"] >= oldest["occurred_at"]
    assert newest["action"] == "disposed"


def test_rejected_disposals_leave_no_audit_row(client, seed):
    pid, flags, _ = seed(flags=[{"fragment_text": "片段丑"}, {"fragment_text": "片段寅"}])
    _dispose(client, flags[0], "need_license", "已向权利人发函申请")
    _dispose(client, flags[0], "keep", headers=EDITOR)  # 403
    _dispose(client, flags[1], "keep")  # 422
    assert client.get(f"/api/ip/projects/{pid}/flag-audit-logs", params={"action": "disposed"}).json()["total"] == 1