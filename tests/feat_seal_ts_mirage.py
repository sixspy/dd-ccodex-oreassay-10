"""封条时刻乙路径（oreassay-10）：封样意图可落影子封条草案。

口径：封样意图先落 shadow_sealed 草案，正式封样区零改；
班长签时刻后原子升正（status 与 sealed_at 同事务双写）。
甲路径（缺时刻整笔拒写）与本路径两边不得混用。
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

dbmod.DB_PATH = ROOT / "data" / "feat_seal_ts_mirage.db"
if dbmod.DB_PATH.exists():
    dbmod.DB_PATH.unlink()

from app import app  # noqa: E402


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
            "code": f"LOT-M-{tag}-{int(time.time())}",
            "mine_id": 1,
            "ore_kind": "铜精矿",
            "gross_tonnes": 600,
        },
    ).json()
    return client.post(
        "/api/samples",
        headers=h,
        json={"code": f"SMP-M-{tag}-{int(time.time()*1000)}", "lot_id": lot["id"], "weight_kg": 1.9},
    ).json()


def test_shadow_seal_keeps_formal_zone_untouched(client):
    """影子封条：落 shadow_sealed 草案且不带时刻，正式 sealed 区零改。"""
    h = auth(client)
    sample = make_draft_sample(client, h, "shadow")

    d0 = client.get("/api/dashboard", headers=h).json()
    r = client.post(f"/api/samples/{sample['id']}/shadow-seal", headers=h)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "shadow_sealed"
    assert body["sealed_at"] is None

    d1 = client.get("/api/dashboard", headers=h).json()
    assert d1["samples_sealed"] == d0["samples_sealed"]
    assert d1["samples_shadow_sealed"] == d0.get("samples_shadow_sealed", 0) + 1


def test_shadow_seal_does_not_unlock_official_grade(client):
    """影子封条不算正式封样，正式品位证仍须拒写，禁止无时刻标 sealed。"""
    h = auth(client)
    sample = make_draft_sample(client, h, "block")
    client.post(f"/api/samples/{sample['id']}/shadow-seal", headers=h)

    assay = client.post(
        "/api/assays",
        headers=h,
        json={"code": f"ASY-M-{int(time.time()*1000)}", "sample_id": sample["id"], "bench_id": 1},
    ).json()
    client.post(
        f"/api/assays/{assay['id']}/complete",
        headers=h,
        json={"cu_pct": 19.8, "fe_pct": 14.4},
    )
    r = client.post(
        "/api/grades/official",
        headers=h,
        json={
            "code": f"GC-M-{int(time.time()*1000)}",
            "sample_id": sample["id"],
            "assay_run_id": assay["id"],
        },
    )
    assert r.status_code == 409, r.text
    row = client.get(f"/api/samples/{sample['id']}", headers=h).json()
    assert row["status"] == "shadow_sealed" and row["sealed_at"] is None


def test_shadow_promotion_atomically_sets_status_and_timestamp(client):
    """班长签时刻：shadow_sealed → sealed 原子升正，status 与 sealed_at 同事务落库。"""
    h = auth(client)
    sample = make_draft_sample(client, h, "promote")
    client.post(f"/api/samples/{sample['id']}/shadow-seal", headers=h)

    before = time.time()
    r = client.post(f"/api/samples/{sample['id']}/promote", headers=h)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "sealed"
    assert isinstance(body["sealed_at"], (int, float)) and body["sealed_at"] >= before

    changes = client.get(
        f"/api/history/entity/sample_seals/{sample['id']}", headers=h
    ).json()
    fields = {c["field_name"] for c in changes}
    assert "sealed_at" in fields


def test_promotion_requires_shadow_draft(client):
    """无影子草案不得直接升正，正式封样区零改。"""
    h = auth(client)
    sample = make_draft_sample(client, h, "direct")
    r = client.post(f"/api/samples/{sample['id']}/promote", headers=h)
    assert r.status_code == 409, r.text
    row = client.get(f"/api/samples/{sample['id']}", headers=h).json()
    assert row["status"] == "draft" and row["sealed_at"] is None


def test_audit_report_excludes_shadow_drafts_from_missing_timestamp(client):
    """稽核口径不混用：shadow_sealed 本就无戳，不进 sealed 缺时刻异常清单。"""
    h = auth(client)
    sample = make_draft_sample(client, h, "audit")
    client.post(f"/api/samples/{sample['id']}/shadow-seal", headers=h)

    body = client.get("/api/audit/seal-timestamp", headers=h).json()
    codes = {item["code"] for item in body["items"]}
    assert sample["code"] not in codes
