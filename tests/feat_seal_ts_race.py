"""封条时刻互斥（oreassay-10）：并发双抢同一封样只准一成。

占位键口径：封条时刻互斥（seal:timestamp:<sample_id>）。
互斥落败方禁成功位：不得 sealed、不得写 sealed_at，只留争用占位记录。
"""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("PYTHONPATH", str(ROOT / "backend"))

import db as dbmod  # noqa: E402

dbmod.DB_PATH = ROOT / "data" / "feat_seal_ts_race.db"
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
            "code": f"LOT-R-{tag}-{int(time.time())}",
            "mine_id": 1,
            "ore_kind": "铜精矿",
            "gross_tonnes": 500,
        },
    ).json()
    return client.post(
        "/api/samples",
        headers=h,
        json={"code": f"SMP-R-{tag}-{int(time.time()*1000)}", "lot_id": lot["id"], "weight_kg": 1.7},
    ).json()


def duel_seal_timestamp(client, sample_id: int):
    """两化验员同时封同一样：封条时刻互斥双抢。"""
    h1 = auth(client, "assayer", "assay123")
    h2 = auth(client, "admin", "admin123")
    results: list = []
    errors: list = []
    barrier = threading.Barrier(2)

    def hit(headers):
        try:
            barrier.wait(timeout=10)
            r = client.post(f"/api/samples/{sample_id}/seal", headers=headers)
            results.append((r.status_code, r.json() if r.headers.get("content-type", "").startswith("application/json") else r.text))
        except Exception as exc:  # pragma: no cover - 失败留痕
            errors.append(exc)

    t1 = threading.Thread(target=hit, args=(h1,))
    t2 = threading.Thread(target=hit, args=(h2,))
    t1.start(); t2.start()
    t1.join(timeout=20); t2.join(timeout=20)
    assert not errors, errors
    return results


def test_duel_seal_timestamp_only_one_wins(client):
    """争用失败测：无锁双成（当前实现两个 200，应红）。"""
    h = auth(client)
    sample = make_draft_sample(client, h, "duel")

    results = duel_seal_timestamp(client, sample["id"])
    assert len(results) == 2
    assert {code for code, _ in results} == {200, 409}, results

    row = client.get(f"/api/samples/{sample['id']}", headers=h).json()
    assert row["status"] == "sealed"
    assert isinstance(row["sealed_at"], (int, float)) and row["sealed_at"] > 0

    winner = next(body for code, body in results if code == 200)
    loser = next(body for code, body in results if code == 409)
    assert winner["sealed_at"] is not None
    assert "时刻" in loser["detail"] or "占用" in loser["detail"]


def test_loser_leaves_only_contention_placeholder(client):
    """落败方禁成功位：锁表只留封条时刻互斥占位，正式封样区零改。"""
    h = auth(client)
    sample = make_draft_sample(client, h, "lock")
    key = f"seal:timestamp:{sample['id']}"

    duel_seal_timestamp(client, sample["id"])

    with dbmod.connect() as conn:
        lock_rows = conn.execute(
            "SELECT * FROM lock_events WHERE resource_key=? ORDER BY id", (key,)
        ).fetchall()
    assert lock_rows, "必须写入封条时刻互斥占位"
    acquire_holders = {r["holder"] for r in lock_rows if r["action"] == "acquire"}
    assert len(acquire_holders) == 1, f"落败方禁成功位，不得出现双持锁：{acquire_holders}"
    # 落败方只允许留争用占位（contend），不得有自己的 acquire
    contender_rows = [r for r in lock_rows if r["action"] == "contend"]
    assert contender_rows, "落败方必须写争用占位记录"

    seal_changes = client.get(
        f"/api/history/entity/sample_seals/{sample['id']}", headers=h
    ).json()
    status_changes = [c for c in seal_changes if c["field_name"] == "status"]
    assert [c["new_value"] for c in status_changes] == ["draft", "sealed"]


def test_sequential_contention_same_key_blocks_second_holder(client):
    """同一样在锁未释放前，第二持锁人必败且不得出现双成功位。"""
    h1 = auth(client, "assayer", "assay123")
    h2 = auth(client, "admin", "admin123")
    sample = make_draft_sample(client, h1, "seq")
    key = f"seal:timestamp:{sample['id']}"

    r1 = client.post("/api/locks/acquire", headers=h1, json={"resource_key": key, "reason": "封条时刻互斥"})
    assert r1.status_code == 200, r1.text

    r2 = client.post(f"/api/samples/{sample['id']}/seal", headers=h2)
    assert r2.status_code == 409, r2.text
    row = client.get(f"/api/samples/{sample['id']}", headers=h2).json()
    assert row["status"] == "draft" and row["sealed_at"] is None

    client.post("/api/locks/release", headers=h1, json={"resource_key": key})
