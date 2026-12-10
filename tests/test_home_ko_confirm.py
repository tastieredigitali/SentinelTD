"""Ripristino automatico (2.59.3): una home "ko" si riguarda prima di crederci."""
import unittest
from unittest.mock import AsyncMock, patch

import test_screenshot_schedule as fixtures  # noqa: F401  (ambiente di prova)
from app import worker
from app.models import Site

BEFORE = {"http_status": 200}
KO = {"http_status": 500}
OK = {"http_status": 200}
SITE = Site(id=7, name="Anip", url="https://anip.example", cms="wp", token="t")


class ConfirmKoTests(unittest.IsolatedAsyncioTestCase):
    async def run_with(self, shots, visual=None):
        visual = visual or worker._visual_verdict(BEFORE, KO, None)
        shot = AsyncMock(side_effect=shots)
        with patch.object(worker, "_visual_shot", shot), patch.object(worker, "_visual_compare", AsyncMock(return_value=None)), \
                patch.object(worker.asyncio, "sleep", AsyncMock()) as sleep:
            after, verdict = await worker._confirm_home_ko(SITE, BEFORE, KO, visual, 0.0, 30)
        return after, verdict, shot.await_count, [c.args[0] for c in sleep.await_args_list]

    async def test_errore_di_un_momento_non_e_ko(self):
        after, verdict, shots, sleeps = await self.run_with([OK])
        self.assertEqual((verdict["status"], after, shots, sleeps), ("ok", OK, 1, [30]))

    async def test_torna_su_alla_seconda(self):
        _, verdict, shots, _ = await self.run_with([KO, OK])
        self.assertEqual((verdict["status"], shots), ("ok", 2))

    async def test_resta_in_errore_dopo_due_riguardate(self):
        _, verdict, shots, sleeps = await self.run_with([KO, KO, OK])
        self.assertEqual((verdict["status"], shots, sleeps), ("ko", 2, [30, 30]))

    async def test_chi_non_e_ko_non_si_riguarda(self):
        v = {"status": "warn", "diff": 12.0, "message": "cambiata"}
        after, verdict, shots, sleeps = await self.run_with([OK], visual=v)
        self.assertEqual((verdict, after, shots, sleeps), (v, KO, 0, []))


if __name__ == "__main__":
    unittest.main()
