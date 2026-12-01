"""发运放行。

主链路（oreassay-13）：海关舱单空桩不得伪装已放行 —— 桩未就绪整笔拒写回滚，
发运正式册禁增舱单。并发争用占位键「舱单桩互斥」：败方禁伪装放行、零正式改，
争用痕单列于 lock_events（action='contend'）。
"""
from __future__ import annotations

import os
import sqlite3
import time

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from auth import current_user, require_roles
from db import audit, connect, row_to_dict, rows_to_list, record_change
from locks import release as lock_release
from locks import try_acquire
from policies import MANIFEST_MUTEX_KEY, require_customs_manifest_ready, require_settle_posted

router = APIRouter(prefix="/api/ship", tags=["ship"])


class ShipBody(BaseModel):
    code: str = Field(min_length=2, max_length=32)
    lot_id: int
    settle_id: int
    berth: str = ""
    note: str = ""


@router.get("")
def list_ship(user=Depends(current_user)):
    with connect() as conn:
        return rows_to_list(
            conn.execute(
                "SELECT sr.*, l.code lot_code FROM ship_releases sr "
                "JOIN ore_lots l ON l.id=sr.lot_id ORDER BY sr.id DESC"
            ).fetchall()
        )


def _record_contend(conn, holder: str, code: str) -> None:
    """争用痕单列：败方留 contend 痕与审计，零正式改。"""
    trace = f"LKC-{int(time.time() * 1000) % 10_000_000:07d}-{os.urandom(2).hex()}"
    conn.execute(
        "INSERT INTO lock_events(code,resource_key,holder,action,reason,created_at) "
        "VALUES(?,?,?,?,?,?)",
        (trace, MANIFEST_MUTEX_KEY, holder, "contend", "舱单桩互斥争用：败方零正式改", time.time()),
    )
    audit(conn, holder, "ship.release.contend", code, "舱单桩互斥败方：零正式改")


@router.post("/release")
def release_ship(body: ShipBody, user=Depends(require_roles("assayer", "admin"))):
    """须已有 posted 交割吨，且海关舱单桩就绪；空桩不得伪装已放行。"""
    try:
        with connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            settle = conn.execute(
                "SELECT * FROM settle_tonnes WHERE id=? AND lot_id=?", (body.settle_id, body.lot_id)
            ).fetchone()
            if not settle or settle["status"] != "posted":
                require_settle_posted(conn, body.lot_id)
            # 空桩闸：海关舱单桩未就绪，整笔拒写回滚，正式册禁增舱单
            require_customs_manifest_ready(conn)
            # 舱单桩互斥：双抢只一胜，败方留痕零正式改
            if not try_acquire(conn, MANIFEST_MUTEX_KEY, user["username"], "海关舱单桩放行互斥"):
                _record_contend(conn, user["username"], body.code)
                conn.commit()
                raise HTTPException(409, "海关舱单桩互斥争用中：本笔放行被拒，零正式改")
            lot = conn.execute("SELECT * FROM ore_lots WHERE id=?", (body.lot_id,)).fetchone()
            if not lot:
                raise HTTPException(404, "矿批不存在")
            if lot["status"] in ("released", "closed"):
                raise HTTPException(409, "矿批已放行，不得重复放行")
            if conn.execute("SELECT id FROM ship_releases WHERE code=?", (body.code,)).fetchone():
                raise HTTPException(409, "放行单号重复")
            cur = conn.execute(
                "INSERT INTO ship_releases(code,lot_id,settle_id,status,released_at,released_by,berth,note) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (
                    body.code,
                    body.lot_id,
                    body.settle_id,
                    "released",
                    time.time(),
                    user["username"],
                    body.berth,
                    body.note,
                ),
            )
            rid = cur.lastrowid
            conn.execute("UPDATE ore_lots SET status='released' WHERE id=?", (body.lot_id,))
            record_change(conn, "ship_releases", rid, "status", "", "released", user["username"])
            audit(conn, user["username"], "ship.release", body.code, body.berth or "泊位待填")
            conn.commit()
            lock_release(conn, MANIFEST_MUTEX_KEY, user["username"])
            conn.commit()
            return row_to_dict(conn.execute("SELECT * FROM ship_releases WHERE id=?", (rid,)).fetchone())
    except sqlite3.OperationalError:
        raise HTTPException(409, "海关舱单桩互斥争用：库写锁繁忙，本笔放行被拒")
