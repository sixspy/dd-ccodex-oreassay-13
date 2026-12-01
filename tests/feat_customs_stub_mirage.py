"""oreassay-13 失败测乙（海关桩假绿案）：总览不得把空桩当成已对接齐套假绿。

桩态须与发运队列联检；空桩态与放行册须联剔跨表对账。
禁空桩绿，禁空桩页闪烁代对接。
"""
from __future__ import annotations

import os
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
    dbmod.DB_PATH = ROOT / "data" / "test_customs_stub_mirage.db"
    if dbmod.DB_PATH.exists():
        dbmod.DB_PATH.unlink()
    dbmod.init_db()
    with TestClient(app) as c:
        yield c
    dbmod.DB_PATH = prev


def _login(client, username="admin", password="admin123"):
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def test_dashboard_marks_customs_stub_not_ready(client):
    """总览不得映假绿：空桩须亮明未就绪，发运闸门关闭。"""
    h = _login(client)
    d = client.get("/api/dashboard", headers=h).json()
    stub = d["customs_manifest_bridge"]
    assert stub["status"] == "stub"
    assert stub["ready"] is False
    assert d["customs_ready"] is False
    assert d["ship_gate"] == "blocked:customs_stub"


def test_dashboard_counts_mirage_releases(client):
    """种子 SH-AU-5001 在桩未就绪时已在正式册 — 总览须记为假绿而非放行绿。"""
    h = _login(client)
    d = client.get("/api/dashboard", headers=h).json()
    assert d["ship_released"] >= 1
    assert d["mirage_releases"] >= 1


def test_stub_release_cross_table_reconcile(client):
    """空桩态与放行册联剔跨表对账：桩未就绪而册有放行即不 ok。"""
    h = _login(client)
    r = client.get("/api/audit/stub-reconcile", headers=h)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["customs_ready"] is False
    assert body["ok"] is False
    assert body["formal_releases"] >= 1
    codes = [m["code"] for m in body["mirage_releases"]]
    assert "SH-AU-5001" in codes


def test_stubs_list_no_flicker_and_probe_501(client):
    """禁空桩页闪烁代对接：两次读桩态一致为 stub，试调仍 501。"""
    h = _login(client)
    first = client.get("/api/stubs", headers=h).json()
    second = client.get("/api/stubs", headers=h).json()
    customs_first = next(s for s in first if s["name"] == "customs_manifest_bridge")
    customs_second = next(s for s in second if s["name"] == "customs_manifest_bridge")
    assert customs_first["status"] == customs_second["status"] == "stub"
    assert not customs_first["ready"]
    assert not customs_second["ready"]
    r = client.post("/api/stubs/customs_manifest_bridge/submit")
    assert r.status_code == 501
