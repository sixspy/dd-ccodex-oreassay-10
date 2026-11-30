"""取样封样。

oreassay-10 封条时刻正确性口径（主链路：封样必须写 sealed_at 时刻）：
- 甲路径：封样缺时刻整笔拒写回滚，正式封样区禁止无戳入库；
- 乙路径：封样意图落 shadow_sealed 影子封条草案，正式区零改，
  班长签时刻后原子升正（status 与 sealed_at 同事务双写）。
两路口径不得混用；sealed 态必带时刻戳，缺时刻视同未封。
"""
from __future__ import annotations

import time

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from auth import current_user, require_roles
from db import audit, connect, row_to_dict, rows_to_list, record_change
from locks import (
    _write_contention,
    release_seal_timestamp,
    seal_timestamp_key,
    try_acquire_seal_timestamp,
)
from policies import require_lot_open

router = APIRouter(prefix="/api/samples", tags=["samples"])


def _now() -> float:
    """封条时刻来源；测试可替身验证缺时刻回滚。"""
    return time.time()


class SampleBody(BaseModel):
    code: str = Field(min_length=2, max_length=32)
    lot_id: int
    weight_kg: float
    bench_label: str = ""
    note: str = ""


@router.get("")
def list_samples(
    user=Depends(current_user),
    lot_id: int | None = Query(None),
    status: str | None = Query(None),
):
    with connect() as conn:
        q = (
            "SELECT s.*, l.code lot_code FROM sample_seals s "
            "JOIN ore_lots l ON l.id=s.lot_id WHERE 1=1"
        )
        args: list = []
        if lot_id:
            q += " AND s.lot_id=?"
            args.append(lot_id)
        if status:
            q += " AND s.status=?"
            args.append(status)
        q += " ORDER BY s.id DESC"
        return rows_to_list(conn.execute(q, args).fetchall())


@router.get("/{sample_id}")
def get_sample(sample_id: int, user=Depends(current_user)):
    with connect() as conn:
        row = conn.execute(
            "SELECT s.*, l.code lot_code FROM sample_seals s "
            "JOIN ore_lots l ON l.id=s.lot_id WHERE s.id=?",
            (sample_id,),
        ).fetchone()
        if not row:
            raise HTTPException(404, "矿样不存在")
        return row_to_dict(row)


@router.post("")
def register_sample(body: SampleBody, user=Depends(require_roles("assayer", "admin"))):
    with connect() as conn:
        require_lot_open(conn, body.lot_id)
        if conn.execute("SELECT id FROM sample_seals WHERE code=?", (body.code,)).fetchone():
            raise HTTPException(409, "样品号重复")
        cur = conn.execute(
            "INSERT INTO sample_seals(code,lot_id,status,weight_kg,taken_at,bench_label,note) "
            "VALUES(?,?,?,?,?,?,?)",
            (body.code, body.lot_id, "draft", body.weight_kg, time.time(), body.bench_label, body.note),
        )
        sid = cur.lastrowid
        audit(conn, user["username"], "sample.register", body.code, f"{body.weight_kg}kg")
        record_change(conn, "sample_seals", sid, "status", "", "draft", user["username"])
        conn.commit()
        return get_sample(sid, user)


@router.post("/{sample_id}/seal")
def seal_sample(sample_id: int, user=Depends(require_roles("assayer", "admin"))):
    """draft→sealed：封条时刻互斥占位 + status/sealed_at 双写；缺时刻整笔回滚。"""
    conn = connect()
    held = False
    try:
        # 封条时刻互斥：落败方禁成功位，只留争用占位
        if not try_acquire_seal_timestamp(conn, sample_id, user["username"]):
            conn.commit()
            raise HTTPException(409, f"封条时刻互斥占用中，封样 {sample_id} 正被封样")
        held = True
        row = conn.execute("SELECT * FROM sample_seals WHERE id=?", (sample_id,)).fetchone()
        if not row:
            conn.rollback()
            raise HTTPException(404, "矿样不存在")
        if row["status"] != "draft":
            # 持锁后复核：他人已完成封样，本请求按互斥落败处理，只写争用占位
            conn.rollback()
            _write_contention(conn, seal_timestamp_key(sample_id), user["username"], "封条时刻互斥落败：样已封")
            conn.commit()
            raise HTTPException(409, f"封条时刻互斥占用中，封样 {sample_id} 已封样")
        require_lot_open(conn, row["lot_id"])
        now = _now()
        if not now:
            # 甲路径：拿不到封条时刻戳，整笔拒写回滚，正式封样区零改
            conn.rollback()
            raise HTTPException(409, "封样必须写 sealed_at 时刻，缺时刻整笔拒写回滚")
        conn.execute(
            "UPDATE sample_seals SET status='sealed', sealed_at=?, sealed_by=? WHERE id=?",
            (now, user["username"], sample_id),
        )
        # 封条态与时刻戳双写联查沿革，禁止样管只改 status
        record_change(conn, "sample_seals", sample_id, "status", "draft", "sealed", user["username"])
        record_change(
            conn, "sample_seals", sample_id, "sealed_at", "", f"{now:f}", user["username"]
        )
        audit(conn, user["username"], "sample.seal", row["code"], f"封样冻结 时刻戳={now:f}")
        # 互斥行须随正式写入一起提交后再释放，保证并发落败方在主键占位上原子判负
        conn.commit()
        held = False
        release_seal_timestamp(conn, sample_id, user["username"])
        conn.commit()
        return get_sample(sample_id, user)
    except HTTPException:
        raise
    except Exception:
        conn.rollback()
        raise
    finally:
        if held:  # 异常路径：互斥随回滚撤销，兜底确保不残留
            conn.rollback()
        conn.close()


@router.post("/{sample_id}/shadow-seal")
def shadow_seal_sample(sample_id: int, user=Depends(require_roles("assayer", "admin"))):
    """乙路径：封样意图落影子封条草案，不带时刻，正式封样区零改。"""
    conn = connect()
    try:
        row = conn.execute("SELECT * FROM sample_seals WHERE id=?", (sample_id,)).fetchone()
        if not row:
            raise HTTPException(404, "矿样不存在")
        if row["status"] != "draft":
            raise HTTPException(409, "仅草稿样可登记影子封条草案")
        require_lot_open(conn, row["lot_id"])
        conn.execute(
            "UPDATE sample_seals SET status='shadow_sealed' WHERE id=?", (sample_id,)
        )
        record_change(
            conn, "sample_seals", sample_id, "status", "draft", "shadow_sealed", user["username"]
        )
        audit(conn, user["username"], "sample.shadow_seal", row["code"], "影子封条草案，待签时刻")
        conn.commit()
        return get_sample(sample_id, user)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@router.post("/{sample_id}/promote")
def promote_shadow_seal(sample_id: int, user=Depends(require_roles("assayer", "admin"))):
    """班长签时刻：shadow_sealed → sealed 原子升正，status 与 sealed_at 同事务双写。"""
    conn = connect()
    held = False
    try:
        if not try_acquire_seal_timestamp(conn, sample_id, user["username"], "封条时刻升正互斥"):
            conn.commit()
            raise HTTPException(409, f"封条时刻互斥占用中，封样 {sample_id} 正被升正")
        held = True
        row = conn.execute("SELECT * FROM sample_seals WHERE id=?", (sample_id,)).fetchone()
        if not row:
            conn.rollback()
            raise HTTPException(404, "矿样不存在")
        if row["status"] != "shadow_sealed":
            conn.rollback()
            _write_contention(conn, seal_timestamp_key(sample_id), user["username"], "封条时刻互斥落败：非影子草案")
            conn.commit()
            raise HTTPException(409, f"封条时刻互斥占用中，封样 {sample_id} 不可升正")
        require_lot_open(conn, row["lot_id"])
        now = _now()
        if not now:
            conn.rollback()
            raise HTTPException(409, "升正必须写 sealed_at 时刻，缺时刻整笔拒写回滚")
        conn.execute(
            "UPDATE sample_seals SET status='sealed', sealed_at=?, sealed_by=? WHERE id=?",
            (now, user["username"], sample_id),
        )
        record_change(
            conn, "sample_seals", sample_id, "status", "shadow_sealed", "sealed", user["username"]
        )
        record_change(
            conn, "sample_seals", sample_id, "sealed_at", "", f"{now:f}", user["username"]
        )
        audit(
            conn,
            user["username"],
            "sample.seal.promote",
            row["code"],
            f"影子封条原子升正 时刻戳={now:f}",
        )
        conn.commit()
        held = False
        release_seal_timestamp(conn, sample_id, user["username"])
        conn.commit()
        return get_sample(sample_id, user)
    except HTTPException:
        raise
    except Exception:
        conn.rollback()
        raise
    finally:
        if held:
            conn.rollback()
        conn.close()
