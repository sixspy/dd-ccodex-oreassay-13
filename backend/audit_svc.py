"""审计日志只读 + 空桩态×放行册联剔跨表对账。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from auth import current_user
from db import connect, row_to_dict, rows_to_list
from policies import CUSTOMS_MANIFEST_STUB, MANIFEST_MUTEX_KEY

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


@router.get("/stub-reconcile")
def stub_reconcile(user=Depends(current_user)):
    """联剔跨表对账：stub_states × ship_releases × lock_events。

    桩未就绪而正式册有放行即假绿；争用痕（contend）单列。
    """
    with connect() as conn:
        stub = conn.execute(
            "SELECT * FROM stub_states WHERE name=?", (CUSTOMS_MANIFEST_STUB,)
        ).fetchone()
        ready = bool(stub and stub["status"] == "ready")
        releases = rows_to_list(
            conn.execute(
                "SELECT sr.*, l.code lot_code FROM ship_releases sr "
                "JOIN ore_lots l ON l.id=sr.lot_id WHERE sr.status='released' "
                "ORDER BY sr.id DESC"
            ).fetchall()
        )
        mirage = [] if ready else releases
        contend = rows_to_list(
            conn.execute(
                "SELECT * FROM lock_events WHERE resource_key=? AND action='contend' "
                "ORDER BY id DESC LIMIT 50",
                (MANIFEST_MUTEX_KEY,),
            ).fetchall()
        )
        return {
            "customs_manifest_bridge": row_to_dict(stub) if stub else None,
            "customs_ready": ready,
            "ship_gate": "open" if ready else "blocked:customs_stub",
            "formal_releases": len(releases),
            "mirage_releases": mirage,
            "mirage_count": len(mirage),
            "contend_events": contend,
            "ok": ready or not releases,
        }
