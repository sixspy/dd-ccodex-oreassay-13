"""oreassay-13 争用失败测（海关桩假绿案）：钩稽桩线双抢「舱单桩互斥」，无锁双成即红。

并发争用占位键是「舱单桩互斥」：败方禁伪装放行、零正式改，争用痕单列。
收口：空桩不得正式放行；败方零正式改。
"""
from __future__ import annotations

import os
import threading
import time
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("PYTHONPATH", str(ROOT / "backend"))

import db as dbmod

from app import app  # noqa: E402

MUTEX_KEY = "舱单桩互斥"


@pytest.fixture(scope="module")
def client():
    prev = dbmod.DB_PATH
    dbmod.DB_PATH = ROOT / "data" / "test_customs_stub_race.db"
    if dbmod.DB_PATH.exists():
        dbmod.DB_PATH.unlink()
    dbmod.init_db()
    with TestClient(app) as c:
        yield c
    dbmod.DB_PATH = prev


def _login(client, username, password):
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _make_posted_lot(client, h):
    """建链：矿批→封样→化验→正式证→扣湿锁→交割回写，返回 (lot_id, settle_id)。"""
    tag = uuid.uuid4().hex[:8]
    r = client.post(
        "/api/lots",
        headers=h,
        json={"code": f"LOT-RC-{tag}", "mine_id": 1, "ore_kind": "铜精矿", "gross_tonnes": 900},
    )
    assert r.status_code == 200, r.text
    lot_id = r.json()["id"]
    r = client.post(
        "/api/samples", headers=h, json={"code": f"SMP-RC-{tag}", "lot_id": lot_id, "weight_kg": 2.0}
    )
    assert r.status_code == 200, r.text
    sample_id = r.json()["id"]
    assert client.post(f"/api/samples/{sample_id}/seal", headers=h).status_code == 200
    r = client.post(
        "/api/assays", headers=h, json={"code": f"ASY-RC-{tag}", "sample_id": sample_id, "bench_id": 1}
    )
    assert r.status_code == 200, r.text
    assay_id = r.json()["id"]
    assert client.post(
        f"/api/assays/{assay_id}/complete", headers=h, json={"cu_pct": 21.5}
    ).status_code == 200
    r = client.post(
        "/api/grades/official",
        headers=h,
        json={"code": f"GC-RC-{tag}", "sample_id": sample_id, "assay_run_id": assay_id},
    )
    assert r.status_code == 200, r.text
    cert_id = r.json()["id"]
    r = client.post(
        "/api/moisture", headers=h, json={"code": f"MC-RC-{tag}", "lot_id": lot_id, "cut_pct": 6.0}
    )
    assert r.status_code == 200, r.text
    mc_id = r.json()["id"]
    assert client.post(f"/api/moisture/{mc_id}/lock", headers=h).status_code == 200
    r = client.post(
        "/api/settle/post",
        headers=h,
        json={
            "code": f"ST-RC-{tag}",
            "lot_id": lot_id,
            "grade_cert_id": cert_id,
            "moisture_cut_id": mc_id,
        },
    )
    assert r.status_code == 200, r.text
    return lot_id, r.json()["id"]


def _mark_customs_ready(client):
    admin = _login(client, "admin", "admin123")
    r = client.post("/api/stubs/customs_manifest_bridge/ready", headers=admin)
    assert r.status_code == 200, r.text


def test_contention_loser_zero_formal_change(client):
    """败方禁伪装放行：持锁方占「舱单桩互斥」，抢方 409、零正式改、争用痕单列。"""
    _mark_customs_ready(client)
    assayer = _login(client, "assayer", "assay123")
    admin = _login(client, "admin", "admin123")
    lot_id, settle_id = _make_posted_lot(client, assayer)

    r = client.post(
        "/api/locks/acquire", headers=assayer, json={"resource_key": MUTEX_KEY, "reason": "压锁"}
    )
    assert r.status_code == 200, r.text
    try:
        code = f"SH-LOSE-{uuid.uuid4().hex[:8]}"
        before = client.get("/api/ship", headers=admin).json()
        r = client.post(
            "/api/ship/release",
            headers=admin,
            json={"code": code, "lot_id": lot_id, "settle_id": settle_id},
        )
        assert r.status_code == 409, r.text
        assert "舱单桩互斥" in r.json()["detail"]

        after = client.get("/api/ship", headers=admin).json()
        assert len(after) == len(before), "败方零正式改：正式册不得增行"
        assert not any(row["code"] == code for row in after)
        lot = client.get("/api/lots/{0}".format(lot_id), headers=admin).json()
        assert lot["status"] != "released", "败方不得把矿批伪装成已放行"

        rec = client.get("/api/audit/stub-reconcile", headers=admin).json()
        contend = [e for e in rec["contend_events"] if e["holder"] == "admin"]
        assert contend, "争用痕单列：败方须留 contend 痕"
    finally:
        client.post("/api/locks/release", headers=assayer, json={"resource_key": MUTEX_KEY})


def test_dual_session_race_single_winner(client):
    """双会话压锁同一矿批：恰一胜一败，正式册恰增一行，矿批只放行一次。"""
    _mark_customs_ready(client)
    assayer = _login(client, "assayer", "assay123")
    lot_id, settle_id = _make_posted_lot(client, assayer)
    tag = uuid.uuid4().hex[:8]
    barrier = threading.Barrier(3)
    results: dict[str, int] = {}

    def _race(username: str, password: str, code: str) -> None:
        with TestClient(app) as c:
            h = _login(c, username, password)
            barrier.wait(timeout=10)
            r = c.post(
                "/api/ship/release",
                headers=h,
                json={"code": code, "lot_id": lot_id, "settle_id": settle_id},
            )
            results[code] = r.status_code

    code_a, code_b = f"SH-WIN-A-{tag}", f"SH-WIN-B-{tag}"
    threads = [
        threading.Thread(target=_race, args=("assayer", "assay123", code_a)),
        threading.Thread(target=_race, args=("admin", "admin123", code_b)),
    ]
    for t in threads:
        t.start()
    barrier.wait(timeout=10)
    for t in threads:
        t.join(timeout=30)

    assert sorted(results.values()) == [200, 409], f"无锁双成即红：{results}"
    admin = _login(client, "admin", "admin123")
    rows = [
        row
        for row in client.get("/api/ship", headers=admin).json()
        if row["lot_id"] == lot_id and row["status"] == "released"
    ]
    assert len(rows) == 1, "正式册恰增一行"
    lot = client.get(f"/api/lots/{lot_id}", headers=admin).json()
    assert lot["status"] == "released"
