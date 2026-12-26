"""The switch for moving day (27 Dec 2026): while it is on, this copy of the site can be read but not written, and its
background jobs (LINE menu, rubbish reminder, web push, clean-up) stand still, so two servers never both act.

  POST /api/export/moving?on=1|0   (export key, see export.py)   GET /api/export/moving

The switch lives in the database (db.settings id "moving"), so every worker sees it within CACHE_S seconds. The copy of the
database carries it along: the new server ignores it because its environment has SITE_HOME=own.
"""
import os
import time

HOME = os.environ.get("SITE_HOME", "") == "own"
CACHE_S = 5
MESSAGE = "กำลังย้ายเว็บไปเครื่องใหม่ ตอนนี้ดูได้อย่างเดียว อีกสักครู่เปิดหน้าใหม่แล้วลองอีกครั้งนะครับ"
_seen = {"at": -CACHE_S, "on": False}


async def is_on(db) -> bool:
    if HOME:
        return False
    if time.monotonic() - _seen["at"] >= CACHE_S:
        try:
            _seen["on"] = bool(((await db.settings.find_one({"id": "moving"}, {"_id": 0, "on": 1})) or {}).get("on"))
        except Exception:
            pass  # keep the last answer
        _seen["at"] = time.monotonic()
    return _seen["on"]


async def switch(db, on: bool):
    from datetime import datetime, timezone

    await db.settings.update_one({"id": "moving"}, {"$set": {"id": "moving", "on": on, "at": datetime.now(timezone.utc)}}, upsert=True)
    _seen["at"] = -CACHE_S
