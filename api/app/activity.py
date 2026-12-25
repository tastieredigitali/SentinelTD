"""Attivita' lunghe del pannello (2.62.0): installazione, sostituzione e rimozione in blocco,
connettori, check di tutti i siti, aggiornamenti, "Porta all'ultima del parco".

Girano tutte nel worker e scrivono l'avanzamento in Redis, cosi' continuano a browser chiuso e
la barra in basso a destra del pannello le ritrova. Stesse chiavi dell'installazione in blocco,
che c'era gia':
  inst:{job}        i dati dell'attivita' (op, nome, quante righe)
  inst:{job}:res    una riga per sito (o per prodotto), con lo stato
  acts              l'elenco delle attivita' delle ultime 24 ore
"""
import json
import os
import time
import uuid

INDEX = "acts"
TTL = 86400


def _s(v):
    return v.decode() if isinstance(v, bytes) else v


async def index(redis, job: str) -> None:
    now = time.time()
    await redis.zadd(INDEX, {job: now})
    await redis.zremrangebyscore(INDEX, 0, now - TTL)


async def start(redis, op: str, rows: list[dict], name: str = "", cms: str = "", extra: dict | None = None) -> dict:
    """Registra un'attivita'. rows: una per sito (o prodotto), ognuna con "key" e "site_name"."""
    job = uuid.uuid4().hex[:12]
    meta = {"job": job, "op": op, "name": name, "cms": cms, "total": len(rows), "created": int(time.time()), **(extra or {})}
    await redis.set(f"inst:{job}", json.dumps(meta, ensure_ascii=False), ex=TTL)
    for row in rows:
        await redis.hset(f"inst:{job}:res", str(row["key"]),
                         json.dumps({**row, "state": "queued", "ok": False, "error": ""}, ensure_ascii=False))
    if rows:
        await redis.expire(f"inst:{job}:res", TTL)
    await index(redis, job)
    return meta


async def meta_of(redis, job: str) -> dict | None:
    raw = await redis.get(f"inst:{job}")
    return json.loads(raw) if raw else None


async def rows_of(redis, job: str) -> dict[str, dict]:
    out = {}
    for k, v in (await redis.hgetall(f"inst:{job}:res") or {}).items():
        try:
            out[_s(k)] = json.loads(v)
        except Exception:  # noqa: BLE001
            pass
    return out


async def set_row(redis, job: str, key, data: dict) -> None:
    """Aggiorna la riga di un sito tenendo quello che c'era (nome, indirizzo)."""
    name = f"inst:{job}:res"
    old = await redis.hget(name, str(key))
    try:
        base = json.loads(old) if old else {}
    except Exception:  # noqa: BLE001
        base = {}
    await redis.hset(name, str(key), json.dumps({**base, **data}, ensure_ascii=False))
    await redis.expire(name, TTL)


async def status(redis, job: str, results: bool = True) -> dict | None:
    """Avanzamento di un'attivita': i totali e, con results, una riga per sito."""
    meta = await meta_of(redis, job)
    if not meta:
        return None
    rows = sorted((await rows_of(redis, job)).values(), key=lambda x: (x.get("site_name") or "").lower())
    count = lambda st: sum(1 for x in rows if x.get("state") == st)  # noqa: E731
    done = count("done")
    finished = done >= meta["total"]
    if finished and meta.get("path"):
        # installazione finita: lo zip non serve piu'
        for zpath in {meta["path"], *(p for ps in (meta.get("paths") or {}).values() for p in (ps if isinstance(ps, list) else [ps]))}:
            try:
                os.remove(zpath)
            except OSError:
                pass
    running = [x for x in rows if x.get("state") == "running"]
    out = {
        "job": job, "op": meta.get("op") or ("connector" if meta.get("connector") else "replace" if meta.get("replace") else "install"),
        "name": meta.get("name") or meta.get("label") or meta.get("filename") or "", "target": meta.get("target") or "",
        "filename": meta.get("filename") or "", "cms": meta.get("cms") or "", "kind": meta.get("kind") or "",
        "activate": bool(meta.get("activate")), "created": meta.get("created") or 0,
        "total": meta["total"], "done": done,
        "ok": sum(1 for x in rows if x.get("state") == "done" and x.get("ok")),
        "failed": sum(1 for x in rows if x.get("state") == "done" and not x.get("ok")),
        "retrying": count("retry"), "waiting": count("waiting") + count("queued"), "running": len(running),
        "current": (running[0].get("site_name") or "") if running else "",
        # cosa sta succedendo adesso, a parole: del sito in lavorazione, o del primo che aspetta
        "note": next((x.get("message") or "" for x in running + [x for x in rows if x.get("state") == "waiting"] if x.get("message")), ""),
        "finished": finished,
    }
    if results:
        out["results"] = rows
    return out


async def listing(redis) -> list[dict]:
    """Le attivita' delle ultime 24 ore non ancora tolte dalla barra, la piu' recente per prima."""
    out = []
    for job in [_s(j) for j in await redis.zrevrangebyscore(INDEX, "+inf", time.time() - TTL)]:
        st = await status(redis, job, results=False)
        if st is None:
            await redis.zrem(INDEX, job)
        else:
            out.append(st)
    return out


async def dismiss(redis, job: str) -> None:
    """Toglie l'attivita' dalla barra. Se sta ancora lavorando, continua."""
    await redis.zrem(INDEX, job)


# --- aggiornamenti: il lavoro lo fa update_site, che non sa di quale attivita' fa parte ---

async def follow_updates(redis, job: str, site_ids: list[int]) -> None:
    """Da ora l'aggiornamento di questi siti scrive il suo stato anche nell'attivita' job."""
    for sid in site_ids:
        await redis.sadd(f"act:upd:{sid}", job)
        await redis.expire(f"act:upd:{sid}", TTL)


async def update_state(redis, site_id: int, state: str, text: str = "", ok: bool = True, jobs: list | None = None) -> list:
    """Chiamata da update_site a ogni passo. Senza attivita' che seguono il sito non fa niente.
    Ritorna le attivita' aggiornate. jobs: solo queste, invece di tutte quelle che seguono il sito.
    update_site passa a "done" quelle che seguivano il sito quando il giro e' partito: un'attivita'
    arrivata a giro gia' avviato (un secondo pacchetto per lo stesso sito) la chiude il giro dopo,
    che e' quello che installa davvero il suo zip (2.62.2)."""
    try:
        key = f"act:upd:{site_id}"
        if jobs is None:
            jobs = [_s(j) for j in await redis.smembers(key)]
        for job in jobs:
            if state == "waiting":
                # un secondo giro che aspetta il suo turno sullo stesso sito non deve rimettere "in
                # attesa" la riga dell'attivita' che sta gia' lavorando (o ha finito): 2.62.2
                cur = (await rows_of(redis, job)).get(str(site_id)) or {}
                if cur.get("state") in ("running", "done"):
                    continue
            await set_row(redis, job, site_id, {"state": state, "ok": bool(ok) if state == "done" else False,
                                                "message": text if (state != "done" or ok) else "",
                                                "error": text if (state == "done" and not ok) else ""})
        if jobs and state == "done":
            await redis.srem(key, *jobs)
        return jobs
    except Exception:  # noqa: BLE001
        return jobs or []          # la barra non deve mai fermare un aggiornamento


from contextlib import asynccontextmanager  # noqa: E402


@asynccontextmanager
async def pool():
    """Redis con la coda dei lavori (arq), per gli endpoint del pannello."""
    from arq import create_pool
    from arq.connections import RedisSettings
    from .config import settings
    p = await create_pool(RedisSettings.from_dsn(settings.REDIS_URL))
    try:
        yield p
    finally:
        await p.aclose()


def site_rows(sites) -> list[dict]:
    return [{"key": x.id, "site_id": x.id, "site_name": x.name, "url": x.url} for x in sites]
