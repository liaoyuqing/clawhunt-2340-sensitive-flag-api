# 关键实现摘录

与仓库逐字一致，供评审直接对上仓库原文；行号对应源码提交 998d9fa 的实现行（后续只改文档的提交不影响源码行号）。

## ① 处置状态迁移表与主管边
文件 app/services/state_machine.py:17-24（中间空行已省略）

```python
TRANSITIONS: dict[str, frozenset[str]] = {
    "pending": frozenset(DISPOSITIONS),
    "keep": frozenset(),
    "remove": frozenset(),
    "need_license": frozenset({"keep"}),
}

NOTE_REQUIRED = frozenset({"keep", "need_license"})
NOTE_MIN_CHARS = 5
```

validate_transition() 中的非法边与主管边判据（文件 app/services/state_machine.py:50-61）：

```python
    if target not in TRANSITIONS.get(current, frozenset()):
        raise TransitionError(
            "invalid_disposition_transition",
            f"cannot move a flag from {current} to {target}",
            allowed=sorted(TRANSITIONS.get(current, frozenset())),
        )
    if current == "need_license" and target == "keep" and not actor.is_supervisor:
        raise TransitionError(
            "supervisor_role_required",
            "only a supervisor may confirm a licence and move a flag from need_license to keep",
            required_role="supervisor",
        )
```

# …（其余见 state_machine.py:41-67）

## ② 发布门槛的未处置计数
文件 app/services/readiness.py:32-41

```python
def unresolved_counts(db: Session, project_id: uuid.UUID, blocking: tuple[str, ...]) -> dict:
    counts = status_counts(db, project_id)
    per_status = {s: counts.get(s, 0) for s in blocking}
    return {
        "unresolved_count": sum(per_status.values()),
        "pending_count": counts.get("pending", 0),
        "need_license_count": counts.get("need_license", 0),
        "status_counts": per_status,
        "blocking_statuses": list(blocking),
    }
```

## ③ 全半角 / 大小写 / 空白归一
文件 app/services/textmatch.py:18-19, 27-33（normalize() 的空白折叠分支）

```python
def _fold(ch: str) -> str:
    return unicodedata.normalize("NFKC", ch).casefold()
```

与空白折叠分支（文件 app/services/textmatch.py:27-34）：

```python
    for pos, ch in enumerate(text):
        if ch.isspace():
            pending_space = True
            continue
        if pending_space and out:
            out.append(" ")
            index.append(max(pos - 1, 0))
        pending_space = False
```

# …（其余见 textmatch.py:20-39 与 tests/test_textmatch.py）

## ④ 命中后回写 is_stale
文件 app/services/stale.py:52-61

```python
def _apply(asset: OutputAsset, removed: list[SensitiveFlag]) -> bool:
    hits = scan_asset(asset, removed)
    changed = bool(hits) != asset.is_stale or (hits and asset.stale_hits != hits)
    asset.is_stale = bool(hits)
    asset.stale_hits = hits or None
    asset.stale_reason = (
        "contains removed fragment(s): " + ", ".join(sorted({h["fragment"] for h in hits})) if hits else None
    )
    asset.stale_checked_at = utcnow()
    return bool(changed)
```

## ⑤ IAM 接缝：身份 → Actor
文件 app/iam.py:61-74（方法 IamPolicy.resolve）

```python
    def resolve(self, headers: dict[str, str]) -> Actor:
        actor_id = headers.get("x-actor-id", "").strip()
        if not actor_id:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"code": "iam_missing_identity", "message": "X-Actor-Id header is required"},
            )
        role = self._overrides.get(actor_id, headers.get("x-actor-role", ROLE_CONTENT_EDITOR).strip())
        if role not in KNOWN_ROLES:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"code": "iam_unknown_role", "message": f"role {role!r} is not known to the platform"},
            )
        return Actor(actor_id=actor_id, roles=frozenset({role}), org_id=headers.get("x-org-id"))
```

# …（FastAPI 依赖 get_actor() 读 X-Actor-Id / X-Actor-Role 头并调用 _POLICY.resolve()，见 iam.py:96-106）