"""HTTP walkthrough replay used to refresh evidence/api-demo.log.

Drives the acceptance criteria over real HTTP calls with FastAPI's TestClient (no listening
socket). It creates a throw-away schema inside the database named by TEST_DATABASE_URL, applies
alembic upgrade head there, then drops the schema again.
Expectations are asserted; the script exits non-zero if any of them fails.
"""
from __future__ import annotations

import json
import os
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app.config import Settings  # noqa: E402
from app.iam import StubIamPolicy, configure_policy  # noqa: E402
from app.main import create_app  # noqa: E402
from app.models import OutputAsset, Project, SensitiveFlag  # noqa: E402

TEST_URL = (os.environ.get("TEST_DATABASE_URL") or "").strip()
if not TEST_URL.startswith("postgresql+psycopg://"):
    print("TEST_DATABASE_URL must be a postgresql+psycopg:// URL; refusing to run")
    raise SystemExit(2)

SCHEMA = f"ip_demo_{uuid.uuid4().hex[:10]}"
LINES: list[str] = []
FAILURES: list[str] = []

ORG = uuid.UUID("6f1c2b1e-0000-4000-8000-00000000a001")
SITE = uuid.UUID("6f1c2b1e-0000-4000-8000-00000000a002")
PID = uuid.UUID("6f1c2b1e-0000-4000-8000-00000000b001")
EDITOR = {"X-Actor-Id": "u-editor-01", "X-Actor-Role": "content_editor"}
SUPERVISOR = {"X-Actor-Id": "u-sup-01", "X-Actor-Role": "supervisor"}


def emit(line: str = "") -> None:
    LINES.append(line)


def check(label: str, expected: int, response) -> None:
    ok = response.status_code == expected
    emit(f"  [{'PASS' if ok else 'FAIL'}] {label}: expected HTTP {expected}, got {response.status_code}")
    if not ok:
        FAILURES.append(label)
        emit("  " + response.text)


def show(method: str, path: str, body=None) -> None:
    suffix = f" {json.dumps(body, ensure_ascii=False)}" if body is not None else ""
    emit(f"{method} {path}{suffix}")


def schema_url(base: str, schema: str) -> str:
    sep = "&" if "?" in base else "?"
    return f"{base}{sep}options=-csearch_path%3D{schema}"


def seed(factory) -> dict:
    session = factory()
    session.add(Project(id=PID, org_id=ORG, site_id=SITE, created_by="u-seed",
                        title="会员空间播客第 12 期", status="draft"))
    flags = {}
    rows = [
        ("6f1c2b1e-0000-4000-8000-000000000001", "13800001111", "personal_info",
         "报名请联系嘉宾助理，电话", "，工作日九点后拨打。"),
        ("6f1c2b1e-0000-4000-8000-000000000002", "会员企业甲", "third_party_brand",
         "本期重点介绍", "的落地案例。"),
        ("6f1c2b1e-0000-4000-8000-000000000003", "Acme Brand", "third_party_brand",
         "联名礼物由 ", " 提供。"),
    ]
    for fid, frag, ftype, before, after in rows:
        session.add(SensitiveFlag(id=uuid.UUID(fid), org_id=ORG, site_id=SITE, created_by="u-detector",
                                  project_id=PID, fragment_text=frag, flag_type=ftype, source="auto",
                                  context_before=before, context_after=after))
        flags[frag] = fid
    assets = [
        ("6f1c2b1e-0000-4000-8000-000000000101", "chapter", "第一章 会员空间的会员",
         "开场白：想参观请拨 13800001111 预约。"),
        ("6f1c2b1e-0000-4000-8000-000000000102", "golden_quote", "金句 07",
         "联名礼物来自 acme brand，有问题随时打 13800001111。"),
        ("6f1c2b1e-0000-4000-8000-000000000103", "golden_quote", "金句 08",
         "产业资源连接靠的是长期信任。"),
        ("6f1c2b1e-0000-4000-8000-000000000104", "clip_subtitle", "切片字幕 02",
         "这段只谈选址与招商。"),
    ]
    for aid, atype, title, content in assets:
        session.add(OutputAsset(id=uuid.UUID(aid), org_id=ORG, site_id=SITE, created_by="u-editor-01",
                                project_id=PID, asset_type=atype, title=title, content=content))
    session.commit()
    session.close()
    return flags


def drive(client, pid: str, flags: dict) -> None:
    path = f"/api/ip/projects/{pid}/sensitive-flags?disposition=pending&flag_type=personal_info"
    show("GET", path)
    r = client.get(path, headers=EDITOR)
    emit(f"  -> HTTP {r.status_code}")
    emit("  " + r.text[:400])
    check("list pending personal_info flags", 200, r)
    item = r.json()["items"][0]
    emit(f"  item.fragment_text={item['fragment_text']} context_before={item['context_before']}"
         f" context_after={item['context_after']}")

    show("PATCH", f"/api/ip/projects/{pid}", {"status": "ready"})
    r = client.patch(f"/api/ip/projects/{pid}", json={"status": "ready"}, headers=EDITOR)
    emit(f"  -> HTTP {r.status_code}")
    emit("  " + json.dumps(r.json(), ensure_ascii=False))
    check("AC1 ready while flags are pending", 409, r)
    emit(f"  AC1 unresolved_count={r.json()['detail']['unresolved_count']}"
         f" pending_count={r.json()['detail']['pending_count']}")

    f1 = flags["13800001111"]
    show("POST", f"/api/ip/sensitive-flags/{f1}/dispose", {"disposition": "keep"})
    r = client.post(f"/api/ip/sensitive-flags/{f1}/dispose", json={"disposition": "keep"}, headers=EDITOR)
    emit(f"  -> HTTP {r.status_code}")
    emit("  " + json.dumps(r.json(), ensure_ascii=False)[:300])
    check("AC2 keep without note", 422, r)

    show("POST", f"/api/ip/sensitive-flags/{f1}/dispose", {"disposition": "keep", "note": "号码公开"})
    r = client.post(f"/api/ip/sensitive-flags/{f1}/dispose",
                    json={"disposition": "keep", "note": "号码公开"}, headers=EDITOR)
    emit(f"  -> HTTP {r.status_code}")
    emit("  " + json.dumps(r.json(), ensure_ascii=False)[:300])
    check("AC2 note boundary: 4 characters", 422, r)

    show("POST", f"/api/ip/sensitive-flags/{f1}/dispose", {"disposition": "need_license", "note": "已向本人申请"})
    r = client.post(f"/api/ip/sensitive-flags/{f1}/dispose",
                    json={"disposition": "need_license", "note": "已向本人申请"}, headers=EDITOR)
    emit(f"  -> HTTP {r.status_code}")
    emit(f"  disposition={r.json()['flag']['disposition']} version={r.json()['flag']['version']}")
    check("pending -> need_license", 200, r)

    show("POST", f"/api/ip/sensitive-flags/{f1}/dispose", {"disposition": "keep", "note": "授权函已归档"})
    r = client.post(f"/api/ip/sensitive-flags/{f1}/dispose",
                    json={"disposition": "keep", "note": "授权函已归档"}, headers=EDITOR)
    emit(f"  -> HTTP {r.status_code}")
    emit("  " + json.dumps(r.json(), ensure_ascii=False))
    check("AC3 content editor need_license -> keep", 403, r)
    detail = r.json()["detail"]
    emit(f"  AC3 detail.code={detail['code']} required_role={detail['required_role']}")

    show("POST", f"/api/ip/sensitive-flags/{f1}/dispose", {"disposition": "remove"})
    r = client.post(f"/api/ip/sensitive-flags/{f1}/dispose", json={"disposition": "remove"}, headers=SUPERVISOR)
    emit(f"  -> HTTP {r.status_code}")
    emit("  " + json.dumps(r.json(), ensure_ascii=False))
    check("need_license -> remove is not an allowed edge", 409, r)

    show("POST", f"/api/ip/sensitive-flags/{f1}/dispose", {"disposition": "keep", "note": "授权函已归档"})
    r = client.post(f"/api/ip/sensitive-flags/{f1}/dispose",
                    json={"disposition": "keep", "note": "授权函已归档"}, headers=SUPERVISOR)
    emit(f"  -> HTTP {r.status_code}")
    emit(f"  disposition={r.json()['flag']['disposition']} disposed_by={r.json()['flag']['disposed_by']}")
    check("AC3 supervisor need_license -> keep", 200, r)

    f3 = flags["Acme Brand"]
    show("POST", f"/api/ip/sensitive-flags/{f3}/dispose", {"disposition": "remove"})
    r = client.post(f"/api/ip/sensitive-flags/{f3}/dispose", json={"disposition": "remove"}, headers=EDITOR)
    emit(f"  -> HTTP {r.status_code}")
    emit(f"  stale_assets_marked={r.json()['stale_assets_marked']}")
    check("AC4 dispose 'Acme Brand' as remove", 200, r)

    show("GET", f"/api/ip/projects/{pid}/assets")
    r = client.get(f"/api/ip/projects/{pid}/assets", headers=EDITOR)
    emit(f"  -> HTTP {r.status_code}")
    check("list output assets", 200, r)
    hit = fresh = 0
    for asset in sorted(r.json(), key=lambda a: a["title"]):
        emit(f"  asset {asset['asset_type']:<13} {asset['title']} is_stale={asset['is_stale']}"
             f" stale_reason={asset['stale_reason']}")
        if asset["asset_type"] == "golden_quote":
            if asset["is_stale"] and "Acme Brand" in (asset["stale_reason"] or ""):
                hit += 1
            elif not asset["is_stale"]:
                fresh += 1
    emit(f"  golden quotes: hit={hit} fresh={fresh}")
    for label, ok in (
        ("AC4 golden quote containing the removed fragment -> is_stale=true", hit == 1),
        ("AC4 golden quote without the fragment -> is_stale=false", fresh == 1),
    ):
        emit(f"  [{'PASS' if ok else 'FAIL'}] {label}")
        if not ok:
            FAILURES.append(label)

    show("GET", f"/api/ip/projects/{pid}/flag-audit-logs")
    r = client.get(f"/api/ip/projects/{pid}/flag-audit-logs", headers=EDITOR)
    emit(f"  -> HTTP {r.status_code}")
    check("audit trail", 200, r)
    rows = r.json()["items"]
    for row in rows:
        emit(f"  audit {row['actor_id']}/{row['actor_role']} {row['status_before']}->{row['status_after']}"
             f" at {row['occurred_at']} note={row['note']}")
    ok = len(rows) == 3
    emit(f"  [{'PASS' if ok else 'FAIL'}] audit rows for the three accepted disposals: expected 3, got {len(rows)}")
    if not ok:
        FAILURES.append("audit row count")

    show("PATCH", f"/api/ip/projects/{pid}", {"status": "ready"})
    r = client.patch(f"/api/ip/projects/{pid}", json={"status": "ready"}, headers=EDITOR)
    emit(f"  -> HTTP {r.status_code}")
    emit("  " + json.dumps(r.json(), ensure_ascii=False))
    check("AC1 still blocked by the last pending flag", 409, r)

    f2 = flags["会员企业甲"]
    show("POST", f"/api/ip/sensitive-flags/{f2}/dispose", {"disposition": "keep", "note": "该企业已同意署名"})
    r = client.post(f"/api/ip/sensitive-flags/{f2}/dispose",
                    json={"disposition": "keep", "note": "该企业已同意署名"}, headers=EDITOR)
    emit(f"  -> HTTP {r.status_code}")
    check("dispose last pending flag as keep", 200, r)

    show("PATCH", f"/api/ip/projects/{pid}", {"status": "ready"})
    r = client.patch(f"/api/ip/projects/{pid}", json={"status": "ready"}, headers=EDITOR)
    emit(f"  -> HTTP {r.status_code}")
    emit(f"  status={r.json()['status']} ready_at={r.json()['ready_at']}")
    check("AC1 ready after every flag is disposed", 200, r)


def main() -> int:
    admin = create_engine(TEST_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f"CREATE SCHEMA {SCHEMA}"))
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "alembic"))
    old = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = schema_url(TEST_URL, SCHEMA)
    try:
        command.upgrade(cfg, "head")
    finally:
        if old is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = old
    engine = create_engine(schema_url(TEST_URL, SCHEMA))
    flags = seed(sessionmaker(bind=engine, expire_on_commit=False))

    configure_policy(StubIamPolicy(()))
    settings = Settings(database_url=schema_url(TEST_URL, SCHEMA), iam_mode="stub", release_gate_blocking="both")
    app = create_app(settings)
    with TestClient(app) as client:
        drive(client, str(PID), flags)

    engine.dispose()
    with admin.connect() as conn:
        conn.execute(text(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE"))
    admin.dispose()

    emit("RESULT: " + ("ALL EXPECTATIONS PASSED" if not FAILURES else f"{len(FAILURES)} FAILED"))
    out = ROOT / "evidence" / "api-demo.log"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(LINES) + "\n", encoding="utf-8")
    print("\n".join(LINES[-4:]))
    return 0 if not FAILURES else 1


if __name__ == "__main__":
    raise SystemExit(main())
