"""Plugin del parco: catalogo da wordpress.org, plugin abbandonati ed estensioni di tutti i siti."""
from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import plugin_catalog
from ..auth import require_auth
from ..db import get_session
from ..models import AppSetting, Extension, Site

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


NOLICENSE_KEY = "nolicense_items"


async def nolicense_set(s: AsyncSession) -> set[str]:
    """Prodotti segnati "senza licenza" (Estensioni): "cms:tipo:slug". Sentinel non li riprova
    finche' non togli il segno o non carichi in Pacchetti uno zip piu' nuovo."""
    import json
    row = await s.get(AppSetting, NOLICENSE_KEY)
    try:
        return {str(x) for x in json.loads(row.value or "[]")} if row else set()
    except ValueError:
        return set()


@router.get("/nolicense")
async def nolicense_list(s: AsyncSession = Depends(get_session)):
    return sorted(await nolicense_set(s))


@router.post("/nolicense")
async def nolicense_toggle(body: dict, s: AsyncSession = Depends(get_session)):
    """Segna o toglie "senza licenza" su un prodotto, per tutto il parco."""
    import json
    from fastapi import HTTPException
    cms, typ, slug = str(body.get("cms") or ""), str(body.get("type") or ""), str(body.get("slug") or "").strip()
    if cms not in ("wp", "joomla") or not typ or not slug or len(slug) > 190:
        raise HTTPException(422, "Prodotto non valido")
    items = await nolicense_set(s)
    key = f"{cms}:{typ}:{slug}"
    if body.get("on", True):
        items.add(key)
    else:
        items.discard(key)
    row = await s.get(AppSetting, NOLICENSE_KEY)
    val = json.dumps(sorted(items))
    if row:
        row.value = val
    else:
        s.add(AppSetting(key=NOLICENSE_KEY, value=val))
    await s.commit()
    return sorted(items)


def _vkey(v: str):
    """Chiave per confrontare versioni: "4.10.2" dopo "4.9"."""
    import re
    return [(0, int(x), "") if x.isdigit() else (1, 0, x) for x in re.split(r"[.\-+_ ]", (v or "").strip()) if x]


def _same(e: Extension, x: Site) -> tuple:
    """Quali righe sono la stessa estensione, da confrontare tra loro.
    - Joomla: l'elemento da solo non basta. "yootheme" e' sia il plugin di sistema (5.0.x) sia
      quello di installazione (1.0.x), in cartelle diverse: senza il nome il secondo risultava
      "indietro" rispetto al primo. Si aggiunge il nome dell'estensione.
    - Solo siti con la stessa versione principale del CMS: una libreria per Joomla 3 non puo'
      arrivare alla versione fatta per Joomla 5, e non va segnata come indietro."""
    major = (x.core_current or "").split(".")[0]
    name = (e.name or "").strip().lower() if x.cms == "joomla" else ""
    return (x.cms, major, e.type, e.slug, name)


def _product(e: Extension, x: Site) -> str:
    """Chiave del prodotto, per contare e mostrare una volta sola le estensioni che arrivano
    insieme. Joomla: componente, plugin e pacchetto di uno stesso pkg_ sono un prodotto solo
    (com_tdforms, il plugin tdforms e pkg_tdforms contavano tre). Col connettore 1.46.0 vale il
    pacchetto che dichiara lui, e chi non ha un pacchetto resta da solo; con uno piu' vecchio il
    nome senza il prefisso del tipo."""
    import re
    if x.cms != "joomla":
        return f"{e.type}:{e.slug}"
    strip = lambda v: re.sub(r"^(com|pkg|mod|plg|lib|tpl|file)_", "", (v or "").lower())  # noqa: E731
    parent = getattr(e, "parent", "") or ""
    if parent or e.type == "package" or _vkey(x.connector_version or "0") < _vkey("1.46.0"):
        return strip(parent or e.slug)
    # connettore nuovo e nessun pacchetto: due estensioni del core con lo stesso nome (com_content
    # e il plugin content) non sono un prodotto solo
    return f"{e.type}:{e.slug}"


async def _fleet_rows(s: AsyncSession) -> list[dict]:
    """Tutte le estensioni di tutti i siti attivi, dall'ultimo controllo (nessuna chiamata ai
    siti): una riga per sito ed estensione. "top" = la versione piu' alta installata nel parco
    per quella estensione tra i siti con la stessa versione principale del CMS (vedi _same), per
    trovare i siti rimasti indietro anche senza aggiornamento proposto (licenze, canali privati)."""
    rows = (await s.execute(
        select(Extension, Site).join(Site, Extension.site_id == Site.id).where(Site.enabled == True)  # noqa: E712
    )).all()
    top: dict[tuple, str] = {}
    top_site: dict[tuple, Site] = {}
    for e, x in rows:
        k = _same(e, x)
        if e.current_version and (k not in top or _vkey(e.current_version) > _vkey(top[k])):
            top[k] = e.current_version
            top_site[k] = x
    nolic = await nolicense_set(s)
    out, locks = [], {}
    for e, x in rows:
        if x.id not in locks:
            locks[x.id] = x.locked_set
        out.append({
            "site_id": x.id, "site": x.name, "cms": x.cms, "type": e.type, "slug": e.slug,
            "name": e.name or e.slug, "current": e.current_version or "", "product": _product(e, x),
            "new": (e.new_version or "") if e.update_available else "",
            "update": bool(e.update_available), "locked": f"{e.type}:{e.slug}" in locks[x.id],
            "failed": e.update_failed_at is not None,
            # l'ultimo tentativo e' fallito perche' il produttore non consegna il file (licenza)
            "manual": bool(e.update_failed_at is not None and getattr(e, "update_manual", False)),
            "nolicense": f"{x.cms}:{e.type}:{e.slug}" in nolic,
            "top": top.get(_same(e, x), ""),
            # sito da cui prendere lo zip della versione piu' alta (Estensioni -> porta all'ultima)
            "top_site_id": top_site[_same(e, x)].id if _same(e, x) in top_site else None,
            "top_site": top_site[_same(e, x)].name if _same(e, x) in top_site else "",
        })
    for r in out:
        r["behind"] = bool(r["current"] and r["top"] and _vkey(r["current"]) < _vkey(r["top"]))
        # indietro e da portare su a mano: il CMS non propone l'aggiornamento (se lo propone lo fa
        # il giro), e non e' stato fermato apposta (bloccato, "senza licenza")
        r["todo"] = r["behind"] and not r["update"] and not r["locked"] and not r["nolicense"]
    return out


@router.get("/fleet")
async def fleet(s: AsyncSession = Depends(get_session)):
    return {"rows": await _fleet_rows(s)}


@router.post("/align")
async def align(body: dict):
    """Porta all'ultima del parco (2.62.0: nel worker, continua a browser chiuso). Per ogni prodotto
    scelto prende lo zip dal sito con la versione piu' alta e lo installa sugli altri.
    body: {"cms", "items": [{"type", "slug", "name", "top", "top_site_id", "top_site"}]}"""
    from fastapi import HTTPException
    from .. import activity
    rows = []
    for i, it in enumerate(body.get("items") or []):
        t, sl = str(it.get("type") or "").strip(), str(it.get("slug") or "").strip()
        try:
            sid = int(it.get("top_site_id") or 0)
        except (TypeError, ValueError):
            sid = 0
        if t and sl and sid:
            rows.append({"key": i, "type": t, "slug": sl, "site_name": str(it.get("name") or sl)[:190], "top": str(it.get("top") or "")[:64],
                         "top_site_id": sid, "top_site": str(it.get("top_site") or "")[:190]})
    if not rows:
        raise HTTPException(422, "Nessun prodotto scelto")
    async with activity.pool() as pool:
        meta = await activity.start(pool, "align", rows, cms=str(body.get("cms") or ""))
        await pool.enqueue_job("act_run", meta["job"])
    return {"job": meta["job"], "total": len(rows)}


@router.get("/behind")
async def behind(s: AsyncSession = Depends(get_session)):
    """Prodotti non all'ultima versione del parco, per Dashboard, cartelle ed elenco dei siti
    (2.61.0): quanti in tutto, quanti per sito, e i prodotti con piu' siti indietro."""
    rows = [r for r in await _fleet_rows(s) if r["todo"]]
    # un prodotto per sito, non una riga per estensione: vedi _product
    per_site: dict[tuple, list] = {}
    for r in rows:
        per_site.setdefault((r["site_id"], r["cms"], r["product"]), []).append(r)
    sites: dict[str, int] = {}
    prods: dict[tuple, dict] = {}
    for (sid, cms, product), group in per_site.items():
        sites[str(sid)] = sites.get(str(sid), 0) + 1
        # il nome del pacchetto se c'e' ("TD Forms"), altrimenti quello della prima estensione
        name = next((g["name"] for g in group if g["type"] == "package"), group[0]["name"])
        p = prods.setdefault((cms, product), {"cms": cms, "name": name, "sites": 0, "_pkg": False})
        p["sites"] += 1
        if not p["_pkg"] and any(g["type"] == "package" for g in group):
            p["name"], p["_pkg"] = name, True
    top = sorted(prods.values(), key=lambda p: (-p["sites"], p["name"].lower()))
    for p in top:
        p.pop("_pkg")
    return {"total": len(per_site), "sites": sites, "products": top[:3], "more": max(0, len(top) - 3)}
