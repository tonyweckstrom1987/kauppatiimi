"""Peilisalkun testit (synteettinen data, ei verkkoa)."""
import contextlib
import io
import json
import os
import sqlite3
import tempfile
import unittest
from datetime import date, timedelta

import peili
import rajat

A = date(2026, 10, 15)


def tasainen(paivia, bnb=500.0, sol=100.0, btc=50000.0, muutos=None):
    """Hinnat {symbol: {date: (open, close)}}. muutos: {paivaindeksi: {symbol: kerroin}} pysyva hintamuutos avaukseen."""
    h = {"BNBUSDT": {}, "SOLUSDT": {}, "BTCUSDT": {}}
    taso = {"BNBUSDT": bnb, "SOLUSDT": sol, "BTCUSDT": btc}
    for i in range(paivia):
        for s, k in ((muutos or {}).get(i) or {}).items():
            taso[s] *= k
        for s in h:
            h[s][A + timedelta(days=i)] = (taso[s], taso[s])
    return h


def L(i):
    return A + timedelta(days=i)


class Pito(unittest.TestCase):
    def test_pito_tekee_vain_aloitusostot_ja_kulut_kuten_salkku(self):
        r = peili.simuloi(tasainen(10), A, L(9), hoito=False, korko=False)
        self.assertEqual(r["kaupat"], 3)
        self.assertEqual(r["tasapainotukset"], [])
        ostettu = peili.ALKUPAOMA * 0.23
        q_bnb = ostettu * 0.16 / 0.23 / (500 * (1 + rajat.SLIPPAGE) * (1 + rajat.KULU))
        self.assertAlmostEqual(r["osuudet"]["BNBUSDT"] * r["arvot"][-1], q_bnb * 500, places=6)
        odotettu = peili.ALKUPAOMA * 0.77 + ostettu / ((1 + rajat.SLIPPAGE) * (1 + rajat.KULU))
        self.assertAlmostEqual(r["arvot"][-1], odotettu, places=6)
        self.assertEqual(len(r["arvot"]), 11)

    def test_puuttuva_hinta_kaataa_kiinni(self):
        h = tasainen(5)
        del h["SOLUSDT"][L(3)]
        with self.assertRaises(peili.Peilivirhe):
            peili.simuloi(h, A, L(4), hoito=True, korko=True)


class Korko(unittest.TestCase):
    KIRJAUS = {"paiva": "2026-10-15", "perus": 0.02, "porrastus": [[0.0, 5000.0, 0.03]], "lahde": "testi"}

    def test_porrastus_summapainotettu(self):
        self.assertAlmostEqual(peili.tehollinen_apr(self.KIRJAUS, 4000), 0.05)
        self.assertAlmostEqual(peili.tehollinen_apr(self.KIRJAUS, 10000), 0.02 + 0.03 * 0.5)
        self.assertEqual(peili.tehollinen_apr(self.KIRJAUS, 0), 0.0)

    def test_korko_kasvattaa_vain_stablecoin_osuutta(self):
        h = tasainen(31)
        a = peili.simuloi(h, A, L(30), False, False)
        tasa = dict(self.KIRJAUS, porrastus=[])   # ilman porrastusta tehollinen korko ei riipu summasta
        b = peili.simuloi(h, A, L(30), False, True, [tasa])
        self.assertEqual(a["kaupat"], b["kaupat"])
        kassa = peili.ALKUPAOMA * 0.77
        apr = tasa["perus"]
        self.assertAlmostEqual(b["arvot"][-1] - a["arvot"][-1], kassa * ((1 + apr / 365) ** 31 - 1), places=4)
        self.assertAlmostEqual(b["korkotulo"], b["arvot"][-1] - a["arvot"][-1], places=6)

    def test_korko_paivalle_takautuva_ja_oletus(self):
        k1 = dict(self.KIRJAUS, paiva="2026-10-20")
        k2 = dict(self.KIRJAUS, paiva="2026-10-25", perus=0.01)
        self.assertEqual(peili.korko_paivalle([], L(0)), (peili.OLETUS_KORKO, False))
        self.assertEqual(peili.korko_paivalle([k1, k2], L(0)), (k1, True))
        self.assertEqual(peili.korko_paivalle([k1, k2], L(7)), (k1, False))
        self.assertEqual(peili.korko_paivalle([k1, k2], L(10)), (k2, False))

    def test_jasenna_hyvaksyy_julkisen_vastauksen_muodon(self):
        v = {"data": {"savingFlexibleProduct": [
            {"asset": "BNB", "marketApr": "0.001"},
            {"asset": "USDC", "marketApr": "0.0247", "apy": "0.0547",
             "apyTierOption": [{"beginAmount": "0", "endAmount": "5000", "ratio": "0.03"}]}]}}
        k = peili.jasenna_korko(v, date(2026, 12, 1))
        self.assertEqual(k["paiva"], "2026-12-01")
        self.assertAlmostEqual(k["perus"], 0.0247)
        self.assertEqual(k["porrastus"], [[0.0, 5000.0, 0.03]])

    def test_jasenna_hylkaa_epajarkevan(self):
        for v in ({}, {"data": {"savingFlexibleProduct": [{"asset": "USDC", "marketApr": "0.9"}]}},
                  {"data": {"savingFlexibleProduct": [{"asset": "USDC", "marketApr": "-0.01"}]}},
                  {"data": {"savingFlexibleProduct": [{"asset": "USDC", "marketApr": "x"}]}}):
            with self.assertRaises((ValueError, KeyError, TypeError)):
                peili.jasenna_korko(v, date(2026, 12, 1))

    def test_hae_korko_kayttaa_annettua_hakijaa(self):
        vastaus = json.dumps({"data": {"savingFlexibleProduct": [{"asset": "USDC", "marketApr": "0.02"}]}}).encode()
        k = peili.hae_korko(date(2026, 12, 1), hae=lambda url: vastaus)
        self.assertEqual(k["perus"], 0.02)

    def test_loki_ei_tuplaa_paivaa_ja_ohittaa_rikkinaiset(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "k.jsonl")
            self.assertTrue(peili.kirjaa_korko(p, self.KIRJAUS))
            self.assertFalse(peili.kirjaa_korko(p, dict(self.KIRJAUS, perus=0.05)))
            with open(p, "a") as f:
                f.write("rikki\n" + json.dumps(dict(self.KIRJAUS, paiva="2026-10-16", perus=5.0)) + "\n")
            korot = peili.lue_korot(p)
            self.assertEqual(len(korot), 1)
            self.assertEqual(korot[0]["perus"], 0.02)
            self.assertEqual(peili.lue_korot(os.path.join(d, "puuttuu.jsonl")), [])


class Hoito(unittest.TestCase):
    def test_kaistan_sisalla_ei_kauppoja(self):
        h = tasainen(10, muutos={3: {"BNBUSDT": 1.2}})   # BNB 16 % -> noin 18,6 %: alle 5 %-yks
        r = peili.simuloi(h, A, L(9), True, False)
        self.assertEqual(r["kaupat"], 3)
        self.assertEqual(r["tasapainotukset"], [])

    def test_yli_viiden_prosenttiyksikon_poikkeama_tasapainotetaan(self):
        h = tasainen(10, muutos={3: {"BNBUSDT": 1.5}})   # BNB noin 22 %: yli 5 %-yks
        r = peili.simuloi(h, A, L(9), True, False)
        self.assertEqual(r["tasapainotukset"], [L(3).isoformat()])
        self.assertAlmostEqual(r["osuudet"]["BNBUSDT"], 0.16, places=2)
        self.assertGreater(r["kaupat"], 3)
        self.assertGreater(r["kulut"], peili.simuloi(h, A, L(9), False, False)["kulut"])

    def test_kuukauden_vaihtuessa_tasapainotetaan(self):
        h = tasainen(20, muutos={5: {"BNBUSDT": 1.2}})   # 1.11. = indeksi 17, poikkeama alle kaistan
        r = peili.simuloi(h, A, L(19), True, False)
        self.assertEqual(r["tasapainotukset"], ["2026-11-01"])

    def test_pudotusraja_myy_kaiken_ja_lukitsee(self):
        kaikki = {"BNBUSDT": 0.2, "SOLUSDT": 0.2, "BTCUSDT": 0.2}
        h = tasainen(30, muutos={2: kaikki, 3: kaikki, 4: kaikki})   # riskiosuus romahtaa: pudotus yli 20 %
        r = peili.simuloi(h, A, L(29), True, True)
        self.assertIsNotNone(r["jarru"])
        self.assertAlmostEqual(r["osuudet"]["USDC"], 1.0)
        likvidointipaiva = date.fromisoformat(r["jarru"]) + timedelta(days=1)
        self.assertEqual(peili.simuloi(h, A, likvidointipaiva, True, True)["kaupat"], r["kaupat"])   # ei kauppoja lukon jalkeen
        self.assertEqual([t for t in r["tasapainotukset"] if t > r["jarru"]], [])
        self.assertIsNone(peili.simuloi(h, A, L(29), False, True)["jarru"])   # pito ei reagoi

    def test_pudotusraja_on_20_prosenttia_a1188(self):
        self.assertEqual(peili.MAX_PUDOTUS, 0.20)
        # riskiosuus 23 %: hinnat -70 % -> salkku noin -16 %, eli yli vanhan 15 %:n mutta alle 20 %:n rajan
        h = tasainen(10, muutos={2: {"BNBUSDT": 0.3, "SOLUSDT": 0.3, "BTCUSDT": 0.3}})
        r = peili.simuloi(h, A, L(9), True, False)
        self.assertGreater(peili.pudotus(r["arvot"]), 0.15)
        self.assertLess(peili.pudotus(r["arvot"]), 0.20)
        self.assertIsNone(r["jarru"])

    def test_ei_vipua_eika_negatiivista_kassaa(self):
        h = tasainen(40, muutos={3: {"BNBUSDT": 3.0}, 10: {"SOLUSDT": 0.5}, 20: {"BTCUSDT": 2.0}})
        r = peili.simuloi(h, A, L(39), True, True)
        self.assertTrue(all(w >= -1e-12 for w in r["osuudet"].values()))
        self.assertAlmostEqual(sum(r["osuudet"].values()), 1.0)


class Mittari(unittest.TestCase):
    """A1189: hoito voittaa (a):n ja (b):n kulujen jalkeen ja pudotus < 20 %."""

    @staticmethod
    def _t(a, b, c, pud):
        return {"a": {"tuotto": a}, "b": {"tuotto": b}, "c": {"tuotto": c, "pudotus": pud}}

    def test_tapaukset(self):
        self.assertEqual(peili.mittari(self._t(0.01, 0.02, 0.03, 0.10)), (True, True, True, True))
        self.assertFalse(peili.mittari(self._t(0.01, 0.03, 0.02, 0.10))[0])   # haviaa Earnille
        self.assertFalse(peili.mittari(self._t(0.04, 0.02, 0.03, 0.10))[0])   # haviaa pidolle
        self.assertFalse(peili.mittari(self._t(0.01, 0.02, 0.02, 0.10))[0])   # tasapeli ei ole voitto
        self.assertFalse(peili.mittari(self._t(0.01, 0.02, 0.03, 0.20))[0])   # pudotus raja-arvossa ei kelpaa
        self.assertTrue(peili.mittari(self._t(0.01, 0.02, 0.03, 0.1999))[0])

    def test_rivi(self):
        rivi = peili.mittaririvi(self._t(-0.06, -0.056, -0.055, 0.067))
        self.assertTrue(rivi.startswith("mittari: voittaa Earn ja pidon kylla"))
        self.assertIn("< 20 %", rivi)
        rivi.encode("ascii")
        self.assertTrue(peili.mittaririvi(self._t(0.0, 0.01, 0.0, 0.0), "kyll\u00e4").startswith(
            "mittari: voittaa Earn ja pidon ei (A1189: voittaa (a) ei, voittaa (b) ei, pudotus 0.00 % < 20 % kyll\u00e4)"))


class Raportti(unittest.TestCase):
    def test_kolme_vertailua_ja_korko(self):
        h = tasainen(5, muutos={2: {"BNBUSDT": 1.5}})
        t = peili.vertaa(h, A, L(4), [Korko.KIRJAUS])
        teksti = peili.raportti(t, A, L(4))
        rivit = teksti.splitlines()
        self.assertLessEqual(len(rivit), 6)
        for s in ("(a) pito", "(b) pito+korko", "(c) hoito", "Korko USDC", "kirjattu 2026-10-15", "suurin pudotus",
                  "mittari: voittaa Earn ja pidon "):
            self.assertIn(s, teksti)
        teksti.encode("ascii")
        self.assertEqual(t["a"]["arvot"][0], t["c"]["arvot"][0])

    def test_main_lukee_kannan_ja_tulostaa(self):
        with tempfile.TemporaryDirectory() as d:
            db = os.path.join(d, "m.db")
            c = sqlite3.connect(db)
            c.execute("CREATE TABLE hinnat (symbol TEXT, ts INTEGER, open REAL, close REAL)")
            for s, ph in tasainen(3).items():
                for p, (o, cl) in ph.items():
                    c.execute("INSERT INTO hinnat VALUES (?,?,?,?)", (s, peili._ms(p), o, cl))
            c.commit()
            c.close()
            vanha = rajat.PYSAYTYS
            rajat.PYSAYTYS = os.path.join(d, "PYSAYTYS")
            ulos = io.StringIO()
            try:
                with contextlib.redirect_stdout(ulos):
                    rc = peili.main(["--markkina-db", db, "--korkoloki", os.path.join(d, "k.jsonl"), "--ei-tg",
                                     "--alku", A.isoformat(), "--loppu", L(2).isoformat()])
            finally:
                rajat.PYSAYTYS = vanha
            self.assertEqual(rc, 0)
            self.assertIn("Peilisalkku (paperi) %s, pv 3" % L(2), ulos.getvalue())
            self.assertIn("oletus", ulos.getvalue())


if __name__ == "__main__":
    unittest.main()
