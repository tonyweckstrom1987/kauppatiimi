"""notify.laheta: lahetetyn viestin kopio paikalliseen lokiin (oletuksena pois paalta)."""
import json
import os
import tempfile
import unittest
from unittest import mock

import notify

ENV = {"TELEGRAM_BOT_TOKEN": "123456:TESTITUNNUS", "TELEGRAM_CHAT_ID": "987654321"}


class Kirjaus(unittest.TestCase):
    def setUp(self):
        self.hak = tempfile.TemporaryDirectory()
        self.addCleanup(self.hak.cleanup)
        self.loki = os.path.join(self.hak.name, "loki.jsonl")

    def rivit(self):
        with open(self.loki, encoding="utf-8") as f:
            return [json.loads(r) for r in f.read().splitlines()]

    def test_oletuksena_ei_kirjata(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(notify.KIRJAUS_ENV, None)
            self.assertTrue(notify.laheta("hei", ENV, hae=lambda *a: True))
        self.assertFalse(os.path.exists(self.loki))

    def test_pois_arvo_ei_kirjaa(self):
        with mock.patch.dict(os.environ, {notify.KIRJAUS_ENV: "pois"}):
            self.assertTrue(notify.laheta("hei", ENV, hae=lambda *a: True))
        self.assertFalse(os.path.exists("pois"))

    def test_onnistunut_lahetys_kirjataan(self):
        with mock.patch.dict(os.environ, {notify.KIRJAUS_ENV: self.loki}):
            self.assertTrue(notify.laheta("Paivan ajo valmis", ENV, hae=lambda *a: True))
        (r,) = self.rivit()
        self.assertEqual(r["teksti"], "Paivan ajo valmis")
        self.assertIs(r["lahti"], True)
        self.assertEqual(r["luokka"], "muu")
        self.assertTrue(r["lahettaja"].startswith("kauppatiimi."))
        self.assertEqual(sorted(r), ["aika", "lahettaja", "lahti", "luokka", "teksti"])

    def test_epaonnistunut_lahetys_kirjataan_merkilla(self):
        def kaatuu(*a):
            raise OSError("verkko")
        with mock.patch.dict(os.environ, {notify.KIRJAUS_ENV: self.loki}):
            self.assertFalse(notify.laheta("HALYTYS: riskivahti", ENV, hae=kaatuu))
        (r,) = self.rivit()
        self.assertIs(r["lahti"], False)
        self.assertEqual(r["luokka"], "halytys")

    def test_tunnus_ja_chat_id_eivat_paady_lokiin(self):
        with mock.patch.dict(os.environ, {notify.KIRJAUS_ENV: self.loki}):
            notify.laheta("tunnus 123456:TESTITUNNUS ja chat 987654321 mukana", ENV, hae=lambda *a: True)
        with open(self.loki, encoding="utf-8") as f:
            sisalto = f.read()
        self.assertNotIn("TESTITUNNUS", sisalto)
        self.assertNotIn("987654321", sisalto)

    def test_puuttuva_tunnus_ei_laheta_eika_kirjaa(self):
        with mock.patch.dict(os.environ, {notify.KIRJAUS_ENV: self.loki}):
            self.assertFalse(notify.laheta("hei", {}, hae=lambda *a: True))
        self.assertFalse(os.path.exists(self.loki))

    def test_kirjausvirhe_ei_muuta_lahetyksen_tulosta(self):
        huono = os.path.join(self.hak.name, "ei-ole", "loki.jsonl")
        with mock.patch.dict(os.environ, {notify.KIRJAUS_ENV: huono}):
            self.assertTrue(notify.laheta("hei", ENV, hae=lambda *a: True))

    def test_teksti_rajataan_ja_ohjausmerkit_poistetaan(self):
        with mock.patch.dict(os.environ, {notify.KIRJAUS_ENV: self.loki}):
            notify.laheta("a\x00b\x1b[31m" + "x" * 5000, ENV, hae=lambda *a: True)
        (r,) = self.rivit()
        self.assertLessEqual(len(r["teksti"]), notify.KIRJAUS_TEKSTI_MAX)
        self.assertNotIn("\x00", r["teksti"])
        self.assertNotIn("\x1b", r["teksti"])


if __name__ == "__main__":
    unittest.main()
