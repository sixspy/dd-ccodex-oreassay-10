"""变更时间线。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from auth import current_user
from db import connect, rows_to_list, seal_timestamp_reconcile

router = APIRouter(prefix="/api/history", tags=["history"])


@router.get("/timeline")
def timeline(user=Depends(current_user), limit: int = Query(100, le=500)):
    with connect() as conn:
        changes = rows_to_list(
            conn.execute(
                "SELECT * FROM change_history ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        )
        audits = rows_to_list(
            conn.execute("SELECT * FROM audit_logs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        )
        return {"changes": changes, "audits": audits}


@router.get("/entity/{entity_type}/{entity_id}")
def entity_history(entity_type: str, entity_id: int, user=Depends(current_user)):
    with connect() as conn:
        return rows_to_list(
            conn.execute(
                "SELECT * FROM change_history WHERE entity_type=? AND entity_id=? ORDER BY id",
                (entity_type, entity_id),
            ).fetchall()
        )


@router.get("/seal-timestamp/reconcile")
def seal_timestamp_reconciliation(user=Depends(current_user)):
    """封条态与时刻戳双写联查沿革对账：sealed 缺 sealed_at 即挂异常。"""
    with connect() as conn:
        items = seal_timestamp_reconcile(conn)
        return {
            "rule": "封样=状态+时刻双栏，封条态与时刻戳须双写联查",
            "count": len(items),
            "items": items,
        }