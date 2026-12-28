"""Diario del sito (2.63.0): dopo un'operazione non riuscita Sentinel legge dal connettore dov'era
arrivata e lo dice nell'errore e nello storico."""
import json
import unittest
from unittest.mock import AsyncMock, patch

import test_screenshot_schedule as fixtures
from sqlalchemy import select

from app import connectors, journal, worker
from app.models import Extension, Site, UpdateHistory
from app.routers import history as rhistory


def entry(end="", ok=None, error="", at=1000, slug="joinchat", **kw):
    return {"id": "x", "op": "update", "type": "plugin", "slug": slug, "at": at, "end": end, "ok": ok, "error": error, "took": 6.1,
            "env": {"memory": "256M", "cron": None}, "steps": [[0, "richiesta arrivata al connettore", 40], [5.2, "sostituisco i file", 61]], **kw}


class ExplainTests(unittest.TestCase):
    def why(self, *entries, now=1010, age=60):
        d = {"now": now, "entries": list(entries)}
        return journal.explain(d, journal._entry(d, "plugin", "joinchat", age))

    def test_every_ending_has_its_sentence(self):
        self.assertIn("errore al passo «sostituisco i file»: Allowed memory", self.why(entry("fatal", False, "Allowed memory")))
        self.assertIn("si è chiuso senza errori", self.why(entry("exit", False)))
        self.assertIn("fermato dall'esterno", self.why(entry("")))
        self.assertIn("5.2 secondi dall'inizio, con 61 MB usati su 256M", self.why(entry("")))
        self.assertIn("era finita bene in 6.1 secondi", self.why(entry("done", True)))
        self.assertEqual("", self.why(entry("done", False, "no_package")))      # il motivo c'e' gia'
        e = entry("exit", False)
        e["steps"].append([5.3, "sito tolto dalla manutenzione lasciata a metà", 40])
        self.assertIn("«sostituisco i file»", self.why(e))
        self.assertIn("cron di WordPress", self.why(entry("", env={"memory": "1G", "cron": 3})))

    def test_an_old_or_other_operation_is_not_this_one(self):
        for e in (entry("fatal", False, "x", at=100), entry("fatal", False, "x", slug="altro")):
            self.assertIn("non c'è traccia della richiesta", self.why(e))

    def test_supported_only_by_new_connectors(self):
        for cms, v, ok in (("wp", "2.44.0", True), ("wp", "2.43.1", False), ("joomla", "1.47.0", True), ("joomla", "1.46.0", False), ("wp", "", False)):
            self.assertEqual(journal.supported(Site(id=1, cms=cms, connector_version=v)), ok, (cms, v))

    def test_long_error_keeps_the_reason_at_the_end(self):
        from app.errtext import clean_error
        out = clean_error("x" * 900 + " · Dal diario del sito: PHP è andato in errore: Allowed memory")
        self.assertTrue(out.endswith("… · Dal diario del sito: PHP è andato in errore: Allowed memory"), out)

    def test_big_log_is_cut_and_stays_valid(self):
        raw = journal.dump({"entry": entry(), "why": "x", "php": {"files": [], "lines": [{"at": 1, "text": "a" * 2000, "n": 1}] * 30}})
        self.assertLessEqual(len(raw), journal.MAX_JSON)
        self.assertEqual(len(journal.load(raw)["php"]["lines"]), 8)


class CycleTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await fixtures.SchedulerTests.asyncSetUp(self)

    async def asyncTearDown(self):
        await fixtures.SchedulerTests.asyncTearDown(self)

    async def cycle(self, res, fetch, version="2.44.0"):
        sid = await fixtures.SchedulerTests.add_site(self, status="ok", auto_update=True, cms="wp", connector_version=version)
        st = {"cms": "wp", "connector": version, "core": {"current": "7.2", "latest": "7.2", "update": False},
              "extensions": [{"type": "plugin", "name": "Joinchat", "slug": "joinchat", "current": "6.4.6", "new": "6.4.7", "update": True}]}
        with patch.object(connectors, "fetch_status", AsyncMock(return_value=st)), patch.object(worker, "_update_one", AsyncMock(return_value=res)), \
                patch.object(connectors, "fetch_journal", fetch), patch.object(worker, "_visual_shot", AsyncMock(return_value=None)), \
                patch.object(worker, "notify_dispatch", AsyncMock()) as notify, patch.object(worker, "_roll_monthly", AsyncMock()), patch.object(worker.asyncio, "sleep", AsyncMock()):
            await worker.update_site({"redis": self.redis}, sid, True)
        async with self.sessions() as s:
            row = (await s.execute(select(UpdateHistory).where(UpdateHistory.site_id == sid))).scalars().first()
            return row, notify, (await rhistory.list_history(site_id=sid, days=30, limit=10, s=s))

    async def test_failed_update_carries_the_reason_from_the_site(self):
        fetch = AsyncMock(return_value={"now": 1010, "entries": [entry("fatal", False, "Allowed memory size")], "php": {"files": ["error_log"], "lines": []}})
        row, notify, _h = await self.cycle({"ok": False, "error": "HTTP 502", "new": "", "busy": True}, fetch)
        self.assertTrue(row.error.startswith("HTTP 502 · Dal diario del sito: PHP è andato in errore"), row.error)
        self.assertEqual(json.loads(row.journal)["entry"]["error"], "Allowed memory size")
        failures = [c.args[1]["failures"] for c in notify.await_args_list if c.args[0] == "update_failed"][0]
        self.assertIn("Allowed memory size", failures[0]["error"])                 # anche nell'email

    async def test_unreadable_or_old_connector_leaves_the_error_as_it_was(self):
        for fetch, v in ((AsyncMock(side_effect=OSError("giu'")), "2.44.0"), (AsyncMock(), "2.43.1")):
            row, _n, _h = await self.cycle({"ok": False, "error": "HTTP 502", "new": "", "busy": True}, fetch, v)
            self.assertEqual((row.error, row.journal), ("HTTP 502", ""))
        fetch.assert_not_awaited()

    async def test_site_left_in_maintenance_is_read_again_later(self):
        fetch = AsyncMock(side_effect=connectors.SiteInMaintenance("503"))
        row, _n, _h = await self.cycle({"ok": False, "error": "HTTP 502", "new": "", "busy": True}, fetch)
        self.assertIn("rimasto in manutenzione", row.error)
        job = [j for j in await self.redis.queued_jobs() if j.function == "journal_later"]
        self.assertEqual([j.args for j in job], [(row.site_id, row.id, "plugin", "joinchat")])
        data = {"now": 1700, "entries": [entry("")], "php": {}}
        with patch.object(connectors, "fetch_journal", AsyncMock(return_value=data)):
            await worker.journal_later({"redis": self.redis}, *job[0].args)
        async with self.sessions() as s:
            row = await s.get(UpdateHistory, row.id)
        self.assertTrue(row.error.startswith("HTTP 502 · Dal diario del sito: PHP è stato fermato dall'esterno"), row.error)
        self.assertNotIn("manutenzione", row.error)
        self.assertTrue(row.journal)

    async def test_good_update_reads_nothing_and_second_attempt_says_why(self):
        fetch = AsyncMock(return_value={"now": 1010, "entries": [entry("done", True)], "php": {}})
        row, _n, _h = await self.cycle({"ok": True, "error": "", "new": "6.4.7"}, fetch)
        fetch.assert_not_awaited()
        self.assertEqual(row.journal, "")
        row, _n, _h = await self.cycle({"ok": True, "error": "", "new": "6.4.7", "retried": "il server del sito ha risposto HTTP 502"}, fetch)
        self.assertEqual(row.error, "riuscito al secondo tentativo; al primo il server del sito ha risposto HTTP 502")


if __name__ == "__main__":
    unittest.main()
