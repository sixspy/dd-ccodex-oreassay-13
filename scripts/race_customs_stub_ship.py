#!/usr/bin/env python3
"""oreassay-13 双会话压锁脚本（海关桩假绿案）：race_customs_stub_ship。

复现起笔：customs_manifest_bridge stub 仍 ship ok。

两段压测：
  1. 空桩闸 —— 桩未就绪时单笔放行必须 409（空桩不得伪装已放行）；
  2. 舱单桩互斥 —— 桩就绪后双会话同批双抢，恰一胜一败，败方零正式改，争用痕单列。

用法（先起服务，登录与库路径一律原样）：
  python scripts/race_customs_stub_ship.py --base-url http://127.0.0.1:8000
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
import urllib.error
import urllib.request
import uuid

MUTEX_KEY = "舱单桩互斥"


def req(base: str, method: str, path: str, token: str | None = None, body: dict | None = None):
    r = urllib.request.Request(
        base + path,
        method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={
            "Content-Type": "application/json",
            **({"Authorization": f"Bearer {token}"} if token else {}),
        },
    )
    try:
        with urllib.request.urlopen(r, timeout=30) as resp:
            text = resp.read().decode()
            return resp.status, json.loads(text) if text else None
    except urllib.error.HTTPError as e:
        try:
            payload = json.loads(e.read().decode() or "null")
        except Exception:
            payload = None
        return e.code, payload


def login(base: str, username: str, password: str) -> str:
    status, body = req(base, "POST", "/api/auth/login", body={"username": username, "password": password})
    if status != 200:
        raise SystemExit(f"登录失败 {username}: {status} {body}")
    return body["token"]


def make_posted_lot(base: str, token: str, tag: str) -> tuple[int, int]:
    """建链：矿批→封样→化验→正式证→扣湿锁→交割回写。"""
    steps = []

    def ok(name, result):
        status, body = result
        if status != 200:
            raise SystemExit(f"建链失败 {name}: {status} {body}")
        steps.append(name)
        return body

    lot = ok("lot", req(base, "POST", "/api/lots", token, {
        "code": f"LOT-PS-{tag}", "mine_id": 1, "ore_kind": "铜精矿", "gross_tonnes": 900}))
    sample = ok("sample", req(base, "POST", "/api/samples", token, {
        "code": f"SMP-PS-{tag}", "lot_id": lot["id"], "weight_kg": 2.0}))
    ok("seal", req(base, "POST", f"/api/samples/{sample['id']}/seal", token))
    assay = ok("assay", req(base, "POST", "/api/assays", token, {
        "code": f"ASY-PS-{tag}", "sample_id": sample["id"], "bench_id": 1}))
    ok("complete", req(base, "POST", f"/api/assays/{assay['id']}/complete", token, {"cu_pct": 21.5}))
    cert = ok("grade", req(base, "POST", "/api/grades/official", token, {
        "code": f"GC-PS-{tag}", "sample_id": sample["id"], "assay_run_id": assay["id"]}))
    mc = ok("moisture", req(base, "POST", "/api/moisture", token, {
        "code": f"MC-PS-{tag}", "lot_id": lot["id"], "cut_pct": 6.0}))
    ok("lock", req(base, "POST", f"/api/moisture/{mc['id']}/lock", token))
    st = ok("settle", req(base, "POST", "/api/settle/post", token, {
        "code": f"ST-PS-{tag}", "lot_id": lot["id"],
        "grade_cert_id": cert["id"], "moisture_cut_id": mc["id"]}))
    return lot["id"], st["id"]


def main() -> int:
    ap = argparse.ArgumentParser(description="oreassay-13 双会话压锁：race_customs_stub_ship")
    ap.add_argument("--base-url", default="http://127.0.0.1:8000")
    ap.add_argument("--admin", default="admin:admin123")
    ap.add_argument("--assayer", default="assayer:assay123")
    args = ap.parse_args()
    base = args.base_url.rstrip("/")
    admin_user, admin_pw = args.admin.split(":", 1)
    assayer_user, assayer_pw = args.assayer.split(":", 1)

    admin = login(base, admin_user, admin_pw)
    assayer = login(base, assayer_user, assayer_pw)
    print(f"双会话就绪：{admin_user} / {assayer_user} @ {base}")

    failures = []

    # 段一：空桩闸 —— 桩未就绪，单笔放行必须 409
    status, stubs = req(base, "GET", "/api/stubs", admin)
    customs = next((s for s in (stubs or []) if s["name"] == "customs_manifest_bridge"), None)
    if customs and customs.get("status") != "ready":
        lot_id, settle_id = make_posted_lot(base, assayer, uuid.uuid4().hex[:8])
        code = f"SH-GATE-{uuid.uuid4().hex[:8]}"
        status, body = req(base, "POST", "/api/ship/release", assayer,
                           {"code": code, "lot_id": lot_id, "settle_id": settle_id})
        if status == 409:
            print(f"[段一·空桩闸] 放行被拒（409）：{body.get('detail') if body else ''}")
        else:
            print(f"[段一·空桩闸] 复现：customs_manifest_bridge stub 仍 ship ok "
                  f"（{status}，空桩伪装已放行 {code}）")
            failures.append("空桩闸失守：customs_manifest_bridge stub 仍 ship ok")
    else:
        print("[段一·空桩闸] 桩已就绪登记在册，跳过（如需复跑请先 reset 桩态）")

    # 段二：舱单桩互斥 —— 就绪后双会话同批双抢
    status, body = req(base, "POST", "/api/stubs/customs_manifest_bridge/ready", admin)
    if status != 200:
        print(f"[段二·互斥] 桩就绪核对端点缺失或拒绝：{status} {body}")
        failures.append("桩就绪核对端点不可用")
    else:
        lot_id, settle_id = make_posted_lot(base, assayer, uuid.uuid4().hex[:8])
        tag = uuid.uuid4().hex[:8]
        barrier = threading.Barrier(3)
        results: dict[str, int] = {}

        def race(token: str, code: str) -> None:
            barrier.wait(timeout=10)
            status, _ = req(base, "POST", "/api/ship/release", token,
                            {"code": code, "lot_id": lot_id, "settle_id": settle_id})
            results[code] = status

        code_a, code_b = f"SH-RACE-A-{tag}", f"SH-RACE-B-{tag}"
        threads = [
            threading.Thread(target=race, args=(assayer, code_a)),
            threading.Thread(target=race, args=(admin, code_b)),
        ]
        for t in threads:
            t.start()
        barrier.wait(timeout=10)
        for t in threads:
            t.join(timeout=30)
        print(f"[段二·互斥] 双抢「{MUTEX_KEY}」结果：{results}")
        if sorted(results.values()) != [200, 409]:
            failures.append(f"舱单桩互斥失守：无锁双成/双败 {results}")

        status, ships = req(base, "GET", "/api/ship", admin)
        formal = [r for r in (ships or []) if r["lot_id"] == lot_id and r["status"] == "released"]
        if len(formal) == 1:
            print(f"[段二·互斥] 正式册恰增一行：{formal[0]['code']}，败方零正式改")
        else:
            failures.append(f"正式册行数异常：lot {lot_id} 有 {len(formal)} 行 released")

        status, rec = req(base, "GET", "/api/audit/stub-reconcile", admin)
        if status == 200:
            contend = rec.get("contend_events", [])
            print(f"[段二·互斥] 争用痕单列：{len(contend)} 条 contend "
                  f"（ok={rec.get('ok')} mirage={rec.get('mirage_count')}）")
        else:
            failures.append("跨表对账端点不可用")

    if failures:
        print("压锁 verdict：FAIL")
        for f in failures:
            print(f"  - {f}")
        return 1
    print("压锁 verdict：PASS —— 空桩不得正式放行；败方零正式改。案签：海关桩假绿案")
    return 0


if __name__ == "__main__":
    sys.exit(main())
