"""File del core confrontati con le impronte di wordpress.org (connettore WordPress 2.42+).

Il connettore manda "core_integrity" nello stato; Sentinel lo salva sul sito, lo mostra in
Panoramica, lo mette tra gli avvisi della dashboard quando ci sono file diversi e scrive una
riga nel Registro quando un sito passa a "file modificati" (o cambia l'elenco)."""
import json
import unittest
from unittest.mock import patch

import test_screenshot_schedule as fixtures
from sqlalchemy import select

from app import connectors
from app.models import EventLog, Extension, Site
from app.problems import site_problems
from app.routers import plugins as rplugins


def status(ci=None, exts=None):
    d = {"cms": "wp", "connector": "2.42.0", "core": {"current": "7.1.5", "latest": "7.1.5", "update": False},
         "extensions": exts or []}
    if ci is not None:
        d["core_integrity"] = ci
    return d


def ci(state, modified=(), extra=(), missing=()):
    return {"state": state, "checked": 1796050000, "version": "7.1.5", "locale": "it_IT", "sums_locale": "it_IT",
            "modified": list(modified), "extra": list(extra), "missing": list(missing),
            "n_modified": len(modified), "n_extra": len(extra), "n_missing": len(missing), "files": 3339, "error": ""}


class CoreIntegrityTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await fixtures.SchedulerTests.asyncSetUp(self)
        self.sid = await fixtures.SchedulerTests.add_site(self, status="ok", cms="wp")

    async def asyncTearDown(self):
        await fixtures.SchedulerTests.asyncTearDown(self)

    async def check(self, data):
        async def fetch(site, timeout=20.0, force=False):
            return data
        with patch.object(connectors, "fetch_status", fetch):
            async with self.sessions() as s:
                site = await s.get(Site, self.sid)
                await connectors.apply_status(s, site, force=True)
                await s.commit()
        async with self.sessions() as s:
            site = await s.get(Site, self.sid)
            logs = (await s.execute(select(EventLog).where(EventLog.category == "security"))).scalars().all()
            return site, logs

    async def test_clean_core_is_saved_without_log_or_warning(self):
        site, logs = await self.check(status(ci("ok", missing=["readme.html"])))
        self.assertEqual(site.core_integrity, "ok")
        self.assertIsNotNone(site.core_integrity_at)
        self.assertEqual(json.loads(site.core_integrity_info)["missing"], ["readme.html"])
        self.assertEqual(logs, [])
        self.assertEqual([p for p in site_problems(site) if p["kind"] == "core_files"], [])

    async def test_modified_files_go_to_the_log_once_and_to_the_dashboard(self):
        data = status(ci("modified", modified=["wp-includes/class-wp-query.php"], extra=["wp-includes/css/x-cache.php"]))
        site, logs = await self.check(data)
        self.assertEqual(site.core_integrity, "modified")
        self.assertEqual(len(logs), 1)
        self.assertIn("wp-includes/class-wp-query.php, wp-includes/css/x-cache.php", logs[0].message)
        probs = [p for p in site_problems(site) if p["kind"] == "core_files"]
        self.assertEqual(probs[0]["text"], "wp-includes/class-wp-query.php, wp-includes/css/x-cache.php")
        # stesso elenco al controllo dopo: niente seconda riga
        _site, logs = await self.check(data)
        self.assertEqual(len(logs), 1)
        # elenco cambiato: riga nuova
        _site, logs = await self.check(status(ci("modified", modified=["wp-login.php"])))
        self.assertEqual(len(logs), 2)

    async def test_old_connector_leaves_the_field_empty(self):
        site, _logs = await self.check(status())
        self.assertEqual(site.core_integrity, "")

    async def test_garbage_is_ignored(self):
        site, _logs = await self.check(status({"state": "boh"}))
        self.assertEqual(site.core_integrity, "")
        site, _logs = await self.check(status("non un dizionario"))
        self.assertEqual(site.core_integrity, "")

    async def test_many_files_are_counted_in_the_warning(self):
        files = [f"wp-admin/f{i}.php" for i in range(7)]
        site, _logs = await self.check(status(ci("modified", modified=files)))
        p = [p for p in site_problems(site) if p["kind"] == "core_files"][0]
        self.assertTrue(p["text"].endswith(" e altri 4"))


class FleetExtensionsTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await fixtures.SchedulerTests.asyncSetUp(self)

    async def asyncTearDown(self):
        await fixtures.SchedulerTests.asyncTearDown(self)

    async def test_behind_counts_for_dashboard_skip_locked_nolicense_and_offered_updates(self):
        # 2.61.0: Dashboard, cartelle ed elenco siti contano i prodotti non all'ultima del parco
        from app.models import AppSetting
        top = await fixtures.SchedulerTests.add_site(self, status="ok", cms="joomla")
        a = await fixtures.SchedulerTests.add_site(self, status="ok", cms="joomla")
        b = await fixtures.SchedulerTests.add_site(self, status="ok", cms="joomla")
        ext = lambda sid, slug, v, **kw: Extension(site_id=sid, type="component", name=slug, slug=slug, current_version=v, **kw)  # noqa: E731
        async with self.sessions() as s:
            (await s.get(Site, b)).locked_items = json.dumps(["component:com_bloccato"])
            s.add(AppSetting(key=rplugins.NOLICENSE_KEY, value=json.dumps(["joomla:component:com_senzalicenza"])))
            s.add_all([ext(top, x, "2.0") for x in ("com_tdseo", "com_bloccato", "com_senzalicenza", "com_proposto", "com_solo")])
            s.add_all([
                ext(a, "com_tdseo", "1.9"), ext(b, "com_tdseo", "1.9"),      # indietro su due siti
                ext(a, "com_solo", "1.0"),                                    # indietro su uno
                ext(b, "com_bloccato", "1.0"),                                # fermato col lucchetto: non conta
                ext(a, "com_senzalicenza", "1.0"),                            # "senza licenza": non conta
                ext(a, "com_proposto", "1.0", new_version="2.0", update_available=True),   # lo aggiorna il giro: non conta
            ])
            await s.commit()
        async with self.sessions() as s:
            out = await rplugins.behind(s)
        self.assertEqual(out["total"], 3)
        self.assertEqual(out["sites"], {str(a): 2, str(b): 1})
        self.assertEqual([(p["name"], p["sites"]) for p in out["products"]], [("com_tdseo", 2), ("com_solo", 1)])
        self.assertEqual(out["more"], 0)

    async def test_joomla_new_connector_does_not_merge_by_name_without_package(self):
        # 2.61.2: col connettore 1.46.0 chi non ha un pacchetto resta da solo (com_content e il
        # plugin content non sono un prodotto); con uno piu' vecchio si unisce per nome
        new = await fixtures.SchedulerTests.add_site(self, status="ok", cms="joomla")
        old = await fixtures.SchedulerTests.add_site(self, status="ok", cms="joomla")
        async with self.sessions() as s:
            (await s.get(Site, new)).connector_version = "1.46.0"
            (await s.get(Site, old)).connector_version = "1.45.0"
            for sid in (new, old):
                s.add_all([Extension(site_id=sid, type="component", name="com_content", slug="com_content", current_version="5.4"),
                           Extension(site_id=sid, type="plugin", name="content", slug="content", current_version="5.4"),
                           Extension(site_id=sid, type="plugin", name="tdforms", slug="tdforms", current_version="1", parent="pkg_tdforms"),
                           Extension(site_id=sid, type="package", name="TD Forms", slug="pkg_tdforms", current_version="1")])
            await s.commit()
        async with self.sessions() as s:
            rows = (await rplugins.fleet(s))["rows"]
        prod = lambda sid: sorted(r["product"] for r in rows if r["site_id"] == sid)  # noqa: E731
        self.assertEqual(prod(new), ["component:com_content", "plugin:content", "tdforms", "tdforms"])
        self.assertEqual(prod(old), ["content", "content", "tdforms", "tdforms"])

    async def test_joomla_package_counts_once_not_once_per_extension(self):
        # 2.61.1: com_tdforms, il plugin tdforms e pkg_tdforms contavano tre prodotti indietro
        top = await fixtures.SchedulerTests.add_site(self, status="ok", cms="joomla")
        a = await fixtures.SchedulerTests.add_site(self, status="ok", cms="joomla")     # connettore 1.46: dice il pacchetto
        b = await fixtures.SchedulerTests.add_site(self, status="ok", cms="joomla")     # connettore vecchio, senza la riga del pkg_
        wp = await fixtures.SchedulerTests.add_site(self, status="ok", cms="wp")
        wp2 = await fixtures.SchedulerTests.add_site(self, status="ok", cms="wp")
        def trio(sid, v, parent="", pkg=True, consent="2.0"):
            rows = [Extension(site_id=sid, type="component", name="com_tdforms", slug="com_tdforms", current_version=v, parent=parent),
                    Extension(site_id=sid, type="plugin", name="System - TD Forms", slug="tdforms", current_version=v, parent=parent),
                    # nome diverso dal pacchetto: lo lega solo il connettore nuovo
                    Extension(site_id=sid, type="plugin", name="TD Consent FAB", slug="tdconsentfab", current_version=consent,
                              parent="pkg_tdconsent" if parent else ""),
                    Extension(site_id=sid, type="package", name="TD Consent", slug="pkg_tdconsent", current_version=consent)]
            if pkg:
                rows.append(Extension(site_id=sid, type="package", name="TD Forms", slug="pkg_tdforms", current_version=v))
            return rows
        async with self.sessions() as s:
            s.add_all(trio(top, "1.1.2", "pkg_tdforms") + trio(a, "1.1.1", "pkg_tdforms", consent="1.0") + trio(b, "1.1.1", pkg=False))
            # WordPress: plugin e tema con lo stesso nome restano due prodotti
            s.add_all([Extension(site_id=wp, type=t, name="Astra", slug="astra", current_version="2.0") for t in ("plugin", "theme")])
            s.add_all([Extension(site_id=wp2, type=t, name="Astra", slug="astra", current_version="1.0") for t in ("plugin", "theme")])
            await s.commit()
        async with self.sessions() as s:
            out = await rplugins.behind(s)
            rows = (await rplugins.fleet(s))["rows"]
        self.assertEqual(sum(1 for r in rows if r["todo"] and r["site_id"] in (a, b)), 7)     # le righe restano tutte
        self.assertEqual(out["sites"], {str(a): 2, str(b): 1, str(wp2): 2})                  # TD Forms + TD Consent; TD Forms; plugin + tema
        self.assertEqual(out["total"], 5)
        self.assertEqual([(p["name"], p["sites"]) for p in out["products"]], [("TD Forms", 2), ("Astra", 1), ("Astra", 1)])
        self.assertEqual(out["more"], 1)

    async def test_rows_and_highest_version_in_the_fleet(self):
        a = await fixtures.SchedulerTests.add_site(self, status="ok", cms="wp")
        b = await fixtures.SchedulerTests.add_site(self, status="ok", cms="wp")
        off = await fixtures.SchedulerTests.add_site(self, status="ok", cms="wp")
        async with self.sessions() as s:
            (await s.get(Site, b)).locked_items = json.dumps(["plugin:elementor-pro"])
            (await s.get(Site, off)).enabled = False
            s.add_all([
                Extension(site_id=a, type="plugin", name="Elementor Pro", slug="elementor-pro", current_version="4.10.1"),
                Extension(site_id=b, type="plugin", name="Elementor Pro", slug="elementor-pro", current_version="4.9.3"),
                Extension(site_id=a, type="plugin", name="Yoast SEO", slug="wordpress-seo", current_version="28.6",
                          new_version="28.7", update_available=True),
                Extension(site_id=off, type="plugin", name="Elementor Pro", slug="elementor-pro", current_version="5.0"),
            ])
            await s.commit()
        async with self.sessions() as s:
            rows = (await rplugins.fleet(s))["rows"]
        by = {(r["site_id"], r["slug"]): r for r in rows}
        self.assertEqual(len(rows), 3)                                   # il sito spento non c'e'
        self.assertEqual(by[(a, "elementor-pro")]["top"], "4.10.1")      # 4.10 > 4.9, non in ordine alfabetico
        self.assertFalse(by[(a, "elementor-pro")]["behind"])
        self.assertTrue(by[(b, "elementor-pro")]["behind"])
        self.assertTrue(by[(b, "elementor-pro")]["locked"])
        self.assertEqual((by[(a, "wordpress-seo")]["update"], by[(a, "wordpress-seo")]["new"]), (True, "28.7"))

    async def test_joomla_same_element_in_different_folders_and_cms_majors_are_not_compared(self):
        # 30/11/2026: "Installer - YOOtheme" 1.0.7 segnato indietro rispetto a 5.0.56 (System - YOOtheme)
        j5a = await fixtures.SchedulerTests.add_site(self, status="ok", cms="joomla")
        j5b = await fixtures.SchedulerTests.add_site(self, status="ok", cms="joomla")
        j3 = await fixtures.SchedulerTests.add_site(self, status="ok", cms="joomla")
        async with self.sessions() as s:
            for sid, core in ((j5a, "5.4.1"), (j5b, "5.3.2"), (j3, "3.10.12")):
                (await s.get(Site, sid)).core_current = core
            s.add_all([
                Extension(site_id=j5a, type="plugin", name="System - YOOtheme", slug="yootheme", current_version="5.0.56"),
                Extension(site_id=j5a, type="plugin", name="Installer - YOOtheme", slug="yootheme", current_version="1.0.7"),
                Extension(site_id=j5b, type="plugin", name="Installer - YOOtheme", slug="yootheme", current_version="1.0.7"),
                Extension(site_id=j5a, type="library", name="Regular Labs Library", slug="regularlabs", current_version="23.5.9008"),
                Extension(site_id=j5b, type="library", name="Regular Labs Library", slug="regularlabs", current_version="23.2.18739"),
                Extension(site_id=j3, type="library", name="Regular Labs Library", slug="regularlabs", current_version="21.11.12685"),
            ])
            await s.commit()
        async with self.sessions() as s:
            rows = (await rplugins.fleet(s))["rows"]
        behind = sorted((r["site_id"], r["name"]) for r in rows if r["behind"])
        self.assertEqual(behind, [(j5b, "Regular Labs Library")])     # solo il vero ritardo tra siti Joomla 5


if __name__ == "__main__":
    unittest.main()


class PackageLockTests(unittest.IsolatedAsyncioTestCase):
    """Un pacchetto caricato in Sentinel aggiorna i siti piu' vecchi anche senza aggiornamento
    proposto, ma mai un elemento bloccato alla versione installata."""
    async def asyncSetUp(self):
        await fixtures.SchedulerTests.asyncSetUp(self)

    async def asyncTearDown(self):
        await fixtures.SchedulerTests.asyncTearDown(self)

    async def run_round(self, locked):
        from unittest.mock import AsyncMock
        from app import worker
        from app.models import Package
        sid = await fixtures.SchedulerTests.add_site(self, status="ok", auto_update=True, cms="wp")
        async with self.sessions() as s:
            if locked:
                (await s.get(Site, sid)).locked_items = json.dumps(["plugin:gp-premium"])
            s.add(Package(kind="plugin", slug="gp-premium", name="GP Premium", version="2.1.2", filename="x.zip", size=1))
            await s.commit()
        status = {"cms": "wp", "core": {"current": "7.1.5", "latest": "7.1.5", "update": False},
                  "extensions": [{"type": "plugin", "name": "GP Premium", "slug": "gp-premium",
                                  "current": "1.12.3", "new": "", "update": False}]}

        async def fetch(s, force=False, **kw):
            return status
        upd = AsyncMock(return_value={"ok": True, "error": "", "new": "2.1.2", "noop": False})
        with patch.object(connectors, "fetch_status", fetch), patch.object(worker, "_update_one", upd), \
             patch.object(worker, "_visual_shot", AsyncMock(return_value=None)), \
             patch.object(worker, "notify_dispatch", AsyncMock()), patch.object(worker.asyncio, "sleep", AsyncMock()):
            await worker._update_site({"redis": self.redis}, sid, True, {})
        return upd

    async def test_package_updates_an_older_site_without_announced_update(self):
        upd = await self.run_round(locked=False)
        self.assertEqual(upd.await_count, 1)
        self.assertEqual(upd.await_args.args[2], "gp-premium")

    async def test_package_never_touches_a_locked_item(self):
        upd = await self.run_round(locked=True)
        self.assertEqual(upd.await_count, 0)
