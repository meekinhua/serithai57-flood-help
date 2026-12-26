"""Read-only export of the whole database, for moving the site to the owner's own server (27 Dec 2026).

  GET /api/export                      -> collections, counts, indexes
  GET /api/export/{collection}?after=  -> raw BSON documents in _id order, one page; X-Next = where to go on ("" = the end)

Exact BSON (dates, ObjectIds, photo chunks), so the copy restores as it was. Being an admin is NOT enough: it needs its own
key in X-Export-Key. Only the key's SHA-256 is here; the key is on the owner's PC (server/secrets/export.key).
Writes nothing except one audit line per run. Stops working by itself after EXPIRES. Client: server/pull_emergent.py
"""
import base64
import hashlib
import hmac
import uuid
from datetime import datetime, timezone

import bson
import moving
from bson.codec_options import CodecOptions
from bson.raw_bson import RawBSONDocument
from fastapi import APIRouter, HTTPException, Request, Response

KEY_SHA256 = "220044e72847fc50bf00a842147e0a55cf2697c8a17afc88beb5fb6bf333cb99"
EXPIRES = datetime(2027, 3, 31, tzinfo=timezone.utc)
PAGE_BYTES = 6 * 1024 * 1024
RAW = CodecOptions(document_class=RawBSONDocument)


def build_router(db, rate_limit):
    router = APIRouter(prefix="/api/export", include_in_schema=False)

    def guard(request: Request):
        key = request.headers.get("x-export-key", "")
        if datetime.now(timezone.utc) < EXPIRES and hmac.compare_digest(hashlib.sha256(key.encode()).hexdigest(), KEY_SHA256):
            return
        rate_limit(request, "export", limit=10, window_s=600)  # wrong keys only
        raise HTTPException(404, "Not Found")

    async def names():
        return sorted([c["name"] async for c in await db.list_collections() if c.get("type", "collection") == "collection" and not c["name"].startswith("system.")])

    @router.get("")
    async def index(request: Request):
        guard(request)
        out = []
        for n in await names():
            idx = [{k: (list(v.items()) if k == "key" else v) for k, v in i.items() if k in ("key", "name", "unique", "expireAfterSeconds", "sparse")} async for i in db[n].list_indexes()]
            out.append({"name": n, "count": await db[n].count_documents({}), "indexes": idx})
        await db.audit.insert_one({"id": str(uuid.uuid4()), "at": datetime.now(timezone.utc), "admin_id": "export", "admin_name": "export", "action": "db_export", "target": "all", "detail": f"{len(out)} collections"})
        return {"collections": out}

    @router.get("/moving")
    async def moving_state(request: Request):
        guard(request)
        return {"on": await moving.is_on(db), "own_server": moving.HOME}

    @router.post("/moving")
    async def moving_switch(request: Request, on: int):
        guard(request)
        await moving.switch(db, bool(on))
        return {"on": await moving.is_on(db), "own_server": moving.HOME}

    @router.get("/{name}")
    async def page(name: str, request: Request, after: str = ""):
        guard(request)
        if name not in await names():
            raise HTTPException(404, "Not Found")
        q = {}
        if after:
            try:
                q = {"_id": {"$gt": bson.decode(base64.urlsafe_b64decode(after))["_id"]}}
            except Exception:
                raise HTTPException(400, "bad cursor")
        parts, size, last, more = [], 0, None, False
        async for d in db[name].with_options(codec_options=RAW).find(q).sort("_id", 1).batch_size(20):
            if parts and size + len(d.raw) > PAGE_BYTES:
                more = True
                break
            parts.append(d.raw)
            size += len(d.raw)
            last = d["_id"]
        nxt = base64.urlsafe_b64encode(bson.encode({"_id": last})).decode() if more else ""
        return Response(b"".join(parts), media_type="application/octet-stream", headers={"X-Next": nxt, "X-Count": str(len(parts)), "Cache-Control": "no-store"})

    return router
