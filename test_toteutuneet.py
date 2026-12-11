"""Toteutuneet tulokset (FIFO) paivaajossa: kirjaus jokaisesta myynnista, idempotenssi ja kytkenta paiva.main():iin."""
import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from datetime import timedelta
from unittest import mock

import config
import kirjanpito
import paiva
import rajat
import salkku
import tapahtumat
import toteutuneet
from test_k2 import luo_kanta, D, D_MS, PV

SYM = ["BTCUSDT", "ETHUSDT", "SOLUSDT"]
TYHJA = json.dumps({"paino": {}, "perustelu": "kaikki kateiseksi", "luottamus": "matala"})
K_OK = json.dumps({"paatos": "hyvaksy", "ongelmat": []})


def kanta(kaupat):
    con = salkku.avaa(":memory:")
    con.executemany("INSERT INTO kaupat (paiva,symbol,puoli,maara,hinta,kulu,slippage_kulu) VALUES (?,?,?,?,?,?,0)", kaupat)
    con.commit()
    return con


KAUPAT = [("2026-01-01", "A", "BUY", 1.0, 100.0, 0.1), ("2026-01-02", "A", "BUY", 1.0, 200.0, 0.2),
          ("2026-01-03", "A", "SELL", 1.5, 180.0, 0.27), ("2026-01-04", "B", "BUY", 2.0, 10.0, 0.02),
          ("2027-01-05", "B", "SELL", 2.0, 9.0, 0.018)]


class KirjausTesti(unittest.TestCase):
    def test_vastaa_kirjanpito_fifoa(self):
        con = kanta(KAUPAT)
        self.assertEqual(toteutuneet.kirjaa(con), 2)
        rivit = con.execute("SELECT kauppa_id, paiva, symbol, maara, tulo, hankintameno, voitto FROM toteutuneet ORDER BY kauppa_id").fetchall()
        odotettu = kirjanpito.fifo(KAUPAT)
        self.assertEqual([r[0] for r in rivit], [3, 5])   # myyntikauppojen id:t
        for r, o in zip(rivit, odotettu):
            self.assertEqual(r[1:3], o[:2])
            for a, b in zip(r[3:], o[2:]):
                self.assertAlmostEqual(a, b, places=9)
        self.assertEqual(toteutuneet.vuosisumma(con, 2026)[0], 1)
        self.assertAlmostEqual(toteutuneet.vuosisumma(con, 2026)[1], kirjanpito.vuosiyhteenveto(odotettu)["2026"], places=9)

    def test_idempotentti_ja_taydentaa(self):
        con = kanta(KAUPAT[:3])
        self.assertEqual(toteutuneet.kirjaa(con), 1)
        self.assertEqual(toteutuneet.kirjaa(con), 0)
        con.executemany("INSERT INTO kaupat (paiva,symbol,puoli,maara,hinta,kulu,slippage_kulu) VALUES (?,?,?,?,?,?,0)", KAUPAT[3:])
        self.assertEqual(toteutuneet.kirjaa(con), 1)
        self.assertEqual(con.execute("SELECT COUNT(*) FROM toteutuneet").fetchone()[0], 2)

    def test_muuttunut_kirjanpito_havaitaan(self):
        con = kanta(KAUPAT[:3])
        toteutuneet.kirjaa(con)
        con.execute("UPDATE kaupat SET hinta=1.0 WHERE id=1")
        with self.assertRaises(ValueError):
            toteutuneet.kirjaa(con)

    def test_myynti_yli_omistuksen_ei_kirjaa_mitaan(self):
        con = kanta([("2026-01-01", "A", "SELL", 1.0, 1.0, 0.0)])
        with self.assertRaises(ValueError):
            toteutuneet.kirjaa(con)
        self.assertEqual(paiva._kirjaa_toteutuneet(con), "ValueError")

    def test_cli_csv_vain_luku(self):
        with tempfile.TemporaryDirectory() as d:
            polku = os.path.join(d, "s.db")
            con = sqlite3.connect(polku)
            con.executescript(salkku.SKEEMA)
            con.executemany("INSERT INTO kaupat (paiva,symbol,puoli,maara,hinta,kulu,slippage_kulu) VALUES (?,?,?,?,?,?,0)", KAUPAT)
            con.commit()
            con.close()
            ulos = io.StringIO()
            self.assertEqual(toteutuneet.main(["x", polku, "2026"], ulos), 0)
            self.assertEqual(toteutuneet.main(["x", os.path.join(d, "ei?ole#.db")], io.StringIO()), 1)
            rivit = ulos.getvalue().strip().splitlines()
            self.assertEqual(rivit[0], ",".join(toteutuneet.SARAKKEET))
            self.assertEqual(len(rivit), 3)   # otsikko + 1 myynti 2026 + yhteensa
            self.assertNotIn("toteutuneet", [r[0] for r in sqlite3.connect(polku).execute("SELECT name FROM sqlite_master")])


class PaivaajoTesti(unittest.TestCase):
    def setUp(self):
        self._s = config.SYMBOLIT
        config.SYMBOLIT = SYM

    def tearDown(self):
        config.SYMBOLIT = self._s

    def _salkku_ostolla(self, con):
        """Ostettu BTC paivana D-1 (kuten edellisen paivan ajo olisi tehnyt)."""
        edellinen = (D - timedelta(days=1)).isoformat()
        con.execute("INSERT INTO positiot VALUES ('BTCUSDT', 2.0)")
        con.execute("INSERT INTO kaupat (paiva,symbol,puoli,maara,hinta,kulu,slippage_kulu) VALUES (?,?,?,?,?,?,?)",
                    (edellinen, "BTCUSDT", "BUY", 2.0, 100.0, 0.2, 0.2))
        con.commit()
        salkku._aseta(con, "kateinen", rajat.ALKUPAOMA - 200.2)
        salkku._aseta(con, "viimeisin_paiva", edellinen)
        salkku._aseta(con, "aloituspaiva", edellinen)

    def test_main_kirjaa_myynnin_ja_raportoi(self):
        tuloste, rivit, myynnit, kaupat = self._aja_main()
        self.assertEqual(len(myynnit), 1)
        self.assertEqual([(r[0], r[1]) for r in rivit], [(myynnit[0][0], "BTCUSDT")])
        self.assertAlmostEqual(rivit[0][2], 2.0, places=9)
        self.assertAlmostEqual(rivit[0][3], kirjanpito.fifo(kaupat)[0][5], places=9)
        self.assertIn("Toteutuneet (FIFO) %s: %+.2f USDT, myynteja 1 (uusia kirjattu 1)" % (D.year, rivit[0][3]),
                      tuloste)

    def test_main_odottamaton_kirjausvirhe_ei_kaada(self):
        with mock.patch.object(toteutuneet, "kirjaa", side_effect=ZeroDivisionError("x")):
            tuloste, rivit, myynnit, _ = self._aja_main()
        self.assertEqual(len(myynnit), 1)   # kauppa tallentui
        self.assertEqual(rivit, None)       # taulua ei luotu
        self.assertIn("Toteutuneet (FIFO): kirjaus epaonnistui (ZeroDivisionError)", tuloste)

    def _aja_main(self):
        mk = luo_kanta(SYM, paivia=140, loppu_ms=D_MS + PV)
        vastaukset = [TYHJA, K_OK]

        def http(url, avain, payload):
            return {"choices": [{"message": {"content": vastaukset.pop(0)}}], "usage": {"prompt_tokens": 1, "completion_tokens": 1}}
        with tempfile.TemporaryDirectory() as d:
            mpolku, spolku, envpolku = (os.path.join(d, n) for n in ("m.db", "s.db", "llm.env"))
            dst = sqlite3.connect(mpolku)
            mk.backup(dst)
            dst.close()
            with open(envpolku, "w") as f:
                f.write("LLM_BASE_URL=http://testi.invalid/v1\nLLM_API_KEY=testi\n")
            s = salkku.avaa(spolku)
            self._salkku_ostolla(s)
            s.close()
            argv = ["paiva.py", "--malli", "flash", "--salkku-db", spolku, "--llm-env", envpolku,
                    "--tg-env", os.path.join(d, "ei.env"), "--ei-tg"]
            tuloste = io.StringIO()
            with mock.patch.object(sys, "argv", argv), mock.patch.object(config, "DB_POLKU", mpolku), \
                    mock.patch.object(rajat, "PYSAYTYS", os.path.join(d, "PYSAYTYS")), \
                    mock.patch.object(tapahtumat, "POLKU", os.path.join(d, "t.jsonl")), \
                    mock.patch("llm._http_post", side_effect=http), mock.patch("sys.stdout", tuloste):
                self.assertEqual(paiva.main(), 0)
            con = sqlite3.connect(spolku)
            myynnit = con.execute("SELECT id FROM kaupat WHERE puoli='SELL'").fetchall()
            try:
                rivit = con.execute("SELECT kauppa_id, symbol, maara, voitto FROM toteutuneet").fetchall()
            except sqlite3.OperationalError:
                rivit = None
            kaupat = con.execute("SELECT paiva, symbol, puoli, maara, hinta, kulu FROM kaupat ORDER BY id").fetchall()
            con.close()
        return tuloste.getvalue(), rivit, myynnit, kaupat

    def test_kirjausvirhe_ei_kaada_ajoa(self):
        mk = luo_kanta(SYM, paivia=140, loppu_ms=D_MS + PV)
        sal = salkku.avaa(":memory:")

        jono = [TYHJA, K_OK]

        def hae(url, avain, payload):
            return {"choices": [{"message": {"content": jono.pop(0)}}], "usage": {}}
        with mock.patch.object(toteutuneet, "kirjaa", side_effect=ValueError("x")):
            t = paiva.aja_paiva(D, "m", mk, sal, {"LLM_BASE_URL": "http://x/v1", "LLM_API_KEY": "a"}, hae)
        self.assertEqual(t["toteutuneet"], "ValueError")
        self.assertIn("Toteutuneet (FIFO): kirjaus epaonnistui (ValueError)", paiva.raportti(t, sal, mk))


if __name__ == "__main__":
    unittest.main()
