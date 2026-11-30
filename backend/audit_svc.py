"""审计日志只读。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from auth import current_user
from db import connect, rows_to_list, sealed_missing_timestamp_rows

router = APIRouter(prefix="/api/audit", tags=["audit"])


@router.get("")
def list_audit(
    user=Depends(current_user),
    action: str | None = Query(None),
    limit: int = Query(200, le=500),
):
    with connect() as conn:
        q = "SELECT * FROM audit_logs WHERE 1=1"
        args: list = []
        if action:
            q += " AND action LIKE ?"
            args.append(f"%{action}%")
        q += " ORDER BY id DESC LIMIT ?"
        args.append(limit)
        return rows_to_list(conn.execute(q, args).fetchall())


@router.get("/seal-timestamp")
def seal_timestamp_audit(user=Depends(current_user)):
    """封条时刻稽核专席：只核 sealed 时刻戳，sealed 必带 sealed_at。

    影子封条草案（shadow_sealed）本就无戳，不属异常，不入清单；
    邻题法定口径（单证/海关对照等）不在本席受理范围。
    """
    with connect() as conn:
        items = sealed_missing_timestamp_rows(conn)
        return {"rule": "sealed 态必带 sealed_at，缺时刻视同未封", "count": len(items), "items": items}