"""封条时刻甲路径（oreassay-10）：sealed 态必带 sealed_at，缺时刻整笔拒写回滚。

口径：封条时刻正确性口径 —— 封样=状态+时刻双栏，缺时刻视同未封。
复现步骤：seal status sealed 无 sealed_at。
本文件只核封条时刻，不借单证双行/海关对照等邻题话本。
"""
from __future__ import annotations

import os
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("PYTHONPATH", str(ROOT / "backend"))

import db as dbmod  # noqa: E402

dbmod.DB_PATH = ROOT / "data" / "feat_seal_ts_write.db"
if dbmod.DB_PATH.exists():
    dbmod.DB_PATH.unlink()

from app import app  # noqa: E402
import samples_svc  # noqa: E402


@pytest.fixture(scope="module")
def client():
    dbmod.init_db()
    with TestClient(app) as c:
        yield c


def auth(client, user="assayer", password="assay123"):
    r = client.post("/api/auth/login", json={"username": user, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def make_draft_sample(client, h, tag: str) -> dict:
    lot = client.post(
        "/api/lots",
        headers=h,
        json={
            "code": f"LOT-W-{tag}-{int(time.time())}",
            "mine_id": 1,
            "ore_kind": "铜精矿",
            "gross_tonnes": 800,
        },
    ).json()
    return client.post(
        "/api/samples",
        headers=h,
        json={"code": f"SMP-W-{tag}-{int(time.time()*1000)}", "lot_id": lot["id"], "weight_kg": 2.3},
    ).json()


def tamper_sealed_without_timestamp(sample_id: int) -> None:
    """直接改库复刻故障：只改 status 为 sealed，sealed_at 留空（样管禁止只改 status）。"""
    with dbmod.connect() as conn:
        conn.execute(
            "UPDATE sample_seals SET status='sealed', sealed_at=NULL, sealed_by=NULL WHERE id=?",
            (sample_id,),
        )
        conn.commit()


def test_seal_writes_status_and_timestamp_dual_columns(client):
    """守卫测：正常封样必须双写 status 与 sealed_at，时刻班只核 sealed_at 非空。"""
    h = auth(client)
    sample = make_draft_sample(client, h, "ok")
    r = client.post(f"/api/samples/{sample['id']}/seal", headers=h)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "sealed"
    assert isinstance(body["sealed_at"], (int, float)) and body["sealed_at"] > 0


def test_tampered_sealed_without_timestamp_rejects_official_cert(client):
    """失败测甲：sealed 无 sealed_at 仍被当成已封放行正式品位证（当前应红）。"""
    h = auth(client)
    sample = make_draft_sample(client, h, "tamper")
    tamper_sealed_without_timestamp(sample["id"])

    assay = client.post(
        "/api/assays",
        headers=h,
        json={"code": f"ASY-W-{int(time.time()*1000)}", "sample_id": sample["id"], "bench_id": 1},
    ).json()
    client.post(
        f"/api/assays/{assay['id']}/complete",
        headers=h,
        json={"cu_pct": 21.4, "fe_pct": 15.2},
    )
    before = client.get("/api/grades", headers=h).json()
    official_before = sum(1 for g in before if g["cert_kind"] == "official" and g["status"] == "active")

    r = client.post(
        "/api/grades/official",
        headers=h,
        json={
            "code": f"GC-W-{int(time.time()*1000)}",
            "sample_id": sample["id"],
            "assay_run_id": assay["id"],
        },
    )
    assert r.status_code == 409, r.text
    assert "时刻" in r.json()["detail"]

    after = client.get("/api/grades", headers=h).json()
    official_after = sum(1 for g in after if g["cert_kind"] == "official" and g["status"] == "active")
    assert official_after == official_before

    # 故障态原样留在库，未被悄悄补戳或改态
    row = client.get(f"/api/samples/{sample['id']}", headers=h).json()
    assert row["status"] == "sealed" and row["sealed_at"] is None


def test_seal_without_timestamp_is_rejected_and_rolls_back(client, monkeypatch):
    """封样服务拿不到时刻戳时整笔拒写回滚，正式封样区零改、禁止无戳入库。"""
    h = auth(client)
    sample = make_draft_sample(client, h, "rollback")

    monkeypatch.setattr(samples_svc, "_now", lambda: None)
    r = client.post(f"/api/samples/{sample['id']}/seal", headers=h)
    monkeypatch.undo()

    assert r.status_code == 409, r.text
    assert "时刻" in r.json()["detail"]
    row = client.get(f"/api/samples/{sample['id']}", headers=h).json()
    assert row["status"] == "draft"
    assert row["sealed_at"] is None


def test_seal_double_writes_status_and_timestamp_in_history(client):
    """封条态与时刻戳双写，沿革须能联查到 status 与 sealed_at 两条变更。"""
    h = auth(client)
    sample = make_draft_sample(client, h, "dual")
    client.post(f"/api/samples/{sample['id']}/seal", headers=h)

    changes = client.get(
        f"/api/history/entity/sample_seals/{sample['id']}", headers=h
    ).json()
    fields = {c["field_name"] for c in changes}
    assert "status" in fields
    assert "sealed_at" in fields
    ts_change = next(c for c in changes if c["field_name"] == "sealed_at")
    assert float(ts_change["new_value"]) > 0


def test_dashboard_and_health_do_not_count_timestampless_as_sealed(client):
    """失败测乙（总览侧）：无时刻封样不得在总览/健康检查闪绿成已封齐套。"""
    h = auth(client)
    sample = make_draft_sample(client, h, "dash")

    d0 = client.get("/api/dashboard", headers=h).json()
    hp0 = client.get("/api/health", headers=h).json()
    tamper_sealed_without_timestamp(sample["id"])

    d1 = client.get("/api/dashboard", headers=h).json()
    hp1 = client.get("/api/health", headers=h).json()
    assert d1["samples_sealed"] == d0["samples_sealed"]
    assert hp1["sealed_samples"] == hp0["sealed_samples"]
    assert d1["samples_sealed_missing_ts"] == d0.get("samples_sealed_missing_ts", 0) + 1
    assert hp1["sealed_missing_ts"] == hp0.get("sealed_missing_ts", 0) + 1


def test_audit_endpoint_reports_sealed_missing_timestamp(client):
    """审计服务专席：只核 sealed 时刻戳稽核，输出缺时刻异常清单。"""
    h = auth(client)
    sample = make_draft_sample(client, h, "audit")
    tamper_sealed_without_timestamp(sample["id"])

    r = client.get("/api/audit/seal-timestamp", headers=h)
    assert r.status_code == 200, r.text
    body = r.json()
    codes = {item["code"] for item in body["items"]}
    assert sample["code"] in codes
    assert body["count"] >= 1
    for item in body["items"]:
        assert item["status"] == "sealed" and item["sealed_at"] is None


def test_lot_list_carries_timestamp_guarded_seal_counts(client):
    """矿批服务：封样计数须按「状态+时刻」双栏口径，缺时刻单列异常。"""
    h = auth(client)
    bad = make_draft_sample(client, h, "lotbad")
    good = make_draft_sample(client, h, "lotgood")
    client.post(f"/api/samples/{good['id']}/seal", headers=h)
    tamper_sealed_without_timestamp(bad["id"])

    rows = client.get("/api/lots", headers=h).json()
    lot_bad = next(x for x in rows if x["id"] == bad["lot_id"])
    lot_good = next(x for x in rows if x["id"] == good["lot_id"])
    assert lot_bad["sealed_missing_ts"] == 1 and lot_bad["sealed_ok"] == 0
    assert lot_good["sealed_ok"] == 1 and lot_good["sealed_missing_ts"] == 0


def test_history_reconcile_flags_missing_timestamp(client):
    """沿革服务：封条态与时刻戳双写联查对账，缺时刻封样必须挂异常。"""
    h = auth(client)
    bad = make_draft_sample(client, h, "recbad")
    good = make_draft_sample(client, h, "recgood")
    client.post(f"/api/samples/{good['id']}/seal", headers=h)
    tamper_sealed_without_timestamp(bad["id"])

    r = client.get("/api/history/seal-timestamp/reconcile", headers=h)
    assert r.status_code == 200, r.text
    issues = {item["sample_id"]: item for item in r.json()["items"]}
    assert bad["id"] in issues
    assert "时刻" in issues[bad["id"]]["issue"]
    assert good["id"] not in issues
