"""Giri di aggiornamento: uno alla volta per sito, pacchetto sostituito durante il giro e pausa
per i prodotti a licenza che il produttore non consegna (casi del 30/11/2026)."""
import asyncio
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import test_screenshot_schedule as fixtures

from app import connectors, worker
from app.models import Extension, Package, Site


class OneRoundPerSiteTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await fixtures.SchedulerTests.asyncSetUp(self)

    async def asyncTearDown(self):
        await fixtures.SchedulerTests.asyncTearDown(self)

    async def test_second_round_on_the_same_site_waits(self):
        # Geb Informatica: due giri insieme aggiornavano due volte TD Popup
        sid = await fixtures.SchedulerTests.add_site(self, status="ok", auto_update=True, cms="wp")
        started, release = asyncio.Event(), asyncio.Event()
        runs = []

        async def slow(ctx, site_id, manual, outcome):
            runs.append(site_id)
            started.set()
            await release.wait()

        self.redis.enqueue_job = AsyncMock()
        with patch.object(worker, "_update_site", slow):
            first = asyncio.create_task(worker.update_site({"redis": self.redis, "job_id": "a"}, sid, True))
            await started.wait()
            await worker.update_site({"redis": self.redis, "job_id": "b"}, sid, True)
            self.assertEqual(runs, [sid])                                   # il secondo non e' partito
            self.redis.enqueue_job.assert_awaited_once_with("update_site", sid, True, _defer_by=worker.SITE_LOCK_RETRY)
            release.set()
            await first
            # finito il primo, il blocco e' tolto: un giro nuovo parte
            await worker.update_site({"redis": self.redis, "job_id": "c"}, sid, True)
        self.assertEqual(runs, [sid, sid])

    async def test_a_failing_round_releases_the_site(self):
        sid = await fixtures.SchedulerTests.add_site(self, status="ok", auto_update=True, cms="wp")
        with patch.object(worker, "_update_site", AsyncMock(side_effect=RuntimeError("boom"))):
            with self.assertRaises(RuntimeError):
                await worker.update_site({"redis": self.redis, "job_id": "a"}, sid, False)
        self.assertIsNone(await self.redis.get(f"upd:site:{sid}"))


class ReplacedPackageTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await fixtures.SchedulerTests.asyncSetUp(self)

    async def asyncTearDown(self):
        await fixtures.SchedulerTests.asyncTearDown(self)

    async def test_install_uses_the_new_file_when_the_old_one_was_replaced(self):
        d = tempfile.mkdtemp()
        with open(os.path.join(d, "plugin-td-popup-new.zip"), "wb") as f:
            f.write(b"ZIP-NUOVO")
        async with self.sessions() as s:
            s.add(Package(kind="plugin", slug="td-popup", name="TD Popup", version="1.0.4", filename="plugin-td-popup-new.zip", size=9))
            await s.commit()
        old = Package(kind="plugin", slug="td-popup", name="TD Popup", version="1.0.4", filename="plugin-td-popup-31c00857.zip", size=9)
        inst = AsyncMock(return_value={"ok": True, "new": "1.0.4"})
        with patch("app.routers.packages.PACKAGES_DIR", d), patch("app.routers.install._install_one", inst):
            res = await worker._install_package(Site(id=1, name="Geb", url="https://g.example", cms="wp", token="t"), old)
        self.assertTrue(res["ok"])
        self.assertEqual(inst.await_args.args[1], b"ZIP-NUOVO")


class NoLicensePauseTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await fixtures.SchedulerTests.asyncSetUp(self)

    async def asyncTearDown(self):
        await fixtures.SchedulerTests.asyncTearDown(self)

    async def round(self, failed_ago, package=None, offered="2.5.6", manual=True, nolicense=False):
        sid = await fixtures.SchedulerTests.add_site(self, status="ok", auto_update=True, cms="wp")
        async with self.sessions() as s:
            if nolicense:
                from app.models import AppSetting
                s.add(AppSetting(key="nolicense_items", value='["wp:plugin:gp-premium"]'))
            if package:
                s.add(Package(kind="plugin", slug="gp-premium", name="GP Premium", version=package, filename="x.zip", size=1))
            await s.commit()
        status = {"cms": "wp", "core": {"current": "7.1.5", "latest": "7.1.5", "update": False},
                  "extensions": [{"type": "plugin", "name": "GP Premium", "slug": "gp-premium",
                                  "current": "2.1.2", "new": offered, "update": True}]}

        async def fetch(site, force=False, **kw):
            return status
        # primo giro: lo stato arriva e si salva; poi si segna il fallimento "a mano"
        with patch.object(connectors, "fetch_status", fetch):
            async with self.sessions() as s:
                await connectors.apply_status(s, await s.get(Site, sid), force=True)
                await s.commit()
        async with self.sessions() as s:
            from sqlalchemy import select
            e = (await s.execute(select(Extension).where(Extension.site_id == sid))).scalars().first()
            e.update_manual = True
            e.update_failed_version = "2.5.6"
            e.update_failed_at = fixtures.NOW - failed_ago      # il worker gira all'ora fissa dei test
            await s.commit()
        upd = AsyncMock(return_value={"ok": False, "manual": True, "reason": "no_package", "error": "x", "new": "2.5.6"})
        with patch.object(connectors, "fetch_status", fetch), patch.object(worker, "_update_one", upd), \
             patch.object(worker, "_install_package", AsyncMock(return_value={"ok": True, "new": package or ""})), \
             patch.object(worker, "_visual_shot", AsyncMock(return_value=None)), \
             patch.object(worker, "notify_dispatch", AsyncMock()), patch.object(worker.asyncio, "sleep", AsyncMock()):
            await worker._update_site({"redis": self.redis}, sid, manual, {})
        return upd

    async def test_not_retried_even_with_update_all(self):
        self.assertEqual((await self.round(timedelta(hours=2))).await_count, 0)

    async def test_retried_after_seven_days(self):
        self.assertEqual((await self.round(timedelta(days=8))).await_count, 1)

    async def test_retried_when_another_version_comes_out(self):
        self.assertEqual((await self.round(timedelta(hours=2), offered="2.5.7")).await_count, 1)

    async def test_marked_without_license_is_never_retried(self):
        # segnato "senza licenza" in Estensioni: neanche dopo 7 giorni ne' con una versione nuova
        self.assertEqual((await self.round(timedelta(days=30), offered="2.5.7", nolicense=True)).await_count, 0)

    async def test_marked_without_license_still_takes_a_newer_package(self):
        self.assertEqual((await self.round(timedelta(days=30), package="2.5.6", nolicense=True)).await_count, 1)

    async def test_nolicense_toggle_endpoint(self):
        from app.routers import plugins as rp
        async with self.sessions() as s:
            self.assertEqual(await rp.nolicense_toggle({"cms": "wp", "type": "plugin", "slug": "gp-premium"}, s), ["wp:plugin:gp-premium"])
        async with self.sessions() as s:
            self.assertEqual(await rp.nolicense_toggle({"cms": "wp", "type": "plugin", "slug": "gp-premium", "on": False}, s), [])

    async def test_retried_when_a_newer_package_is_loaded(self):
        self.assertEqual((await self.round(timedelta(hours=2), package="2.5.6")).await_count, 1)


if __name__ == "__main__":
    unittest.main()
