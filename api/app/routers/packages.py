"""Pacchetti di plugin e temi (WordPress) e di estensioni (Joomla) caricati in Sentinel.

Servono ai prodotti a licenza (Elementor Pro, ACF Pro, WP Rocket…) quando un sito non
riceve il file di aggiornamento dal produttore, di solito perche' la licenza non e'
attiva o e' scaduta su quel dominio. Carichi lo zip una volta; quando l'aggiornamento
normale non puo' scaricarlo, Sentinel installa questo zip sopra la versione presente —
la stessa cosa che fa WordPress con "Sostituisci la versione installata con quella caricata".

Un solo pacchetto per prodotto: caricarne uno nuovo sostituisce il precedente.
"""
import io
import json
import os
import re
import uuid
import zipfile
import xml.etree.ElementTree as ET

from arq import create_pool
from arq.connections import RedisSettings
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth import require_auth
from ..config import settings
from ..db import get_session
from ..models import Extension, Package, Site

router = APIRouter(prefix="/api/packages", tags=["packages"], dependencies=[Depends(require_auth)])

PACKAGES_DIR = os.getenv("PACKAGES_DIR", "/data/packages")
MAX_SIZE = 150 * 1024 * 1024        # 150 MB: abbondante anche per i temi piu' pesanti


def version_tuple(v: str) -> tuple:
    """'4.3.1' -> (4, 3, 1). Le parti non numeriche contano zero: basta per confrontare."""
    return tuple(int(x) if x.isdigit() else 0 for x in re.split(r"[.\-+_]", (v or "").strip()) if x != "")


def version_gt(a: str, b: str) -> bool:
    ta, tb = version_tuple(a), version_tuple(b)
    n = max(len(ta), len(tb))
    return ta + (0,) * (n - len(ta)) > tb + (0,) * (n - len(tb))


def _header(text: str, field: str) -> str:
    m = re.search(rf"^[ \t/*#@]*{re.escape(field)}\s*:\s*(.+?)\s*$", text, re.M | re.I)
    return m.group(1).strip() if m else ""


def inspect_zip(data: bytes) -> dict:
    """Riconosce plugin o tema dallo zip, come fa WordPress: una sola cartella principale,
    intestazione 'Plugin Name' in un file PHP di primo livello oppure 'Theme Name' in style.css."""
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise ValueError("il file non è uno zip valido")
    names = [n for n in z.namelist() if not n.startswith("__MACOSX/") and not n.endswith(".DS_Store")]
    tops = {n.split("/")[0] for n in names if "/" in n}
    if len(tops) != 1:
        raise ValueError("lo zip deve contenere una sola cartella principale, come quelli scaricati dal produttore")
    slug = tops.pop()

    style = f"{slug}/style.css"
    if style in names:
        head = z.read(style)[:16384].decode("utf-8", "replace")
        if _header(head, "Theme Name"):
            return {"kind": "theme", "slug": slug, "name": _header(head, "Theme Name"), "version": _header(head, "Version")}
    for n in names:
        if n.count("/") == 1 and n.lower().endswith(".php"):
            head = z.read(n)[:16384].decode("utf-8", "replace")
            if _header(head, "Plugin Name"):
                return {"kind": "plugin", "slug": slug, "name": _header(head, "Plugin Name"),
                        "version": _header(head, "Version")}
    raise ValueError("non trovo l'intestazione del plugin o del tema nello zip")


JOOMLA_KINDS = ("component", "plugin", "module", "template", "library", "package", "file")
_MANIFEST_MAX = 1024 * 1024


def _cmd(v: str) -> str:
    """Il filtro 'cmd' di Joomla: lettere, cifre, punto, trattino, trattino basso."""
    return re.sub(r"[^A-Za-z0-9._-]", "", v or "")


def _joomla_exts(names: list[str], read, depth: int = 0) -> list[dict]:
    """Estensioni che Joomla installerebbe da questo albero di file, la principale per prima.
    Identita' e versione si leggono dai manifest, con le stesse regole dell'installazione di
    Joomla; di un pacchetto (pkg_) si aprono anche gli zip che contiene."""
    names = [n for n in names if not n.endswith("/") and not n.startswith("__MACOSX/")]
    # come Joomla: uno zip con una sola cartella e nessun file accanto si installa da quella
    tops = {n.split("/")[0] for n in names}
    if len(tops) == 1 and all("/" in n for n in names):
        top = tops.pop() + "/"
        inner = [n[len(top):] for n in names]
        return _joomla_exts(inner, lambda n: read(top + n), depth)
    for n in sorted(names):
        if "/" in n or not n.lower().endswith(".xml"):
            continue
        raw = read(n)
        if len(raw) > _MANIFEST_MAX:
            continue
        try:
            root = ET.fromstring(raw)
        except ET.ParseError:
            continue
        kind = root.get("type") or ""
        if root.tag != "extension" or kind not in JOOMLA_KINDS:
            continue
        text = lambda tag: (root.findtext(tag) or "").strip()  # noqa: E731
        slug = ""
        if kind == "component":
            slug = _cmd(text("element") or text("name")).lower()
            slug = slug if slug.startswith("com_") else "com_" + slug
        elif kind in ("plugin", "module"):
            slug = text("element") if kind == "module" else ""
            for f in (root.find("files") if root.find("files") is not None else []):
                if not slug and f.get(kind):
                    slug = f.get(kind).lower() if kind == "module" else f.get(kind)
        elif kind == "template":
            slug = _cmd(text("element") or text("name")).lower()
        elif kind == "library":
            slug = text("libraryname")
        elif kind == "package":
            slug = "pkg_" + _cmd(text("packagename"))
        else:  # file: il nome del manifest
            slug = n[:-4]
        if not slug or slug in ("com_", "pkg_"):
            raise ValueError("nel manifest dello zip manca il nome dell'estensione")
        out = [{"kind": kind, "slug": slug, "name": text("name") or slug, "version": text("version")}]
        if kind == "package":
            if depth:
                raise ValueError("pacchetto dentro un pacchetto: non gestito")
            files = root.find("files")
            folder = ((files.get("folder") or "").strip("/") + "/") if files is not None and files.get("folder") else ""
            for f in (files if files is not None else []):
                child = folder + (f.text or "").strip().strip("/")
                if f.tag == "folder":
                    sub = [x[len(child) + 1:] for x in names if x.startswith(child + "/")]
                    got = _joomla_exts(sub, lambda x, c=child: read(c + "/" + x), 1)
                else:
                    if child not in names:
                        raise ValueError(f"nel pacchetto manca {child}")
                    try:
                        zz = zipfile.ZipFile(io.BytesIO(read(child)))
                    except zipfile.BadZipFile:
                        raise ValueError(f"{child} non è uno zip valido")
                    got = _joomla_exts(zz.namelist(), zz.read, 1)
                out.extend(got)
        return out
    raise ValueError("non trovo il manifest di Joomla nello zip")


def inspect_joomla_zip(data: bytes) -> list[dict]:
    """Estensioni di uno zip Joomla: [{kind, slug, name, version}, ...], la principale per prima."""
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise ValueError("il file non è uno zip valido")
    return _joomla_exts(z.namelist(), z.read)


def pending_exts(pkg: Package, exts: list[Extension]) -> list[Extension]:
    """Tra le estensioni di siti del CMS del pacchetto, quelle che lo zip aggiornerebbe."""
    if pkg.cms == "joomla":
        cov = pkg.covers_map
        return [e for e in exts if (e.type, e.slug) in cov and cov[(e.type, e.slug)]
                and version_gt(cov[(e.type, e.slug)], e.current_version or "0")]
    return [e for e in exts if e.slug == pkg.slug and e.type == pkg.kind
            and pkg.version and version_gt(pkg.version, e.current_version or "0")]


async def _pending_for(s: AsyncSession, pkg: Package) -> list[Extension]:
    """Estensioni dei siti attivi che questo pacchetto aggiornerebbe."""
    slugs = [sl for _t, sl in pkg.covers_map] if pkg.cms == "joomla" else [pkg.slug]
    rows = (await s.execute(
        select(Extension).join(Site, Site.id == Extension.site_id)
        .where(Extension.slug.in_(slugs), Site.cms == pkg.cms, Site.enabled == True)  # noqa: E712
    )).scalars().all()
    return pending_exts(pkg, rows)


def _out(pkg: Package, pending: list[Extension]) -> dict:
    return {
        "id": pkg.id, "cms": pkg.cms, "kind": pkg.kind, "slug": pkg.slug, "name": pkg.name, "version": pkg.version,
        "covers": [{"kind": t, "slug": sl, "version": v} for (t, sl), v in pkg.covers_map.items()],
        "size": pkg.size, "uploaded_at": pkg.uploaded_at.isoformat() if pkg.uploaded_at else None,
        "pending_sites": len({e.site_id for e in pending}),
    }


@router.get("")
async def list_packages(s: AsyncSession = Depends(get_session)):
    pkgs = (await s.execute(select(Package).order_by(Package.name))).scalars().all()
    return [_out(p, await _pending_for(s, p)) for p in pkgs]


def read_zip(data: bytes, cms: str = "") -> dict:
    """Cosa installa lo zip: {cms, kind, slug, name, version, covers}. cms vuoto: si riconosce da
    solo, prima come plugin o tema WordPress e poi come estensione Joomla."""
    if cms != "joomla":
        try:
            return {**inspect_zip(data), "cms": "wp", "covers": []}
        except ValueError:
            if cms == "wp":
                raise
    try:
        exts = inspect_joomla_zip(data)
    except ValueError as ex:
        if cms == "joomla":
            raise
        raise ValueError("non riconosco lo zip né come plugin o tema WordPress né come estensione Joomla"
                         f" ({ex})")
    return {**exts[0], "cms": "joomla", "covers": [[e["kind"], e["slug"], e["version"]] for e in exts]}


async def _store_package(s: AsyncSession, data: bytes, cms: str = "") -> dict:
    """Salva uno zip come pacchetto (caricato a mano o preso da un sito). Uno per prodotto."""
    if not data:
        raise HTTPException(422, "File vuoto")
    if len(data) > MAX_SIZE:
        raise HTTPException(413, "File troppo grande (massimo 150 MB)")
    try:
        meta = read_zip(data, cms)
    except ValueError as ex:
        raise HTTPException(422, str(ex))
    if not meta["version"]:
        raise HTTPException(422, "Nello zip manca il numero di versione")

    os.makedirs(PACKAGES_DIR, exist_ok=True)
    # nome del file deciso qui, mai quello del caricamento
    fname = f"{'joomla-' if meta['cms'] == 'joomla' else ''}{meta['kind']}-{re.sub(r'[^a-zA-Z0-9_.-]', '_', meta['slug'])}-{uuid.uuid4().hex[:8]}.zip"
    tmp = os.path.join(PACKAGES_DIR, fname + ".tmp")
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, os.path.join(PACKAGES_DIR, fname))

    old = (await s.execute(select(Package).where(
        Package.cms == meta["cms"], Package.kind == meta["kind"], Package.slug == meta["slug"]))).scalars().all()
    for o in old:
        try:
            os.remove(os.path.join(PACKAGES_DIR, o.filename))
        except OSError:
            pass
        await s.delete(o)
    pkg = Package(cms=meta["cms"], kind=meta["kind"], slug=meta["slug"][:200], name=meta["name"][:300],
                  version=meta["version"][:60], filename=fname, size=len(data), covers=json.dumps(meta["covers"]))
    s.add(pkg)
    await s.flush()

    # i siti che aspettavano questo prodotto "a mano" ripartono al prossimo ciclo
    pending = await _pending_for(s, pkg)
    for e in pending:
        if e.update_manual or e.update_failed_at is not None:
            e.update_failed_at = None
            e.update_failed_version = ""
            e.update_manual = False
    await s.commit()
    await s.refresh(pkg)
    return _out(pkg, pending)


@router.post("")
async def upload_package(file: UploadFile = File(...), s: AsyncSession = Depends(get_session)):
    return await _store_package(s, await file.read())


@router.get("/candidates")
async def harvest_candidates(q: str = "", s: AsyncSession = Depends(get_session)):
    """Plugin e temi che si possono prendere da un sito WordPress: per ognuno la versione
    piu' alta installata nel parco e il sito su cui si trova."""
    q = (q or "").strip().lower()
    if len(q) < 2:
        return []
    rows = (await s.execute(
        select(Extension, Site).join(Site, Site.id == Extension.site_id)
        .where(Site.enabled == True, Site.cms == "wp", Extension.type.in_(("plugin", "theme")))  # noqa: E712
    )).all()
    best: dict[tuple, dict] = {}
    for e, site in rows:
        if q not in (e.name or "").lower() and q not in (e.slug or "").lower():
            continue
        if not e.current_version:
            continue
        key = (e.type, e.slug)
        cur = best.get(key)
        if cur is None or version_gt(e.current_version, cur["version"]):
            best[key] = {"kind": e.type, "slug": e.slug, "name": e.name, "version": e.current_version,
                         "site_id": site.id, "site_name": site.name, "sites": 0}
    for e, site in rows:
        k = (e.type, e.slug)
        if k in best:
            best[k]["sites"] += 1
    return sorted(best.values(), key=lambda x: (x["name"] or "").lower())[:30]


@router.post("/harvest")
async def harvest_package(body: dict, s: AsyncSession = Depends(get_session)):
    """Prende dal sito indicato lo zip del plugin o tema installato e lo salva come pacchetto.
    Serve ai prodotti a licenza: dove l'aggiornamento e' riuscito si prende il file, e lo
    si installa sui siti a cui il produttore non lo consegna.
    Joomla (2.60.0, connettore 1.45.0): lo zip si ricostruisce dall'estensione installata; se fa
    parte di un pacchetto (pkg_) arriva il pacchetto intero, che aggiorna tutte le sue estensioni."""
    from ..connectors import ConnectorTooOld, fetch_package
    site = await s.get(Site, int(body.get("site_id") or 0))
    kind, slug = str(body.get("kind") or ""), str(body.get("slug") or "")
    if not site or kind not in (JOOMLA_KINDS if site.cms == "joomla" else ("plugin", "theme")) or not slug:
        raise HTTPException(422, "Sito, tipo o prodotto non validi")
    try:
        data, _ver, notes = await fetch_package(site, kind, slug, MAX_SIZE)
    except ConnectorTooOld as ex:
        raise HTTPException(409, str(ex))
    except Exception as ex:  # noqa: BLE001
        raise HTTPException(502, f"Pacchetto non ottenuto da {site.name}: {str(ex)[:300]}")
    # il sito risponde con uno zip suo: deve essere il prodotto chiesto, non un altro. Un sito
    # compromesso potrebbe rispondere con lo zip di un altro plugin a versione alta, che il giro
    # notturno installerebbe su tutti i siti che hanno quel plugin
    try:
        meta = read_zip(data, site.cms)
    except ValueError as ex:
        raise HTTPException(422, str(ex))
    # Joomla: il prodotto chiesto puo' arrivare dentro il suo pacchetto, ma dentro ci deve essere
    asked = [kind, slug] in [c[:2] for c in meta["covers"]] if site.cms == "joomla" else (meta["kind"], meta["slug"]) == (kind, slug)
    if not asked:
        raise HTTPException(422, f"{site.name} ha risposto con un altro prodotto ({meta['kind']} {meta['slug']}): pacchetto rifiutato")
    out = await _store_package(s, data, site.cms)
    out["from_site"] = site.name
    out["notes"] = notes
    return out


@router.delete("/{pkg_id}")
async def delete_package(pkg_id: int, s: AsyncSession = Depends(get_session)):
    pkg = await s.get(Package, pkg_id)
    if not pkg:
        raise HTTPException(404, "Pacchetto non trovato")
    try:
        os.remove(os.path.join(PACKAGES_DIR, pkg.filename))
    except OSError:
        pass
    await s.delete(pkg)
    await s.commit()
    return {"deleted": pkg_id}


@router.post("/{pkg_id}/apply")
async def apply_package(pkg_id: int, s: AsyncSession = Depends(get_session)):
    """Avvia subito l'aggiornamento sui siti che hanno una versione piu' vecchia."""
    pkg = await s.get(Package, pkg_id)
    if not pkg:
        raise HTTPException(404, "Pacchetto non trovato")
    pending = await _pending_for(s, pkg)
    site_ids = sorted({e.site_id for e in pending})
    for e in pending:
        e.update_failed_at = None
        e.update_failed_version = ""
        e.update_manual = False
    await s.commit()
    job = ""
    if site_ids:
        from .. import activity
        sites = (await s.execute(select(Site).where(Site.id.in_(site_ids)).order_by(Site.name))).scalars().all()
        async with activity.pool() as pool:
            # nella barra delle attivita' (2.62.0): "Installazione di TD Forms 1.1.3", un sito per riga
            meta = await activity.start(pool, "package", activity.site_rows(sites), name=f"{pkg.name} {pkg.version}".strip(), cms=pkg.cms or "wp")
            await activity.follow_updates(pool, meta["job"], site_ids)
            job = meta["job"]
            for i, sid in enumerate(site_ids):
                # richiesta esplicita: si installa anche dove l'aggiornamento automatico e' spento
                await pool.enqueue_job("update_site", sid, True, _defer_by=i * 10)
    return {"queued": len(site_ids), "job": job}
