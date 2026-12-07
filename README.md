# IP 敏感标记处置接口（S5-IP-025 / problem 2340）

会员空间平台「个人 IP 内容助手」模块的标红处置后端：敏感标记的列表 / 手工新增 / 处置状态机、
产出物 `is_stale` 哨兵、项目发布就绪门槛、处置审计日志。技术栈 Python 3.11+ / FastAPI /
SQLAlchemy 2 / Alembic / PostgreSQL 16（psycopg v3）。

## 1. 依赖与运行环境

| 项 | 要求 |
| --- | --- |
| Python | 3.11+（开发与实测环境 3.11.9） |
| 数据库 | PostgreSQL 16，必须使用 `postgresql+psycopg://`（psycopg v3；若写 `postgresql://`，Alembic 会退回 psycopg2 并报 ModuleNotFoundError） |
| 依赖 | 见 `requirements.txt`：fastapi 0.115.6、uvicorn、sqlalchemy 2.0.36、alembic 1.14.0、psycopg 3.2.x、pydantic 2.10.4、pytest 8.4.2、httpx 0.28.1 |
| 配置 | **只从环境变量读取**（`app/config.py`），见 `.env.example`；仓库内不含任何口令 |

```powershell
python -m venv .venv
. .venv/Scripts/Activate.ps1
pip install -r requirements.txt

# 环境变量（示例，<password> 换成自己的口令；不要提交 .env）
$env:DATABASE_URL      = 'postgresql+psycopg://ipapp:<password>@<pg-host>:5432/ip_app'
$env:TEST_DATABASE_URL = 'postgresql+psycopg://ipapp:<password>@<pg-host>:5432/ip_app_test'
$env:IAM_MODE          = 'stub'

# 建表（alembic 只读 DATABASE_URL）
python -m alembic upgrade head
# 启动：HTTP 服务监听 8000 端口（只写端口，不放地址）
python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
# 预期输出：INFO: Uvicorn running on http://0.0.0.0:8000 ...；GET /healthz -> {"status":"ok","version":"1.0.0"}

# 测试（必须指向 PG16；缺变量时整模块 skip 并打印原因，不会回落 SQLite）
python -m pytest -q
```

测试隔离：`tests/conftest.py` 每次运行在 `TEST_DATABASE_URL` 指向的库里
`CREATE SCHEMA ip_test_<hex>`，用 `options=-csearch_path%3D<schema>` 跑 `alembic upgrade head`，
用例间 `TRUNCATE`，结束后 `DROP SCHEMA`。共享库的 public schema 不会被改动。

## 2. 接口一览（完整契约见 `docs/openapi.json`，由 `python scripts/export_openapi.py` 生成）

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/ip/projects/{id}/sensitive-flags?disposition=&flag_type=&limit=&offset=` | 列表，每项带 `fragment_text` 与 `context_before` / `context_after`；`counts` 给出四种处置的计数 |
| POST | `/api/ip/projects/{id}/sensitive-flags` | 手工补录标记（`fragment_text`、`flag_type`，可选前后文），落库为 `pending`、`source=manual`，201 |
| POST | `/api/ip/sensitive-flags/{flag_id}/dispose` | 处置：`{"disposition": "keep|remove|need_license", "note": "..."}` |
| GET | `/api/ip/projects/{id}` / PATCH | 项目读取；PATCH `status` 受发布门槛约束 |
| GET | `/api/ip/projects/{id}/readiness` | 门槛预检：`ready`、`unresolved_count`、`stale_asset_count` |
| GET | `/api/ip/projects/{id}/assets?is_stale=` | 产出物及 `is_stale` / `stale_reason` / `stale_hits` |
| GET | `/api/ip/projects/{id}/flag-audit-logs?flag_id=&action=` | 处置审计日志（倒序） |

## 3. 处置状态机

```
pending ──keep──────────> keep        (终态)
        ├─remove────────> remove      (终态；触发 is_stale 哨兵)
        └─need_license──> need_license ──keep（仅主管）──> keep (终态)
```

- `note`：`keep` 与 `need_license` 必填，先 `strip()` 再计长度，**≥ 5 字**；缺失或 4 字 → **422**。`remove` 不要求。
- 内容编辑（`content_editor`）可做 `pending -> keep | remove | need_license`；
  `need_license -> keep` **只有主管**（`supervisor`）能做，内容编辑请求 → **403**，
  `detail.code = "supervisor_role_required"`。
- 其余转移（`need_license -> remove`、对终态再处置）→ **409**，`detail.code = "invalid_disposition_transition"`，
  `detail.allowed` 列出当前允许的目标，例如 `["keep"]`。
- 每次成功的处置（含手工新增）写一条审计：`actor_id`、`actor_role`、`status_before`、`status_after`、`note`、`occurred_at`；
  被拒的请求不落审计。

## 4. 发布就绪门槛

`PATCH /api/ip/projects/{id}` 目标状态为 `ready`（或 `published`）时，若存在 `pending` 或 `need_license` 标记返回 **409**：

```json
{"detail": {"code": "project_not_ready", "message": "project has unresolved sensitive flags",
  "unresolved_count": 3, "pending_count": 3, "need_license_count": 0,
  "status_counts": {"pending": 3, "need_license": 0},
  "blocking_statuses": ["pending", "need_license"]}}
```

`unresolved_count` 即「未处置数量」，同名字段出现在 OpenAPI 的 409 响应与 `ReadinessOut` 中。
处置完成后再次 PATCH 成功（200，`status=ready`、写入 `ready_at`）。`draft` 方向从不拦截。
环境变量 `RELEASE_GATE_BLOCKING=both|pending_only` 可切换拦截范围（默认 `both`，与工单一致）。

## 5. is_stale 哨兵（真实判据：片段文本确实出现在产出正文里）

产出物类型：`chapter`（章节）、`show_intro`（节目介绍）、`golden_quote`（金句）、`clip_subtitle`（切片字幕）。

- 任一标记被处置为 `remove` 后，对项目全部未删除产出物做子串匹配，命中 → `is_stale=true`，
  `stale_reason="contains removed fragment(s): <片段>"`，`stale_hits` 记录片段 id、原文偏移 `start/end` 与 `matched_text`。
- 匹配前两侧都做归一化（`app/services/textmatch.py`）：NFKC（全角字母数字转半角、全角空格归一）+
  casefold（大小写不敏感）+ 连续空白折叠为一个空格；返回的偏移仍指向**原文**。
  「13800001111」不会命中「13800001112」这类只共享前缀的邻居号码。
- 处置为 `keep` 时按项目当前全部 `remove` 片段重算：只有当一个产出物不再包含**任何**被删片段时才清零，
  所以同一产出含两个待删片段时会一直保持 stale。

## 6. IAM 对接点（依赖 S2-IAM，当前为可注入桩）

`app/iam.py` 定义 `IamPolicy` 协议（`resolve(headers) -> Actor`、`can_dispose_flag`、`can_confirm_license`）。

- 桩实现 `StubIamPolicy` 从请求头取身份：`X-Actor-Id`（缺失 → 401 `iam_missing_identity`）、
  `X-Actor-Role: content_editor | supervisor`（其它值 → 403 `iam_unknown_role`）；
  `IAM_STUB_ROLES="dev-user:supervisor,..."` 可按用户固定角色。
- **真实对接点**：实现一个调用 S2-IAM 的适配器并以 `iam.configure_policy(adapter)` 注入（`create_app` 启动时亦可替换），
  其余代码只依赖 `ActorDep` / `PolicyDep`，无需改动。真实环境把 `IAM_MODE` 设为非 `stub`，
  由该适配器负责从 S2-IAM 换取 `Actor(actor_id, roles)`。

## 7. 数据模型（`alembic/versions/0001_ip_sensitive_flags.py`）

`ip_projects`、`ip_sensitive_flags`、`ip_output_assets`、`ip_flag_audit_logs`、`ip_sensitivity_rules`。
全部含 `id(UUID)`、`org_id`、`site_id`、`created_at`、`created_by`、`updated_at`、`deleted_at`（软删除）；
处置枚举、`source`、`asset_type` 均建了 CHECK 约束，外键 `ON DELETE CASCADE`，可再用 `version` 做乐观并发。

## 8. 测试与证据

```powershell
python -m pytest -q          # 45 passed（本机 PG16 实测）
python scripts/export_openapi.py
```

| 用例文件 | 覆盖 |
| --- | --- |
| `tests/test_release_gate.py` | AC1：pending → ready 409 带 `unresolved_count`；need_license 同样拦截；处置完 → 200 |
| `tests/test_disposition.py` | AC2：keep/need_license 缺 note 422、4 字 422 / 5 字通过、空白裁剪；AC3 权限；状态机全边；审计写入 |
| `tests/test_stale_sentinel.py` | AC4：金句含被删片段 → `is_stale=true`；反例 → `false`；大小写/全角、相邻号码、多片段 |
| `tests/test_flag_api.py` | 列表筛选与前后文、手工新增、OpenAPI 契约 |
| `tests/test_textmatch.py` | 归一化与偏移映射、上下文窗口 |

`evidence/api-demo.log` 是逐条 HTTP 实测记录（每步请求体与响应体），由 `scripts/walkthrough.py` 生成：
该脚本在 `TEST_DATABASE_URL` 指向的 PG16 里另建一个 `ip_demo_<hex>` schema 跑 `alembic upgrade head`，
用 `TestClient`（不监听端口）驱动 AC1–AC4 与审计，全部期望断言通过才写日志、打印 `RESULT: ALL EXPECTATIONS PASSED`，
结束后 `DROP SCHEMA`；任何期望不符则打印 `[FAIL]`、写 `N FAILED` 并以非 0 退出。

```powershell
$env:TEST_DATABASE_URL = 'postgresql+psycopg://ipapp:<password>@<pg-host>:5432/ip_app_test'
python scripts/walkthrough.py    # 末行 RESULT: ALL EXPECTATIONS PASSED，退出码 0
```

`docs/checks/impl-digest.md` 是评审用的关键实现摘录（与源码逐字一致，标文件与行号区间）。