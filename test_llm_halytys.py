"""LLM-virhe erotetaan aidosta "ei ehdotusta" -tilasta (tulos["syy"]), ja paivaajo halyttaa Telegramiin enintaan kerran vuorokaudessa."""
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from datetime import date, timedelta
from unittest import mock

import config
import db
import llm
import notify
import paiva
import salkku
import tapahtumat
from test_k2 import luo_kanta, D, D_MS, PV
from test_k4 import ENV, SYM, valemalli


def paatos(sal, p):
    r = sal.execute("SELECT rajaukset, hylatty FROM paatokset WHERE paiva=?", (p.isoformat(),)).fetchone()
    return json.loads(r[0]), r[1]


class SyyTesti(unittest.TestCase):
    def setUp(self):
        self.mk = luo_kanta(SYM, paivia=140, loppu_ms=D_MS + PV)
        self.sal = salkku.avaa(":memory:")
        self._s = config.SYMBOLIT
        config.SYMBOLIT = SYM

    def tearDown(self):
        config.SYMBOLIT = self._s

    def test_llm_virhe_kirjataan_omana_syynaan(self):
        t = paiva.aja_paiva(D, "m", self.mk, self.sal, ENV, valemalli([llm.LLMVirhe("URLError")]))
        self.assertEqual(t["sim"]["kaupat"], [])
        self.assertEqual(t["syy"], "LLM-virhe")
        self.assertEqual(t["virhe"], "LLMVirhe: URLError")

    def test_aito_ei_ehdotusta_sailyy(self):
        t = paiva.aja_paiva(D, "m", self.mk, self.sal, ENV, valemalli(['{"en_tieda": true, "syy": "epaselva"}']))
        self.assertIsNone(t["syy"])
        self.assertIsNone(t["virhe"])
        huom, _ = paatos(self.sal, D)
        self.assertTrue(any("EI KAUPPOJA: ei ehdotusta" in h for h in huom), huom)

    def test_kelvoton_vastaus_on_eri_syy(self):
        t = paiva.aja_paiva(D, "m", self.mk, self.sal, ENV, valemalli(["en osaa"]))
        self.assertEqual(t["syy"], "LLM-vastausvirhe")


class MainHalytysTesti(unittest.TestCase):
    """Kulkee paiva.main():n kautta: kaksi kiinni kurottavaa paivaa, LLM kaatuu URLErroriin."""

    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        mk = luo_kanta(SYM, paivia=140, loppu_ms=D_MS + PV)
        self.mk_polku = os.path.join(self.d.name, "markkina.db")
        kohde = sqlite3.connect(self.mk_polku)
        mk.backup(kohde)
        kohde.close()
        self.sal_polku = os.path.join(self.d.name, "salkku.db")
        sal = salkku.avaa(self.sal_polku)
        salkku._aseta(sal, "viimeisin_paiva", (D - timedelta(days=2)).isoformat())
        salkku._aseta(sal, "aloituspaiva", (D - timedelta(days=2)).isoformat())
        sal.close()
        self.env = os.path.join(self.d.name, "llm.env")
        with open(self.env, "w") as f:
            f.write("LLM_BASE_URL=http://testi.invalid/v1\nLLM_API_KEY=testiarvo\n")
        self.viestit = []

    def tearDown(self):
        self.d.cleanup()

    def aja(self, tanaan, http=None):
        argv = ["paiva.py", "--malli", "flash", "--salkku-db", self.sal_polku, "--llm-env", self.env,
                "--tg-env", os.path.join(self.d.name, "ei_ole.env")]
        http = http or mock.Mock(side_effect=llm.LLMVirhe("URLError"))
        with mock.patch.object(sys, "argv", argv), mock.patch.object(config, "DB_POLKU", self.mk_polku), \
                mock.patch.object(config, "SYMBOLIT", SYM), mock.patch("llm._http_post", http), \
                mock.patch.object(tapahtumat, "POLKU", os.path.join(self.d.name, "t.jsonl")), \
                mock.patch.object(paiva, "_tanaan", return_value=tanaan), \
                mock.patch.object(notify, "laheta", side_effect=lambda m, e, hae=None: self.viestit.append(m) or True), \
                mock.patch("builtins.print"):
            return paiva.main()

    def halytykset(self):
        return [m for m in self.viestit if m.startswith("Kauppatiimi HALYTYS")]

    def test_yksi_halytys_vuorokaudessa(self):
        self.assertEqual(self.aja(date(2026, 12, 14)), 1)
        h = self.halytykset()
        self.assertEqual(len(h), 1, self.viestit)   # kaksi epaonnistunutta paivaa, yksi halytys
        self.assertIn("LLM-virhe", h[0])
        self.assertIn("URLError", h[0])
        self.assertIn((D - timedelta(days=1)).isoformat(), h[0])   # ensimmainen epaonnistunut paiva
        sal = salkku.avaa(self.sal_polku)
        # sama vuorokausi, uusi ajo (uusi datapaiva): ei toista halytysta
        salkku._aseta(sal, "viimeisin_paiva", (D - timedelta(days=1)).isoformat())
        sal.execute("DELETE FROM paatokset WHERE paiva=?", (D.isoformat(),))
        sal.execute("DELETE FROM arvot WHERE paiva=?", (D.isoformat(),))
        sal.commit()
        self.viestit.clear()
        self.aja(date(2026, 12, 14))
        self.assertEqual(self.halytykset(), [])
        # seuraava vuorokausi: halytys taas
        salkku._aseta(sal, "viimeisin_paiva", (D - timedelta(days=1)).isoformat())
        sal.execute("DELETE FROM paatokset WHERE paiva=?", (D.isoformat(),))
        sal.execute("DELETE FROM arvot WHERE paiva=?", (D.isoformat(),))
        sal.commit()
        sal.close()
        self.viestit.clear()
        self.aja(date(2026, 12, 15))
        self.assertEqual(len(self.halytykset()), 1)

    def test_ei_halytysta_kun_llm_toimii(self):
        vastaukset = iter(['{"en_tieda": true, "syy": "epaselva"}'] * 4)
        http = mock.Mock(side_effect=lambda url, avain, payload: {"choices": [{"message": {"content": next(vastaukset)}}], "usage": {}})
        self.assertEqual(self.aja(date(2026, 12, 14), http), 0)
        self.assertEqual(self.halytykset(), [])


if __name__ == "__main__":
    unittest.main()
