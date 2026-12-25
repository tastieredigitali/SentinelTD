"""Porta all'ultima del parco anche per Joomla (2.60.0, connettore 1.45.0).

Su Joomla lo zip si ricostruisce dal sito che ha la versione piu' alta. Un pacchetto (pkg_)
aggiorna in un colpo tutte le sue estensioni: in Pacchetti e' uno zip solo, e su ogni sito
rimasto indietro si installa una volta sola."""
import io
import json
import tempfile
import unittest
import zipfile
from unittest.mock import AsyncMock, patch

import test_screenshot_schedule as fixtures
from fastapi import HTTPException
from sqlalchemy import select

from app import connectors, worker
from app.models import Package, Site, UpdateHistory
from app.routers import packages


def z(files: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zz:
        for name, data in files.items():
            zz.writestr(name, data)
    return buf.getvalue()


def plugin_zip(version="1.2.19", element="demo"):
    return z({f"{element}.xml": f'<?xml version="1.0"?><extension type="plugin" group="system"><name>plg_system_{element}</name>'
                                f'<version>{version}</version><files><filename plugin="{element}">{element}.php</filename></files></extension>',
              f"{element}.php": "<?php"})


def pkg_zip(version="1.2.19"):
    com = z({"demo.xml": f'<?xml version="1.0"?><extension type="component"><name>Demo</name><version>{version}</version></extension>',
             "admin/x.php": "<?php"})
    return z({"pkg_demo.xml": f'<?xml version="1.0"?><extension type="package"><name>Demo Suite</name><packagename>demo</packagename>'
                              f'<version>{version}</version><files folder="packages"><file type="component" id="com_demo">com_demo.zip</file>'
                              '<file type="plugin" id="demo" group="system">plg_demo.zip</file></files></extension>',
              "packages/com_demo.zip": com, "packages/plg_demo.zip": plugin_zip(version)})


def status(versions: dict):
    return {"cms": "joomla", "core": {"current": "5.4.12", "latest": "5.4.12", "update": False},
            "extensions": [{"type": t, "name": sl, "slug": sl, "current": v, "new": "", "update": False}
                           for (t, sl), v in versions.items()]}


class ZipTests(unittest.TestCase):
    def test_pacchetto_e_le_sue_estensioni(self):
        meta = packages.read_zip(pkg_zip())
        self.assertEqual((meta["cms"], meta["kind"], meta["slug"], meta["version"]), ("joomla", "package", "pkg_demo", "1.2.19"))
        self.assertEqual(meta["covers"], [["package", "pkg_demo", "1.2.19"], ["component", "com_demo", "1.2.19"], ["plugin", "demo", "1.2.19"]])

    def test_estensione_singola_anche_dentro_una_cartella(self):
        self.assertEqual(packages.read_zip(plugin_zip("2.0"))["covers"], [["plugin", "demo", "2.0"]])
        inner = zipfile.ZipFile(io.BytesIO(plugin_zip("2.0")))
        boxed = z({"plg_demo_v2/" + n: inner.read(n) for n in inner.namelist()})
        # con una cartella sola WordPress non lo riconosce (niente intestazione): resta Joomla
        self.assertEqual(packages.read_zip(boxed)["covers"], [["plugin", "demo", "2.0"]])

    def test_wordpress_resta_wordpress(self):
        wp = z({"td-popup/td-popup.php": "<?php\n/*\n * Plugin Name: TD Popup\n * Version: 3.1\n */\n"})
        meta = packages.read_zip(wp)
        self.assertEqual((meta["cms"], meta["kind"], meta["slug"], meta["covers"]), ("wp", "plugin", "td-popup", []))

    def test_zip_che_non_e_ne_wordpress_ne_joomla(self):
        with self.assertRaises(ValueError):
            packages.read_zip(z({"a/b.txt": "x"}))
        with self.assertRaises(ValueError):   # lo zip dentro il pacchetto manca
            packages.read_zip(z({"pkg_x.xml": '<extension type="package"><packagename>x</packagename><version>1</version>'
                                              '<files><file type="plugin" id="a">a.zip</file></files></extension>'}))


class JoomlaPackageTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await fixtures.SchedulerTests.asyncSetUp(self)
        self.dir = tempfile.TemporaryDirectory()
        self.pdir = patch.object(packages, "PACKAGES_DIR", self.dir.name)
        self.pdir.start()

    async def asyncTearDown(self):
        self.pdir.stop()
        self.dir.cleanup()
        await fixtures.SchedulerTests.asyncTearDown(self)

    async def harvest(self, sid, kind, slug, data):
        async with self.sessions() as s:
            with patch.object(connectors, "fetch_package", AsyncMock(return_value=(data, "1.2.19", "lingua de-DE lasciata fuori"))):
                return await packages.harvest_package({"site_id": sid, "kind": kind, "slug": slug}, s)

    async def test_si_chiede_il_componente_arriva_il_pacchetto(self):
        sid = await fixtures.SchedulerTests.add_site(self, cms="joomla")
        out = await self.harvest(sid, "component", "com_demo", pkg_zip())
        self.assertEqual((out["cms"], out["kind"], out["slug"], out["version"], out["notes"]),
                         ("joomla", "package", "pkg_demo", "1.2.19", "lingua de-DE lasciata fuori"))
        self.assertIn({"kind": "plugin", "slug": "demo", "version": "1.2.19"}, out["covers"])
        # preso di nuovo (dal plugin): stesso pacchetto, non un doppione
        await self.harvest(sid, "plugin", "demo", pkg_zip("1.2.20"))
        async with self.sessions() as s:
            rows = (await s.execute(select(Package))).scalars().all()
        self.assertEqual([(p.cms, p.slug, p.version) for p in rows], [("joomla", "pkg_demo", "1.2.20")])

    async def test_un_altro_prodotto_al_posto_di_quello_chiesto_e_rifiutato(self):
        sid = await fixtures.SchedulerTests.add_site(self, cms="joomla")
        with self.assertRaises(HTTPException) as cm:
            await self.harvest(sid, "component", "com_altro", pkg_zip())
        self.assertEqual(cm.exception.status_code, 422)
        async with self.sessions() as s:
            self.assertEqual((await s.execute(select(Package))).scalars().all(), [])

    async def test_pacchetto_wordpress_e_joomla_con_lo_stesso_nome_non_si_pestano(self):
        async with self.sessions() as s:
            await packages._store_package(s, z({"demo/demo.php": "<?php\n/*\n * Plugin Name: Demo\n * Version: 9.0\n */\n"}))
            await packages._store_package(s, plugin_zip("2.0"))
            rows = (await s.execute(select(Package).order_by(Package.cms))).scalars().all()
        self.assertEqual([(p.cms, p.kind, p.slug, p.version) for p in rows], [("joomla", "plugin", "demo", "2.0"), ("wp", "plugin", "demo", "9.0")])

    async def cycle(self, versions, locked=None):
        sid = await fixtures.SchedulerTests.add_site(self, status="ok", auto_update=True, cms="joomla",
                                                     locked_items=json.dumps(locked or []))
        wp = await fixtures.SchedulerTests.add_site(self, status="ok", cms="wp", url="https://wp.example.test")
        async with self.sessions() as s:
            await packages._store_package(s, pkg_zip())
            pkg = (await s.execute(select(Package))).scalars().one()
            pending = await packages._pending_for(s, pkg)
        self.assertEqual(wp and [e for e in pending if e.site_id == wp], [])
        install = AsyncMock(return_value={"ok": True, "error": "", "new": "1.2.19"})
        update_one = AsyncMock()
        with patch.object(connectors, "fetch_status", AsyncMock(return_value=status(versions))), \
             patch.object(worker, "_install_package", install), patch.object(worker, "_update_one", update_one), \
             patch.object(worker, "_visual_shot", AsyncMock(return_value=None)), \
             patch.object(worker, "notify_dispatch", AsyncMock(return_value={})), \
             patch.object(worker.asyncio, "sleep", AsyncMock()):
            outcome = {}
            await worker._update_site({"redis": self.redis}, sid, True, outcome)
        async with self.sessions() as s:
            hist = (await s.execute(select(UpdateHistory).order_by(UpdateHistory.id))).scalars().all()
        return install, update_one, hist, outcome

    async def test_sito_indietro_una_sola_installazione_per_tutto_il_pacchetto(self):
        old = {("package", "pkg_demo"): "1.2.18", ("component", "com_demo"): "1.2.18", ("plugin", "demo"): "1.2.18"}
        install, update_one, hist, outcome = await self.cycle(old)
        self.assertEqual(install.await_count, 1)
        update_one.assert_not_awaited()          # Joomla non propone niente: non gli si chiede di aggiornare
        self.assertEqual([(h.slug, h.from_version, h.to_version, h.ok) for h in hist], [("pkg_demo", "1.2.18", "1.2.19", True)])

    async def test_etichetta_del_pacchetto_ferma_ma_componente_indietro(self):
        # come Balbooa: il pkg_ dichiara sempre la stessa versione, il componente no
        old = {("package", "pkg_demo"): "1.2.19", ("component", "com_demo"): "1.2.18", ("plugin", "demo"): "1.2.19"}
        install, _u, hist, _o = await self.cycle(old)
        self.assertEqual(install.await_count, 1)
        self.assertEqual([(h.slug, h.from_version, h.to_version) for h in hist], [("com_demo", "1.2.18", "1.2.19")])

    async def test_gia_alla_versione_o_bloccato_non_si_tocca(self):
        new = {("package", "pkg_demo"): "1.2.19", ("component", "com_demo"): "1.2.19", ("plugin", "demo"): "1.2.19"}
        install, _u, hist, _o = await self.cycle(new)
        self.assertEqual((install.await_count, hist), (0, []))

    async def test_una_sua_estensione_bloccata_ferma_tutto_il_pacchetto(self):
        old = {("package", "pkg_demo"): "1.2.18", ("component", "com_demo"): "1.2.18", ("plugin", "demo"): "1.2.18"}
        install, _u, hist, _o = await self.cycle(old, locked=["plugin:demo"])
        self.assertEqual((install.await_count, hist), (0, []))


class FetchTests(unittest.IsolatedAsyncioTestCase):
    async def test_connettore_joomla_vecchio_risponde_con_lo_stato(self):
        import httpx
        site = Site(id=1, name="J", url="https://j.example.test", cms="joomla", token="t")

        def handler(request):
            self.assertEqual(request.url.params["task"], "package")
            return httpx.Response(200, json={"success": True, "data": [{"cms": "joomla", "extensions": []}]})
        real = connectors.site_client
        with patch.object(connectors, "site_client", lambda s, **kw: real(s, transport=httpx.MockTransport(handler), **kw)):
            with self.assertRaises(connectors.ConnectorTooOld):
                await connectors.fetch_package(site, "component", "com_demo", 10_000_000)


if __name__ == "__main__":
    unittest.main()
