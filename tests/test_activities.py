"""Barra delle attivita' (2.62.0): rimozione in blocco, check di tutti i siti, aggiornamenti e
"Porta all'ultima del parco" girano nel worker e lasciano l'avanzamento in Redis, cosi'
continuano a browser chiuso e il pannello li ritrova."""
import unittest
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, patch

import test_screenshot_schedule as fixtures
from fastapi import HTTPException

from app import activity, worker
from app.models import Extension, Site
from app.routers import install as rinstall
from app.routers import packages as rpackages
from app.routers import plugins as rplugins
from app.routers import sites as rsites


class ActivityTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await fixtures.SchedulerTests.asyncSetUp(self)

        @asynccontextmanager
        async def pool():
            yield self.redis
        self.pool_patch = patch.object(activity, "pool", pool)
        self.pool_patch.start()
        self.enq_patch = patch.object(rsites, "_enqueue", AsyncMock())     # il lavoro vero lo accoda su un Redis vero
        self.enqueue = self.enq_patch.start()
        self.ctx = {"redis": self.redis}

    async def asyncTearDown(self):
        self.pool_patch.stop()
        self.enq_patch.stop()
        await fixtures.SchedulerTests.asyncTearDown(self)

    async def site(self, name, **kw):
        return await fixtures.SchedulerTests.add_site(self, name=name, status="ok", **kw)

    async def jobs(self):
        return sorted((j.function, j.args) for j in await self.redis.queued_jobs())

    async def test_remove_runs_in_the_worker_one_site_at_a_time(self):
        a, b, c = await self.site("Alfa", cms="joomla"), await self.site("Beta", cms="joomla"), await self.site("Gamma", cms="joomla")
        async with self.sessions() as s:
            s.add_all([Extension(site_id=x, type="package", name="TD Forms", slug="pkg_tdforms", current_version="1") for x in (a, b)])
            s.add(Extension(site_id=a, type="plugin", name="Altro", slug="altro", current_version="1"))
            await s.commit()
        async with self.sessions() as s:
            out = await rinstall.mass_uninstall(cms="joomla", s=s, site_ids=[a, b, c], items=[
                {"type": "plugin", "slug": "altro"}, {"type": "package", "slug": "pkg_tdforms", "name": "TD Forms"}])
        self.assertEqual((out["total"], out["skipped"]), (2, 1))            # Gamma non ce l'ha: nessuna chiamata
        self.assertEqual(await self.jobs(), [("act_run", (out["job"],))])
        st = await activity.status(self.redis, out["job"])
        self.assertEqual((st["op"], st["name"], st["total"], st["done"], st["finished"]), ("remove", "TD Forms, altro", 2, 0, False))
        self.assertEqual([x["job"] for x in await activity.listing(self.redis)], [out["job"]])

        seen = []

        async def uninstall(site, typ, slug, keep=False):
            # quello che la barra vede mentre il sito lavora
            cur = await activity.status(self.redis, out["job"], results=False)
            seen.append((site.name, slug, cur["done"], cur["current"]))
            if site.name == "Beta":
                return {"ok": False, "error": "Timeout"}
            return {"ok": True, "name": slug, "removed": True}
        with patch.object(rinstall, "_uninstall_one", uninstall):
            await worker.act_run(self.ctx, out["job"])
        # i pacchetti per primi, un sito dopo l'altro, e un sito che fallisce non ferma gli altri
        self.assertEqual(seen, [("Alfa", "pkg_tdforms", 0, "Alfa"), ("Alfa", "altro", 0, "Alfa"), ("Beta", "pkg_tdforms", 1, "Beta")])
        st = await activity.status(self.redis, out["job"])
        self.assertEqual((st["done"], st["ok"], st["failed"], st["finished"]), (2, 1, 1, True))
        rows = {r["site_name"]: r for r in st["results"]}
        self.assertEqual(rows["Alfa"]["message"], "rimossi: pkg_tdforms, altro")
        self.assertEqual(rows["Beta"]["error"], "pkg_tdforms: Timeout")
        # dopo la rimozione il sito viene ricontrollato, cosi' l'estensione sparisce dal pannello
        self.assertIn(("poll_site", (a, True)), await self.jobs())

        # ripartenza dopo un riavvio del worker: le righe concluse non si rifanno
        again = AsyncMock()
        with patch.object(rinstall, "_uninstall_one", again):
            await worker.act_run(self.ctx, out["job"])
        again.assert_not_called()

        # tolta dalla barra: l'attivita' resta leggibile ma non e' piu' in elenco
        await activity.dismiss(self.redis, out["job"])
        self.assertEqual(await activity.listing(self.redis), [])
        self.assertIsNotNone(await activity.status(self.redis, out["job"]))

    async def test_remove_with_nothing_installed_is_refused(self):
        a = await self.site("Alfa", cms="wp")
        async with self.sessions() as s:
            with self.assertRaises(HTTPException) as cm:
                await rinstall.mass_uninstall(cms="wp", s=s, site_ids=[a], items=[{"type": "plugin", "slug": "manca"}])
        self.assertEqual(cm.exception.status_code, 422)
        self.assertEqual(await self.jobs(), [])

    async def test_check_all_runs_in_the_worker(self):
        a, b = await self.site("Alfa"), await self.site("Beta")
        off = await self.site("Spento", enabled=False)
        async with self.sessions() as s:
            out = await rsites.bulk_check_all(s)
        self.assertEqual(out["total"], 2)                                   # i disattivati restano fuori

        async def poll(ctx, sid, force=False):
            async with self.sessions() as s:
                x = await s.get(Site, sid)
                if x.name == "Beta":
                    x.status, x.error = "error", "il sito non risponde"
                else:
                    x.updates_count = 3
                await s.commit()
        with patch.object(worker, "poll_site", poll), patch.object(worker.asyncio, "sleep", AsyncMock()):
            await worker.act_run(self.ctx, out["job"])
        st = await activity.status(self.redis, out["job"])
        rows = {r["site_name"]: r for r in st["results"]}
        self.assertEqual((st["op"], st["ok"], st["failed"], st["finished"]), ("check", 1, 1, True))
        self.assertEqual(rows["Alfa"]["message"], "3 da aggiornare")
        self.assertEqual(rows["Beta"]["error"], "il sito non risponde")
        self.assertNotIn(off, [r["site_id"] for r in st["results"]])
        self.assertEqual((a, b), tuple(sorted(r["site_id"] for r in st["results"])))

    async def test_updates_are_followed_site_by_site(self):
        a, b = await self.site("Alfa", upd_plugins=2, auto_update=True), await self.site("Beta", upd_plugins=1, auto_update=True)
        await self.site("A posto", auto_update=True)
        async with self.sessions() as s:
            out = await rsites.bulk_update_now(s)
        self.assertEqual(out["queued"], 2)
        st = await activity.status(self.redis, out["job"])
        self.assertEqual((st["op"], st["total"], st["waiting"]), ("update", 2, 2))
        # update_site scrive il suo stato a ogni passo, senza sapere di quale attivita' fa parte
        await activity.update_state(self.redis, a, "running", "aggiornamento in corso")
        st = await activity.status(self.redis, out["job"], results=False)
        self.assertEqual((st["running"], st["current"], st["done"]), (1, "Alfa", 0))
        await activity.update_state(self.redis, a, "done", "2 aggiornati")
        await activity.update_state(self.redis, b, "done", "1 aggiornato, 1 fallito", ok=False)
        st = await activity.status(self.redis, out["job"])
        rows = {r["site_name"]: r for r in st["results"]}
        self.assertEqual((st["done"], st["ok"], st["failed"], st["finished"]), (2, 1, 1, True))
        self.assertEqual((rows["Alfa"]["message"], rows["Beta"]["error"]), ("2 aggiornati", "1 aggiornato, 1 fallito"))
        # finito: un aggiornamento successivo dello stesso sito non riscrive l'attivita' chiusa
        await activity.update_state(self.redis, a, "running", "aggiornamento in corso")
        self.assertTrue((await activity.status(self.redis, out["job"]))["finished"])
        # un sito fuori da ogni attivita' non scrive niente e non da' errori
        await activity.update_state(self.redis, 999, "done", "x")

    async def test_second_package_for_the_same_site_is_closed_by_its_own_run(self):
        # 2.62.2: Porta all'ultima del parco con due prodotti sullo stesso sito. Il giro gia' partito
        # per il primo non chiude anche il secondo, il cui zip arriva dopo e lo installa il giro dopo
        a = await self.site("Vendolo", cms="joomla")
        first = await activity.start(self.redis, "package", [{"key": a, "site_id": a, "site_name": "Vendolo"}], name="TD Forms 1.1.4")
        await activity.follow_updates(self.redis, first["job"], [a])
        run1 = await activity.update_state(self.redis, a, "running", "aggiornamento in corso")
        second = await activity.start(self.redis, "package", [{"key": a, "site_id": a, "site_name": "Vendolo"}], name="TD SEO 1.2.20")
        await activity.follow_updates(self.redis, second["job"], [a])
        await activity.update_state(self.redis, a, "done", "1 aggiornato", jobs=run1)
        self.assertTrue((await activity.status(self.redis, first["job"]))["finished"])
        self.assertFalse((await activity.status(self.redis, second["job"]))["finished"])
        run2 = await activity.update_state(self.redis, a, "running", "aggiornamento in corso")
        self.assertEqual(run2, [second["job"]])
        await activity.update_state(self.redis, a, "done", "1 aggiornato", jobs=run2)
        self.assertTrue((await activity.status(self.redis, second["job"]))["finished"])

    async def test_a_waiting_run_does_not_hide_the_one_at_work(self):
        # 2.62.2: due attivita' sullo stesso sito. Il secondo giro aspetta il suo turno e lo scrive
        # ogni minuto: la riga del primo, che sta lavorando, restava "in coda" fino alla fine
        a = await self.site("Vendolo", cms="joomla")
        one = await activity.start(self.redis, "package", [{"key": a, "site_id": a, "site_name": "Vendolo"}], name="TD Forms 1.1.4")
        await activity.follow_updates(self.redis, one["job"], [a])
        run1 = await activity.update_state(self.redis, a, "running", "aggiornamento in corso")
        two = await activity.start(self.redis, "package", [{"key": a, "site_id": a, "site_name": "Vendolo"}], name="TD SEO 1.2.20")
        await activity.follow_updates(self.redis, two["job"], [a])
        await activity.update_state(self.redis, a, "waiting", "in attesa: su questo sito sta già girando un aggiornamento")
        st1, st2 = await activity.status(self.redis, one["job"]), await activity.status(self.redis, two["job"])
        self.assertEqual((st1["running"], st1["note"]), (1, "aggiornamento in corso"))
        self.assertEqual((st2["waiting"], st2["note"]), (1, "in attesa: su questo sito sta già girando un aggiornamento"))
        # aggiornamenti fatti: la riga si chiude subito, e il giro che aspetta non la riapre
        await activity.update_state(self.redis, a, "done", "1 aggiornato", jobs=run1)
        await activity.update_state(self.redis, a, "waiting", "in attesa: su questo sito sta già girando un aggiornamento")
        self.assertTrue((await activity.status(self.redis, one["job"]))["finished"])

    async def test_update_of_one_site_carries_its_name(self):
        a = await self.site("Alfa")
        async with self.sessions() as s:
            out = await rsites.bulk_update_selected(ids=[a], s=s)
        self.assertEqual((await activity.status(self.redis, out["job"]))["name"], "Alfa")

    async def test_align_takes_the_zip_and_starts_the_installs(self):
        top, low = await self.site("Avanti", cms="joomla"), await self.site("Indietro", cms="joomla")
        out = await rplugins.align({"cms": "joomla", "items": [
            {"type": "component", "slug": "com_tdforms", "name": "com_tdforms", "top": "1.1.3", "top_site_id": top, "top_site": "Avanti"},
            {"type": "plugin", "slug": "tdforms", "name": "System - TD Forms", "top": "1.1.3", "top_site_id": top, "top_site": "Avanti"},
            {"type": "plugin", "slug": "rotto", "name": "Rotto", "top": "2.0", "top_site_id": top, "top_site": "Avanti"},
            {"type": "", "slug": "senza tipo", "top_site_id": top}]})
        self.assertEqual(out["total"], 3)
        calls = []

        async def harvest(body, s):
            calls.append(body["slug"])
            if body["slug"] == "rotto":
                raise HTTPException(502, "Pacchetto non ottenuto da Avanti: Timeout")
            return {"id": 7, "name": "pkg_tdforms", "version": "1.1.3", "notes": "",
                    "covers": [{"kind": "component", "slug": "com_tdforms"}, {"kind": "plugin", "slug": "tdforms"}]}
        with patch.object(rpackages, "harvest_package", harvest), \
                patch.object(rpackages, "apply_package", AsyncMock(return_value={"queued": 1})):
            await worker.act_run(self.ctx, out["job"])
        self.assertEqual(calls, ["com_tdforms", "rotto"])                  # il plugin era gia' nello zip del pacchetto
        st = await activity.status(self.redis, out["job"])
        rows = {r["slug"]: r for r in st["results"]}
        self.assertEqual((st["op"], st["ok"], st["failed"], st["finished"]), ("align", 2, 1, True))
        self.assertEqual(rows["com_tdforms"]["message"], "1.1.3 preso da Avanti · avviato su 1 sito")
        self.assertEqual(rows["tdforms"]["message"], "compreso nello zip di pkg_tdforms 1.1.3")
        self.assertEqual(rows["rotto"]["error"], "Pacchetto non ottenuto da Avanti: Timeout")
        self.assertEqual(low, low)
        self.assertEqual([x["job"] for x in await activity.listing(self.redis)], [out["job"]])   # con un errore resta nella barra

        # tutto riuscito: esce dalla barra da sola, restano le installazioni che ha avviato
        ok = await rplugins.align({"cms": "joomla", "items": [
            {"type": "component", "slug": "com_tdforms", "name": "TD Forms", "top": "1.1.3", "top_site_id": top, "top_site": "Avanti"}]})
        with patch.object(rpackages, "harvest_package", harvest), \
                patch.object(rpackages, "apply_package", AsyncMock(return_value={"queued": 1})):
            await worker.act_run(self.ctx, ok["job"])
        self.assertNotIn(ok["job"], [x["job"] for x in await activity.listing(self.redis)])
        self.assertTrue((await activity.status(self.redis, ok["job"]))["finished"])               # il riquadro di Estensioni la legge ancora

        with self.assertRaises(HTTPException):
            await rplugins.align({"items": []})


class BarStyleTests(unittest.TestCase):
    def test_bar_does_not_restyle_the_row_buttons(self):
        # 2.62.1: la barra usava la classe .acts, che e' gia' quella dei pulsanti in fondo alle
        # righe delle tabelle: finivano fissi in basso a destra in ogni elenco
        import os
        import re
        css = open(os.path.join(os.path.dirname(__file__), "..", "api", "static", "sentinel", "sentinel.css"), encoding="utf-8").read()
        css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
        fixed = [sel for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css) if "position: fixed" in body or "position:fixed" in body]
        self.assertFalse([s for s in fixed if re.search(r"\.acts(?![\w-])", s)])
        self.assertTrue(any(".actbar" in s for s in fixed))


if __name__ == "__main__":
    unittest.main()
