"""oreassay-13 失败测甲（海关桩假绿案）：空桩放行整笔拒写回滚，发运正式册禁增舱单。

复现起笔：customs_manifest_bridge stub 仍 ship ok。
主链路：海关舱单空桩不得伪装已放行。
"""
from __future__ import annotations

import os
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("PYTHONPATH", str(ROOT / "backend"))

import db as dbmod

from app import app  # noqa: E402


@pytest.fixture(scope="module")
def client():
    prev = dbmod.DB_PATH
    dbmod.DB_PATH = ROOT / "data" / "test_customs_stub_write.db"
    if dbmod.DB_PATH.exists():
        dbmod.DB_PATH.unlink()
    dbmod.init_db()
    with TestClient(app) as c:
        yield c
    dbmod.DB_PATH = prev


def _login(client, username="assayer", password="assay123"):
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def test_customs_stub_probe_returns_501(client):
    """海关桩班只核空桩五百零一：桩未对接，调用一律 501。"""
    r = client.post("/api/stubs/customs_manifest_bridge/submit")
    assert r.status_code == 501


def test_empty_stub_release_rejected_and_rolled_back(client):
    """甲路径：空桩放行整笔拒写回滚 — 正式册零增、矿批态不变、审计无放行痕。"""
    h = _login(client)
    code = f"SH-EMPTY-{int(time.time() * 1000)}"
    before = client.get("/api/ship", headers=h).json()
    lot_before = client.get("/api/lots/3", headers=h).json()
    assert lot_before["status"] == "settling"

    r = client.post(
        "/api/ship/release",
        headers=h,
        json={"code": code, "lot_id": 3, "settle_id": 1, "berth": "监管货场3号垛"},
    )
    assert r.status_code == 409, r.text
    assert "海关舱单" in r.json()["detail"]

    after = client.get("/api/ship", headers=h).json()
    assert len(after) == len(before), "发运正式册禁增舱单"
    assert not any(row["code"] == code for row in after)
    lot_after = client.get("/api/lots/3", headers=h).json()
    assert lot_after["status"] == "settling", "拒写后矿批态不得伪装 released"
    audits = client.get("/api/audit", headers=h, params={"action": "ship.release"}).json()
    assert not any(a["target"] == code and a["action"] == "ship.release" for a in audits)


def test_release_allowed_only_after_stub_ready(client):
    """禁单点合缝删判断：闸是真核对 — 桩就绪登记后同一笔放行方可落正式册。"""
    admin = _login(client, "admin", "admin123")
    r = client.post("/api/stubs/customs_manifest_bridge/ready", headers=admin)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "ready"

    h = _login(client)
    code = f"SH-READY-{int(time.time() * 1000)}"
    r = client.post(
        "/api/ship/release",
        headers=h,
        json={"code": code, "lot_id": 3, "settle_id": 1, "berth": "监管货场3号垛"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "released"
    lot = client.get("/api/lots/3", headers=h).json()
    assert lot["status"] == "released"
    d = client.get("/api/dashboard", headers=h).json()
    assert d["customs_ready"] is True
