"""化验台资源争用锁 — lock_events 表。"""
from __future__ import annotations

import os
import sqlite3
import time
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from auth import current_user, require_roles
from db import audit, connect, row_to_dict, rows_to_list

router = APIRouter(prefix="/api/locks", tags=["locks"])

# 封条时刻互斥占位键前缀，键口径全台冻结：seal:timestamp:<sample_id>
SEAL_TS_PREFIX = "seal:timestamp:"


def seal_timestamp_key(sample_id: int) -> str:
    return f"{SEAL_TS_PREFIX}{sample_id}"


def _lock_event_code(prefix: str) -> str:
    return f"{prefix}-{int(time.time() * 1000) % 10_000_000:07d}-{os.urandom(2).hex()}"


class LockBody(BaseModel):
    resource_key: str
    reason: str = ""


def _holder(conn, resource_key: str) -> str | None:
    row = conn.execute(
        """
        SELECT holder FROM lock_events
        WHERE resource_key=? AND action='acquire'
        AND id > COALESCE(
          (SELECT MAX(id) FROM lock_events WHERE resource_key=? AND action='release'), 0
        )
        ORDER BY id DESC LIMIT 1
        """,
        (resource_key, resource_key),
    ).fetchone()
    return row["holder"] if row else None


def try_acquire(conn, resource_key: str, holder: str, reason: str = "") -> bool:
    existing = _holder(conn, resource_key)
    if existing and existing != holder:
        return False
    if existing:
        return True
    code = _lock_event_code("LK")
    conn.execute(
        "INSERT INTO lock_events(code,resource_key,holder,action,reason,created_at) "
        "VALUES(?,?,?,?,?,?)",
        (code, resource_key, holder, "acquire", reason, time.time()),
    )
    return True


def release(conn, resource_key: str, holder: str | None = None) -> None:
    cur = _holder(conn, resource_key)
    if not cur:
        return
    if holder and cur != holder:
        raise HTTPException(409, "仅持有者方可释放")
    code = _lock_event_code("LKR")
    conn.execute(
        "INSERT INTO lock_events(code,resource_key,holder,action,reason,created_at) "
        "VALUES(?,?,?,?,?,?)",
        (code, resource_key, holder or cur, "release", "", time.time()),
    )


def try_acquire_seal_timestamp(
    conn, sample_id: int, holder: str, reason: str = "封条时刻互斥"
) -> bool:
    """封条时刻互斥：同一样同一时刻只准一个封样写路径持成功位。

    底层 seal_mutexes 以 resource_key 为主键，INSERT 本身即原子占位；
    落败方禁成功位，只写争用占位（lock_events.action='contend'）。
    """
    key = seal_timestamp_key(sample_id)
    # 兼容既有化验台锁：同键已被他人持有时同样判负
    legacy = _holder(conn, key)
    if legacy and legacy != holder:
        _write_contention(conn, key, holder, reason)
        return False
    code = _lock_event_code("LKST")
    try:
        conn.execute(
            "INSERT INTO seal_mutexes(resource_key,holder,code,reason,created_at) "
            "VALUES(?,?,?,?,?)",
            (key, holder, code, reason, time.time()),
        )
    except sqlite3.IntegrityError:
        _write_contention(conn, key, holder, reason)
        return False
    except sqlite3.OperationalError as exc:  # database locked 等并发写冲突，按争用落败处理
        _write_contention(conn, key, holder, f"{reason}：{exc}")
        return False
    conn.execute(
        "INSERT INTO lock_events(code,resource_key,holder,action,reason,created_at) "
        "VALUES(?,?,?,?,?,?)",
        (code, key, holder, "acquire", reason, time.time()),
    )
    return True


def _write_contention(conn, resource_key: str, holder: str, reason: str) -> None:
    """落败方零正式改，只留争用占位。"""
    conn.execute(
        "INSERT INTO lock_events(code,resource_key,holder,action,reason,created_at) "
        "VALUES(?,?,?,?,?,?)",
        (_lock_event_code("LKC"), resource_key, holder, "contend", reason, time.time()),
    )


def release_seal_timestamp(conn, sample_id: int, holder: str) -> None:
    key = seal_timestamp_key(sample_id)
    cur = conn.execute(
        "SELECT holder FROM seal_mutexes WHERE resource_key=?", (key,)
    ).fetchone()
    if not cur or cur["holder"] != holder:
        return
    conn.execute("DELETE FROM seal_mutexes WHERE resource_key=?", (key,))
    conn.execute(
        "INSERT INTO lock_events(code,resource_key,holder,action,reason,created_at) "
        "VALUES(?,?,?,?,?,?)",
        (_lock_event_code("LKSTR"), key, holder, "release", "封条时刻互斥释放", time.time()),
    )


@router.get("")
def list_lock_events(user=Depends(current_user)):
    with connect() as conn:
        return rows_to_list(
            conn.execute("SELECT * FROM lock_events ORDER BY id DESC LIMIT 200").fetchall()
        )


@router.get("/active")
def list_active(user=Depends(current_user)):
    with connect() as conn:
        keys = conn.execute(
            "SELECT DISTINCT resource_key FROM lock_events"
        ).fetchall()
        out = []
        for k in keys:
            h = _holder(conn, k["resource_key"])
            if h:
                out.append({"resource_key": k["resource_key"], "holder": h})
        return out


@router.post("/acquire")
def acquire_lock(body: LockBody, user=Depends(require_roles("assayer", "admin"))):
    with connect() as conn:
        ok = try_acquire(conn, body.resource_key, user["username"], body.reason)
        if not ok:
            row = conn.execute(
                """
                SELECT holder FROM lock_events
                WHERE resource_key=? AND action='acquire'
                ORDER BY id DESC LIMIT 1
                """,
                (body.resource_key,),
            ).fetchone()
            raise HTTPException(409, f"化验台占用中：{row['holder'] if row else '未知'}")
        audit(conn, user["username"], "lock.acquire", body.resource_key, body.reason)
        conn.commit()
        return {"ok": True, "resource_key": body.resource_key}


@router.post("/release")
def release_lock(body: LockBody, user=Depends(require_roles("assayer", "admin"))):
    with connect() as conn:
        release(conn, body.resource_key, user["username"])
        audit(conn, user["username"], "lock.release", body.resource_key, body.reason)
        conn.commit()
        return {"ok": True}