"""外部空桩：卫星品位桥与海关舱单。

桩态以 stub_states 登记为准：未就绪不得映放行，港务禁止桩服务假绿。
submit 真桥落地前一律 501；就绪核对仅由 admin 登记并留桩日志，交班附桩日志。
"""
from __future__ import annotations

import time
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException

from auth import require_roles
from db import audit, connect, record_change, row_to_dict, rows_to_list

router = APIRouter(prefix="/api/stubs", tags=["stubs"])


def _probe_actor(authorization: str | None) -> str:
    """试调探针不强制登录（仍 501），但能认出会话就记名。"""
    if not authorization or not authorization.startswith("Bearer "):
        return "anonymous"
    token = authorization.split(" ", 1)[1].strip()
    with connect() as conn:
        row = conn.execute("SELECT username FROM sessions WHERE token=?", (token,)).fetchone()
        return row["username"] if row else "anonymous"


def _stub_row(conn, name: str) -> dict:
    row = conn.execute("SELECT * FROM stub_states WHERE name=?", (name,)).fetchone()
    if not row:
        raise HTTPException(404, "空桩不存在")
    out = row_to_dict(row)
    out["ready"] = out["status"] == "ready"
    return out


def _probe_501(name: str, actor: str) -> None:
    with connect() as conn:
        audit(conn, actor, "stub.probe", name, "空桩未就绪，调用拒绝（501）")
        conn.commit()
    raise HTTPException(501, f"{name} 空桩未实现")


@router.get("")
def list_stubs():
    """桩态直读登记表：两次读取一致，禁空桩页闪烁代对接。"""
    with connect() as conn:
        rows = rows_to_list(conn.execute("SELECT * FROM stub_states ORDER BY id").fetchall())
        for r in rows:
            r["ready"] = r["status"] == "ready"
        return rows


@router.post("/satellite_grade_bridge/push")
def satellite_grade_bridge(authorization: Annotated[str | None, Header()] = None):
    _probe_501("satellite_grade_bridge", _probe_actor(authorization))


@router.post("/customs_manifest_bridge/submit")
def customs_manifest_bridge(authorization: Annotated[str | None, Header()] = None):
    _probe_501("customs_manifest_bridge", _probe_actor(authorization))


@router.post("/{name}/ready")
def mark_stub_ready(name: str, user=Depends(require_roles("admin"))):
    """港监就绪核对：登记桩态为 ready；submit 真桥落地前仍 501。"""
    with connect() as conn:
        row = _stub_row(conn, name)
        if row["status"] != "ready":
            conn.execute(
                "UPDATE stub_states SET status='ready', ready_at=?, checked_by=? WHERE id=?",
                (time.time(), user["username"], row["id"]),
            )
            record_change(conn, "stub_states", row["id"], "status", row["status"], "ready", user["username"])
            audit(conn, user["username"], "stub.ready", name, "空桩就绪核对登记")
            conn.commit()
        return _stub_row(conn, name)


@router.post("/{name}/reset")
def reset_stub(name: str, user=Depends(require_roles("admin"))):
    """交班回退：桩退回未对接 stub 态，放行闸随之关闭。"""
    with connect() as conn:
        row = _stub_row(conn, name)
        if row["status"] != "stub":
            conn.execute(
                "UPDATE stub_states SET status='stub', ready_at=NULL, checked_by=? WHERE id=?",
                (user["username"], row["id"]),
            )
            record_change(conn, "stub_states", row["id"], "status", row["status"], "stub", user["username"])
            audit(conn, user["username"], "stub.reset", name, "空桩回退未对接")
            conn.commit()
        return _stub_row(conn, name)
