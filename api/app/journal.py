"""Diario del sito (2.63.0): cosa ha fatto davvero il connettore durante un'operazione.

Il connettore (WordPress 2.44.0, Joomla 1.47.0) annota ogni passo mentre lavora. Quando un
aggiornamento o una rimozione non riesce, Sentinel legge quel diario e le righe recenti del log
errori di PHP, le salva nello storico e ne ricava una frase: prima, davanti a un 502, bisognava
entrare nell'hosting di ogni sito. Si legge solo quando serve, mai a ogni controllo."""
import asyncio
import json
import logging

from . import connectors, relay

log = logging.getLogger("panopticon.worker")
READ_TIMEOUT = 25.0
MAX_JSON = 30000
LATER = 660          # secondi: la manutenzione di WordPress dura 10 minuti


def supported(site) -> bool:
    need = connectors.JOURNAL_CONNECTOR.get(site.cms or "", "")
    return bool(need) and relay._vt(getattr(site, "connector_version", "") or "") >= relay._vt(need)


def _entry(data: dict, etype: str, slug: str, max_age: float) -> dict | None:
    """L'ultima operazione su questo elemento, cominciata da non piu' di max_age secondi secondo
    l'orologio del sito (quello del pannello puo' essere diverso)."""
    now = data.get("now") or 0
    for e in data.get("entries") or []:
        if isinstance(e, dict) and (e.get("slug") or "").lower() == slug.lower() and e.get("type") in (etype, "", None) \
                and now - (e.get("at") or 0) <= max_age:
            return e
    return None


def explain(data: dict, entry: dict | None) -> str:
    """Una frase su com'e' andata. "" = il diario non aggiunge niente all'errore gia' noto."""
    if entry is None:
        return "sul sito non c'è traccia della richiesta: è stata fermata prima di arrivare al connettore (proxy, firewall o server)"
    steps = [s for s in entry.get("steps") or [] if isinstance(s, list) and len(s) >= 2 and not str(s[1]).startswith("sito tolto dalla manutenzione")]
    last, at = (str(steps[-1][1]), steps[-1][0]) if steps else ("inizio", 0)
    mem = (entry.get("env") or {}).get("memory") or "?"
    end = entry.get("end")
    out = ""
    if end == "fatal":
        out = f"PHP è andato in errore al passo «{last}»: {entry.get('error')}"
    elif end == "exit":
        out = f"PHP si è chiuso senza errori al passo «{last}», prima di finire (di solito il limite di tempo o un altro plugin)"
    elif end == "":
        used = f", con {steps[-1][2]} MB usati su {mem}" if steps and len(steps[-1]) > 2 else ""
        out = (f"PHP è stato fermato dall'esterno (dal server, non da un errore del codice): ultimo passo «{last}» "
               f"a {at} secondi dall'inizio{used}")
    elif end == "done" and entry.get("ok"):
        out = f"sul sito l'operazione era finita bene in {entry.get('took')} secondi: si è persa solo la risposta"
    if out and (entry.get("env") or {}).get("cron") is not None and end != "done":
        out += "; in quel momento risultava avviato anche il cron di WordPress"
    return out


async def collect(site, etype: str, slug: str, max_age: float) -> dict | None:
    """Diario e spiegazione, da allegare a un'operazione non riuscita. None se il connettore e'
    vecchio. Se il sito adesso non risponde ritorna {"pending": True, "why": ...}: si rilegge dopo
    (journal_later nel worker). Non deve mai peggiorare un errore."""
    if not supported(site) or relay.active(site):
        return None          # modalita' firewall: l'esito torna gia' dal connettore, col suo errore
    try:
        data = await asyncio.wait_for(connectors.fetch_journal(site, int(max_age / 60) + 2), READ_TIMEOUT)
    except Exception as ex:  # noqa: BLE001
        log.info("Diario non letto da '%s' (id=%s): %s", site.name, site.id, str(ex)[:160])
        why = ""
        if isinstance(ex, connectors.SiteInMaintenance):
            why = ("il sito è rimasto in manutenzione, PHP si è fermato mentre sostituiva i file. WordPress la toglie da solo "
                   "entro 10 minuti; poi Sentinel legge il diario e scrive il motivo nello Storico")
        return {"pending": True, "why": why}
    entry = _entry(data, etype, slug, max_age)
    return {"entry": entry, "php": data.get("php") or {}, "why": explain(data, entry)}


def dump(j: dict | None) -> str:
    if not j or j.get("pending"):
        return ""
    out = json.dumps(j, ensure_ascii=False)
    if len(out) > MAX_JSON:
        j = {**j, "php": {**(j.get("php") or {}), "lines": ((j.get("php") or {}).get("lines") or [])[-8:]}}
        out = json.dumps(j, ensure_ascii=False)
    return out if len(out) <= MAX_JSON else ""


def load(raw: str | None) -> dict | None:
    try:
        return json.loads(raw) if raw else None
    except ValueError:
        return None
