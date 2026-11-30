"""Plugin del parco: catalogo da wordpress.org, plugin abbandonati ed estensioni di tutti i siti."""
from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import plugin_catalog
from ..auth import require_auth
from ..db import get_session
from ..models import Extension, Site

router = APIRouter(prefix="/api/plugins", tags=["plugins"], dependencies=[Depends(require_auth)])


@router.get("/catalog")
async def catalog():
    return await plugin_catalog.overview()


@router.post("/catalog/scan")
async def catalog_scan():
    """Rinfresca subito tutto il catalogo (in sottofondo nel worker)."""
    from arq import create_pool
    from arq.connections import RedisSettings
    from ..config import settings
    pool = await create_pool(RedisSettings.from_dsn(settings.REDIS_URL))
    try:
        await pool.enqueue_job("plugin_catalog_scan", True, _job_id=f"plugcat:{int(__import__('time').time()) // 60}")
    finally:
        await pool.aclose()
    return {"queued": True}


def _vkey(v: str):
    """Chiave per confrontare versioni: "4.10.2" dopo "4.9"."""
    import re
    return [(0, int(x), "") if x.isdigit() else (1, 0, x) for x in re.split(r"[.\-+_ ]", (v or "").strip()) if x]


@router.get("/fleet")
async def fleet(s: AsyncSession = Depends(get_session)):
    """Tutte le estensioni di tutti i siti attivi, dall'ultimo controllo (nessuna chiamata ai
    siti): una riga per sito ed estensione. "top" = la versione piu' alta installata nel parco
    per quella estensione, per trovare i siti rimasti indietro anche senza aggiornamento
    proposto (prodotti a licenza, canali privati)."""
    rows = (await s.execute(
        select(Extension, Site).join(Site, Extension.site_id == Site.id).where(Site.enabled == True)  # noqa: E712
    )).all()
    top: dict[tuple, str] = {}
    for e, x in rows:
        k = (x.cms, e.type, e.slug)
        if e.current_version and (k not in top or _vkey(e.current_version) > _vkey(top[k])):
            top[k] = e.current_version
    out, locks = [], {}
    for e, x in rows:
        if x.id not in locks:
            locks[x.id] = x.locked_set
        out.append({
            "site_id": x.id, "site": x.name, "cms": x.cms, "type": e.type, "slug": e.slug,
            "name": e.name or e.slug, "current": e.current_version or "",
            "new": (e.new_version or "") if e.update_available else "",
            "update": bool(e.update_available), "locked": f"{e.type}:{e.slug}" in locks[x.id],
            "failed": e.update_failed_at is not None,
            "top": top.get((x.cms, e.type, e.slug), ""),
        })
    for r in out:
        r["behind"] = bool(r["current"] and r["top"] and _vkey(r["current"]) < _vkey(r["top"]))
    return {"rows": out}
