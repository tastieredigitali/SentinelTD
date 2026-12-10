"""Sostituzione in blocco di un'estensione (2.59.0).

Dove il nuovo si installa, il vecchio viene disattivato (o cancellato se richiesto). Un connettore
che non conosce keep=1 cancellerebbe il vecchio coi suoi dati: a quello la richiesta non parte."""
import json
import unittest
from unittest.mock import AsyncMock, patch

import httpx

import test_screenshot_schedule as fixtures  # noqa: F401  (ambiente di prova)
from app.models import Extension, Site
from app.routers import install


def site(ver="2.43.0", cms="wp"):
    return Site(id=991, name="Prova", url="https://prova.example", cms=cms, token="t", connector_version=ver)


OLD = {"type": "plugin", "slug": "old-plugin", "delete": False}
NEW = {"ok": True, "slug": "td-new", "type": "plugin", "new": "1.2.0"}


class ReplaceTests(unittest.IsolatedAsyncioTestCase):
    async def test_connettore_vecchio_non_viene_chiamato(self):
        with patch.object(install, "site_client", side_effect=AssertionError("nessuna chiamata")):
            for cms, ver in (("wp", "2.42.2"), ("joomla", "1.43.3"), ("wp", "")):
                r = await install._uninstall_one(site(ver, cms), "plugin", "old-plugin", keep=True)
                self.assertFalse(r["ok"])
                self.assertIn("non sa disattivare", r["error"])

    async def test_keep_arriva_al_connettore(self):
        seen = []

        def handler(request: httpx.Request):
            seen.append(json.loads(request.content)["keep"] if request.content else request.url.params["keep"])
            return httpx.Response(200, json={"ok": True, "deactivated": True, "removed": False})

        client = lambda s, **kw: httpx.AsyncClient(transport=httpx.MockTransport(handler))  # noqa: E731
        with patch.object(install, "site_client", client):
            r = await install._uninstall_one(site(), "plugin", "old-plugin", keep=True)
            await install._uninstall_one(site(), "plugin", "old-plugin")
            await install._uninstall_one(site("1.44.0", "joomla"), "plugin", "old", keep=True)
        self.assertTrue(r["ok"] and r["deactivated"] and not r["removed"])
        self.assertEqual(seen, ["1", "0", "1"])

    async def test_esito_del_sito(self):
        un = AsyncMock(return_value={"ok": True})
        with patch.object(install, "_uninstall_one", un):
            r = await install.retire_old(site(), NEW, OLD)
            self.assertTrue(r["ok"])
            self.assertEqual(r["message"], "nuovo installato · 1.2.0; vecchio disattivato")
            self.assertEqual(un.await_args.kwargs, {"keep": True})
            r = await install.retire_old(site(), NEW, {**OLD, "delete": True})
            self.assertIn("vecchio cancellato", r["message"])
            self.assertEqual(un.await_args.kwargs, {"keep": False})
            # lo zip e' lo stesso plugin: non si spegne quello appena installato
            un.reset_mock()
            r = await install.retire_old(site(), {**NEW, "slug": "Old-Plugin"}, OLD)
            self.assertTrue(r["ok"])
            un.assert_not_awaited()
        with patch.object(install, "_uninstall_one", AsyncMock(return_value={"ok": False, "error": "HTTP 500"})):
            r = await install.retire_old(site(), NEW, OLD)
            self.assertFalse(r["ok"])
            self.assertIn("il vecchio non è stato disattivato: HTTP 500", r["error"])
        with patch.object(install, "_uninstall_one", AsyncMock(return_value={"ok": True, "queued": True})):
            r = await install.retire_old(site(), NEW, OLD)
            self.assertIn("in coda", r["message"])

    def test_joomla_niente_mu_plugins(self):
        """2.59.2: il consiglio "guarda in wp-content/mu-plugins" e' solo per WordPress."""
        from app.routers import connectors as rconn
        wp, jm = site(), site("1.43.3", "joomla")
        wp._keep_why = jm._keep_why = "già installato"
        self.assertIn("mu-plugins", rconn.keep_hint(wp))
        self.assertNotIn("wp-content", rconn.keep_hint(jm))
        self.assertIn("Check ora", rconn.keep_hint(jm))
        jm._keep_why = "da ricontrollare"
        self.assertEqual(rconn.keep_hint(jm), rconn.KEEP_HINTS["da ricontrollare"])


class ReplaceTargetsTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await fixtures.SchedulerTests.asyncSetUp(self)

    async def asyncTearDown(self):
        await fixtures.SchedulerTests.asyncTearDown(self)

    async def test_solo_i_siti_che_hanno_il_vecchio(self):
        from fastapi import HTTPException
        async with self.sessions() as s:
            for i, cms in ((1, "wp"), (2, "wp"), (3, "joomla")):
                s.add(Site(id=i, name=f"S{i}", url=f"https://s{i}.example", cms=cms, token="t"))
            s.add(Extension(site_id=1, type="plugin", slug="old-plugin", name="Old"))
            s.add(Extension(site_id=2, type="plugin", slug="altro", name="Altro"))
            s.add(Extension(site_id=3, type="plugin", slug="old-plugin", name="Old"))
            await s.commit()
            pkg = type("Up", (), {"filename": "td-new.zip", "read": AsyncMock(return_value=b"zip")})()
            start = AsyncMock(return_value={"job": "x"})
            with patch.object(install, "start_install_job", start):
                await install.mass_replace(package=pkg, cms="wp", kind="plugin", activate=True, site_ids="1,2,3",
                                           old_type="plugin", old_slug="old-plugin", delete_old=False, s=s)
                self.assertEqual([t.id for t in start.await_args.args[0]], [1])
                self.assertEqual(start.await_args.kwargs["replace"], {"type": "plugin", "slug": "old-plugin", "delete": False})
                for slug, ids in (("old-plugin", "2"), ("td-panopticon", "1")):   # nessuno lo ha / il connettore
                    with self.assertRaises(HTTPException):
                        await install.mass_replace(package=pkg, cms="wp", kind="plugin", activate=True, site_ids=ids,
                                                   old_type="plugin", old_slug=slug, delete_old=False, s=s)

    async def test_senza_licenza_non_e_un_problema(self):
        """2.59.1: un fallito segnato "senza licenza" non compare tra i problemi del sito."""
        from datetime import datetime, timezone
        from app.models import AppSetting
        from app.problems import failed_by_site
        async with self.sessions() as s:
            s.add(Site(id=1, name="S1", url="https://s1.example", cms="wp", token="t"))
            now = datetime.now(timezone.utc)
            s.add(Extension(site_id=1, type="plugin", slug="gp-premium", name="GP Premium", update_failed_at=now))
            s.add(Extension(site_id=1, type="plugin", slug="altro", name="Altro", update_failed_at=now))
            await s.commit()
            self.assertEqual(sorted((await failed_by_site(s))[1]), ["Altro", "GP Premium"])
            s.add(AppSetting(key="nolicense_items", value='["wp:plugin:gp-premium"]'))
            await s.commit()
            self.assertEqual(await failed_by_site(s), {1: ["Altro"]})
            self.assertEqual(await failed_by_site(s, [1]), {1: ["Altro"]})


if __name__ == "__main__":
    unittest.main()
