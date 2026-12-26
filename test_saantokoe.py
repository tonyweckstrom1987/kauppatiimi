"""saantokoe.py: signaali, paatos, idempotenssi, puuttuva hinta, kauppojen syyt, vuototesti, hatajarru, vertailut.
Synteettinen data; lukuja ei saa tulkita tuotoiksi."""
import os
import random
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock

import db
import rajat
import saantokoe as sk
import salkku

DATA_ALKU = date(2026, 1, 1)
KOE_ALKU = date(2026, 9, 1)          # 243 pv historiaa ennen koetta
AJETTU = "2030-01-01T00:00:00+00:00"


def ms(p):
    return int(datetime(p.year, p.month, p.day, tzinfo=timezone.utc).timestamp() * 1000)


def markkina(sarjat):
    """sarjat: {symbol: [sulku, ...]} alkaen DATA_ALKU. Avaus = edellinen sulku."""
    con = db.avaa(":memory:")
    for s, lista in sarjat.items():
        rivit, ed = [], lista[0]
        for i, c in enumerate(lista):
            rivit.append((ms(DATA_ALKU + timedelta(days=i)), ed, max(ed, c) * 1.01, min(ed, c) * 0.99, c, 1, 1, 1))
            ed = c
        db.lisaa_hinnat(con, s, rivit)
    return con


def kulku(siemen, n=420, alku=100.0, sigma=0.03):
    r = random.Random(siemen)
    x, ulos = alku, []
    for _ in range(n):
        x *= 1 + r.gauss(0.0005, sigma)
        ulos.append(x)
    return ulos


def paiva_i(p):
    return (p - DATA_ALKU).days


def kopio(con):
    uusi = db.avaa(":memory:")
    uusi.executemany("INSERT INTO hinnat VALUES (?,?,?,?,?,?,?,?,?)", con.execute("SELECT * FROM hinnat").fetchall())
    return uusi


def poista(con, symbol, p):
    con.execute("DELETE FROM hinnat WHERE symbol=? AND ts=?", (symbol, ms(p)))


def ajo(con, saanto, loppu, alku=KOE_ALKU):
    sal = sk.avaa(":memory:", saanto)
    return sal, sk.aja(sal, con, saanto, alku, loppu, AJETTU)


def kaupat(sal, ennen=None):
    q = "SELECT paiva, symbol, puoli, maara, hinta FROM kaupat"
    rivit = sal.execute(q + " ORDER BY id").fetchall()
    return [r for r in rivit if ennen is None or r[0] < ennen.isoformat()]


class SignaaliTesti(unittest.TestCase):
    def test_nouseva_paalla_laskeva_pois(self):
        con = markkina({"BTCUSDT": [100 + i for i in range(300)], "ETHUSDT": [400 - i for i in range(300)]})
        p = DATA_ALKU + timedelta(days=250)
        self.assertTrue(sk.signaali(con, "BTCUSDT", p)[0])
        self.assertFalse(sk.signaali(con, "ETHUSDT", p)[0])

    def test_liian_vahan_historiaa_ei_signaalia(self):
        con = markkina({"BTCUSDT": [100 + i for i in range(150)]})
        self.assertIsNone(sk.signaali(con, "BTCUSDT", DATA_ALKU + timedelta(days=149))[0])

    def test_edellisen_paivan_sulku_puuttuu_ei_signaalia(self):
        con = markkina({"BTCUSDT": [100 + i for i in range(300)]})
        p = DATA_ALKU + timedelta(days=250)
        poista(con, "BTCUSDT", p - timedelta(days=1))
        self.assertIsNone(sk.signaali(con, "BTCUSDT", p)[0])

    def test_signaali_ei_nae_paivaa_d(self):
        con = markkina({"BTCUSDT": [100 + i for i in range(300)]})
        p = DATA_ALKU + timedelta(days=250)
        ennen = sk.signaali(con, "BTCUSDT", p)
        con.execute("UPDATE hinnat SET close=close*100 WHERE ts>=?", (ms(p),))
        self.assertEqual(sk.signaali(con, "BTCUSDT", p), ennen)


class PaatosTesti(unittest.TestCase):
    def sig(self, btc, eth=True):
        return {"BTCUSDT": (btc, 110.0, 100.0), "ETHUSDT": (eth, 110.0, 100.0)}

    def test_a_ostaa_ja_myy_signaalin_mukaan(self):
        t, syyt, _ = sk.paata("a", {}, self.sig(True), False)
        self.assertAlmostEqual(t["BTCUSDT"], rajat.MAX_POSITIO)      # riskivahti rajaa
        self.assertIn("ostaa BTCUSDT", syyt["BTCUSDT"])
        t, syyt, _ = sk.paata("a", {"BTCUSDT": 0.15}, self.sig(False), False)
        self.assertEqual(t, {})
        self.assertIn("myy BTCUSDT", syyt["BTCUSDT"])
        self.assertIsNone(sk.paata("a", {"BTCUSDT": 0.15}, self.sig(True), True)[0])

    def test_b_vain_kuukausitarkistuksessa_ja_yli_kynnyksen(self):
        nyky = {"BTCUSDT": 0.22, "ETHUSDT": 0.15}
        self.assertIsNone(sk.paata("b", nyky, {}, False)[0])
        self.assertIsNotNone(sk.paata("b", nyky, {}, True)[0])
        self.assertIsNone(sk.paata("b", {"BTCUSDT": 0.18, "ETHUSDT": 0.15}, {}, True)[0])

    def test_c_myy_kolikon_keskiarvon_alla_heti(self):
        t, syyt, _ = sk.paata("c", {"BTCUSDT": 0.15, "ETHUSDT": 0.15}, self.sig(True, False), False)
        self.assertNotIn("ETHUSDT", t)
        self.assertIn("myy ETHUSDT", syyt["ETHUSDT"])

    def test_signaalin_muutos_ei_koske_muihin_kolikoihin(self):
        t, syyt, _ = sk.paata("c", {"BTCUSDT": 0.12, "ETHUSDT": 0.15}, self.sig(True, False), False)
        self.assertEqual(t, {"BTCUSDT": 0.12})
        self.assertEqual(set(syyt), {"ETHUSDT"})

    def test_signaalipaiva_kuun_tarkistuspaivana_tasapainottaa_myos_muut(self):
        t, syyt, syy = sk.paata("c", {"BTCUSDT": 0.05}, self.sig(True, True), True)
        self.assertAlmostEqual(t["BTCUSDT"], 0.15)
        self.assertAlmostEqual(t["ETHUSDT"], 0.15)
        self.assertIn("kuukausitarkistuksessa", syyt["BTCUSDT"])
        self.assertIn("ostaa ETHUSDT", syyt["ETHUSDT"])
        t, _, _ = sk.paata("c", {"BTCUSDT": 0.05}, self.sig(True, True), False)   # ei tarkistuspaiva: vain ETH
        self.assertEqual(t, {"BTCUSDT": 0.05, "ETHUSDT": 0.15})

    def test_puuttuva_signaali_ei_kauppaa(self):
        self.assertIsNone(sk.paata("a", {}, self.sig(None), True)[0])
        self.assertIsNone(sk.paata("c", {}, self.sig(True, None), True)[0])


class PaivaajoTesti(unittest.TestCase):
    def setUp(self):
        self.con = markkina({"BTCUSDT": kulku(1), "ETHUSDT": kulku(2)})
        self.loppu = DATA_ALKU + timedelta(days=419)

    def test_kaksoisajo_ei_tee_mitaan(self):
        for saanto in sk.SAANNOT:
            sal, eka = ajo(self.con, saanto, self.loppu)
            n = len(kaupat(sal))
            toka = sk.aja(sal, self.con, saanto, KOE_ALKU, self.loppu, AJETTU)
            self.assertEqual(toka, [])
            self.assertEqual(len(kaupat(sal)), n)
            self.assertTrue(eka)

    def test_jokaisella_kaupalla_syy_yhtena_lauseena(self):
        for saanto in sk.SAANNOT:
            sal, _ = ajo(self.con, saanto, self.loppu)
            k = sal.execute("SELECT paiva, symbol, puoli FROM kaupat").fetchall()
            self.assertTrue(k, saanto)
            syyt = dict(((p, s, pu), y) for p, s, pu, y in sal.execute("SELECT * FROM kauppa_syy"))
            for avain in k:
                self.assertIn(avain, syyt)
                self.assertTrue(syyt[avain].strip())
                self.assertNotIn("\n", syyt[avain])
                self.assertTrue(avain[1] in syyt[avain] or syyt[avain].startswith("hatajarru"), syyt[avain])

    def test_puuttuva_avaushinta_ei_kauppaa_ja_toipuu_seuraavana_paivana(self):
        sal, _ = ajo(self.con, "b", KOE_ALKU - timedelta(days=1))   # ei viela kaynnissa
        poista(self.con, "ETHUSDT", KOE_ALKU)
        t = sk.aja(sal, self.con, "b", KOE_ALKU, KOE_ALKU + timedelta(days=1), AJETTU)
        self.assertEqual(t[0][1], "odottaa_hintaa")
        self.assertEqual(t[0][3], [])
        self.assertEqual(t[1][1], "kauppa")                               # kuukausitarkistus siirtyi seuraavaan paivaan
        self.assertEqual({k[1] for k in t[1][3]}, {"BTCUSDT", "ETHUSDT"})

    def test_omistetun_hinta_puuttuu_paiva_ohitetaan(self):
        sal, _ = ajo(self.con, "b", KOE_ALKU)
        p = KOE_ALKU + timedelta(days=1)
        poista(self.con, "BTCUSDT", p)
        n = len(kaupat(sal))
        t = sk.aja(sal, self.con, "b", KOE_ALKU, p + timedelta(days=1), AJETTU)
        self.assertEqual([x[1] for x in t], ["ohitettu", "ei_kauppaa"])
        self.assertEqual(len(kaupat(sal)), n)
        m = sk.salkun_mittarit(sal)
        self.assertEqual((m["viivastyneet"], m["katkot"], m["pitkat_katkot"], m["pisin_katko"]), (1, 1, 0, 1))

    def test_vuoto_hinnat_paivasta_t_eivat_muuta_aiempia_kauppoja(self):
        for saanto in sk.SAANNOT:
            for siemen in (3, 4, 5):
                t = KOE_ALKU + timedelta(days=60 + siemen * 17)
                r = random.Random(siemen)
                muutettu = kopio(self.con)
                for s, ts in muutettu.execute("SELECT symbol, ts FROM hinnat WHERE ts>=?", (ms(t),)).fetchall():
                    k = r.uniform(0.3, 3.0)
                    muutettu.execute("UPDATE hinnat SET open=open*?, close=close*?, high=high*?, low=low*? "
                                     "WHERE symbol=? AND ts=?", (k, k, k, k, s, ts))
                s1, _ = ajo(self.con, saanto, self.loppu)
                s2, _ = ajo(muutettu, saanto, self.loppu)
                self.assertTrue(kaupat(s1, t), saanto)
                self.assertEqual(kaupat(s1, t), kaupat(s2, t))
                q = "SELECT * FROM saanto_loki WHERE paiva<? ORDER BY paiva"
                self.assertEqual(s1.execute(q, (t.isoformat(),)).fetchall(), s2.execute(q, (t.isoformat(),)).fetchall())

    def test_ajettu_myohassa_lasketaan(self):
        sal = sk.avaa(":memory:", "a")
        sk.aja(sal, self.con, "a", KOE_ALKU, KOE_ALKU + timedelta(days=4),
               (KOE_ALKU + timedelta(days=4)).isoformat() + "T09:00:00+00:00")   # ajettu vasta 5. paivana
        self.assertEqual(sk.salkun_mittarit(sal)["ajettu_myohassa"], 3)

    def test_kanta_kuuluu_yhdelle_saannolle(self):
        import os
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            polku = os.path.join(d, "s.db")
            sk.avaa(polku, "a").close()
            with self.assertRaises(sk.Saantovirhe):
                sk.avaa(polku, "b")


class HatajarruTesti(unittest.TestCase):
    def test_jarru_lukitsee_kateiseen_ja_nollaus_lukitsee_uudelleen(self):
        # nousu (signaali paalle), sitten romahdus 95 %, sitten toipuminen: sijoitettu osuus 30 % riittaa jarruun
        btc = [100 + i for i in range(260)] + [360 * 0.05] * 10 + [360 * 0.05 * (1.02 ** i) for i in range(150)]
        con = markkina({"BTCUSDT": btc, "ETHUSDT": list(btc)})
        sal = sk.avaa(":memory:", "b")
        t = sk.aja(sal, con, "b", DATA_ALKU + timedelta(days=255), DATA_ALKU + timedelta(days=300), AJETTU)
        tilat = [x[1] for x in t]
        self.assertIn("jarru", tilat)
        eka = tilat.index("jarru")
        self.assertTrue(all(x == "jarru" for x in tilat[eka:]))
        self.assertEqual(salkku.positiot(sal), {})
        salkku.nollaa_jarru(sal)              # omistajan nollaus ei riita: pudotus mitataan yha koko historian huipusta
        t = sk.aja(sal, con, "b", DATA_ALKU, DATA_ALKU + timedelta(days=330), AJETTU)
        self.assertEqual(salkku.positiot(sal), {})
        self.assertEqual(salkku._hae(sal, "jarru"), "1")
        self.assertEqual(t[0][1], "jarru")                 # nollauksen jalkeinen paiva kirjataan jarruksi
        self.assertTrue(t[0][2].startswith("hatajarru"))


class VertailuTesti(unittest.TestCase):
    def test_vertailut_samasta_alkupaivasta(self):
        con = markkina({"BTCUSDT": kulku(7)})
        loppu = KOE_ALKU + timedelta(days=150)
        v = sk.vertailut(con, KOE_ALKU, loppu)
        self.assertEqual(v["BTC osta ja pida"]["kaupat"], 1)
        self.assertEqual(v["BTC kuukausiosto"]["kaupat"], 5)           # syys-tammi
        self.assertEqual(v["pelkka kateinen"]["tuotto"], 0.0)
        hinta = dict(con.execute("SELECT ts, close FROM hinnat WHERE symbol='BTCUSDT'").fetchall())
        bh = hinta[ms(loppu)] / hinta[ms(KOE_ALKU) - sk.PV]           # avaus = edellinen sulku
        self.assertAlmostEqual(v["BTC osta ja pida"]["tuotto"] + 1, bh, delta=bh * 0.005)

    def test_raportti_ja_mittarit(self):
        con = markkina({"BTCUSDT": kulku(1), "ETHUSDT": kulku(2)})
        sal, t = ajo(con, "c", KOE_ALKU + timedelta(days=60))
        m = sk.salkun_mittarit(sal)
        teksti = sk.raportti("c", t, m, sk.vertailut(con, KOE_ALKU, KOE_ALKU + timedelta(days=60)))
        self.assertIn("Saantosalkku c", teksti)
        self.assertIn("Vertailu BTC osta ja pida", teksti)
        teksti.encode("ascii")


class OsittainenDataTesti(unittest.TestCase):
    """Saanto c: yhden kolikon puuttuva data ei saa estaa toisen kolikon signaalia (fable/17)."""

    def _markkina(self):
        btc = [100 + i * 0.5 for i in range(300)] + [250 - (i + 1) * 1.5 for i in range(120)]   # nousu, sitten lasku
        eth = [300 - i * 0.5 for i in range(420)]                                           # laskee: ei omisteta
        con = markkina({"BTCUSDT": btc, "ETHUSDT": eth})
        self.katko = DATA_ALKU + timedelta(days=290)
        con.execute("DELETE FROM hinnat WHERE symbol='ETHUSDT' AND ts>=?", (ms(self.katko),))
        return con

    def test_c_myy_btc_vaikka_eth_data_puuttuu(self):
        con = self._markkina()
        sal, t = ajo(con, "c", DATA_ALKU + timedelta(days=419))
        self.assertIn("BTCUSDT", {k[1] for k in kaupat(sal, self.katko)})      # ostettu ennen katkoa
        myynnit = sal.execute("SELECT paiva FROM kaupat WHERE symbol='BTCUSDT' AND puoli='SELL'").fetchall()
        self.assertEqual(len(myynnit), 1)
        self.assertGreaterEqual(myynnit[0][0], self.katko.isoformat())
        self.assertNotIn("BTCUSDT", salkku.positiot(sal))
        syy = sal.execute("SELECT syy FROM saanto_loki WHERE paiva=?", (myynnit[0][0],)).fetchone()[0]
        self.assertTrue(syy.startswith("osittainen data (ETHUSDT puuttuu"))
        self.assertFalse(any(k[1] == "ETHUSDT" for k in kaupat(sal)))          # puuttuvaa kolikkoa ei kaupata

    def test_osittainen_paiva_ei_kuittaa_kuukausitarkistusta(self):
        con = self._markkina()
        sal = sk.avaa(":memory:", "c")
        sk.aja(sal, con, "c", KOE_ALKU, self.katko - timedelta(days=1), AJETTU)
        ennen = salkku._hae(sal, "saanto_tarkistus_kk")
        seuraava_kk = date(self.katko.year + (self.katko.month == 12), self.katko.month % 12 + 1, 1)
        sk.aja(sal, con, "c", KOE_ALKU, seuraava_kk + timedelta(days=5), AJETTU)
        self.assertEqual(salkku._hae(sal, "saanto_tarkistus_kk"), ennen)       # tarkistus odottaa taytta dataa

    def test_kaikki_puuttuu_ei_kauppaa(self):
        con = markkina({"BTCUSDT": [100 + i for i in range(300)], "ETHUSDT": [100 + i for i in range(300)]})
        p = KOE_ALKU + timedelta(days=10)
        sal = sk.avaa(":memory:", "c")
        sk.aja(sal, con, "c", KOE_ALKU, p - timedelta(days=1), AJETTU)
        n = len(kaupat(sal))
        signaaliton = (None, None, None)
        with mock.patch.object(sk, "signaali", return_value=signaaliton):
            t = sk.aja(sal, con, "c", KOE_ALKU, p, AJETTU)
        self.assertEqual(t[0][1], "odottaa_hintaa")
        self.assertEqual(len(kaupat(sal)), n)

    def test_pitka_katko_halyttaa_raportissa(self):
        con = markkina({"BTCUSDT": [100 + i * 0.5 for i in range(420)], "ETHUSDT": [100 + i * 0.5 for i in range(420)]})
        katko = KOE_ALKU + timedelta(days=30)
        con.execute("DELETE FROM hinnat WHERE symbol='ETHUSDT' AND ts>=?", (ms(katko),))   # omistettu kolikko katoaa
        sal, t = ajo(con, "b", katko + timedelta(days=sk.KATKO_HALYTYS_PV - 2))
        self.assertNotIn("HALYTYS", sk.raportti("b", t, sk.salkun_mittarit(sal)))           # 2 pv: ei viela
        t = sk.aja(sal, con, "b", KOE_ALKU, katko + timedelta(days=sk.KATKO_HALYTYS_PV - 1), AJETTU)
        teksti = sk.raportti("b", t, sk.salkun_mittarit(sal))
        self.assertTrue(teksti.startswith("HALYTYS: saanto b ei ole voinut toimia %d paivaan" % sk.KATKO_HALYTYS_PV))
        teksti.encode("ascii")


class LukittuParametriTesti(unittest.TestCase):
    """Esirekisteroinnin kohta 1: 'parametrit kiinteat'. Nama testit kaatuvat, jos vakio tai rajatapaus muuttuu
    (fable/68, loydos 4: aiemmin '>' -> '>=', KYNNYS 0.05 -> 0.03 ja MIN_HAVAINNOT 190 -> 150 menivat lapi).
    Kynnyksen ja halytysrajan kayttaytymistestit ovat luokassa LukittuKayttaytyminenTesti."""

    def test_vakiot_ovat_esirekisteroinnin_luvut(self):
        self.assertEqual((sk.KESKIARVO_PV, sk.MIN_HAVAINNOT, sk.KYNNYS, sk.KATKO_HALYTYS_PV), (200, 190, 0.05, 3))
        polku = os.path.join(os.path.dirname(os.path.abspath(__file__)), "docs", "esirekisterointi-saantokoe-2027.md")
        with open(polku, encoding="utf-8") as f:
            teksti = f.read()
        self.assertRegex(teksti, r"keskiarvo 200 p.iv.., v.hint..n 190 havaintoa ikkunassa, kynnys 5 %-yks")
        self.assertRegex(teksti, r"kolmeen per.kk.iseen\s+p.iv..n")

    def test_hinta_tasan_keskiarvossa_ei_ole_yli(self):
        # Esirekisterointi: paalla vain, kun paatoshinta on YLI keskiarvon; c myy "keskiarvossa tai alle".
        con = markkina({"BTCUSDT": [100.0] * 300})
        paalla, sulku, ka = sk.signaali(con, "BTCUSDT", DATA_ALKU + timedelta(days=250))
        self.assertEqual((sulku, ka), (100.0, 100.0))
        self.assertIs(paalla, False)

    def test_ikkuna_on_tasan_200_paivaa(self):
        p = DATA_ALKU + timedelta(days=250)          # ikkuna on paivat 50..249
        ulkona = [100.0] * 300
        ulkona[49], ulkona[249] = 10000.0, 100.5     # piikki paivaa ennen ikkunaa: ei saa vaikuttaa
        self.assertIs(sk.signaali(markkina({"BTCUSDT": ulkona}), "BTCUSDT", p)[0], True)
        sisalla = [100.0] * 300
        sisalla[50], sisalla[249] = 10000.0, 100.5   # piikki ikkunan ensimmaisena paivana: nostaa keskiarvon
        self.assertIs(sk.signaali(markkina({"BTCUSDT": sisalla}), "BTCUSDT", p)[0], False)

    def test_vahimmaishavainnot_tasan_190(self):
        p = DATA_ALKU + timedelta(days=250)
        con = markkina({"BTCUSDT": [100.0 + i for i in range(300)]})
        for i in range(60, 70):                      # 10 paivaa pois: 190 havaintoa, signaali lasketaan
            poista(con, "BTCUSDT", DATA_ALKU + timedelta(days=i))
        self.assertIs(sk.signaali(con, "BTCUSDT", p)[0], True)
        poista(con, "BTCUSDT", DATA_ALKU + timedelta(days=70))   # 189 havaintoa: ei signaalia
        self.assertIsNone(sk.signaali(con, "BTCUSDT", p)[0])


class LukittuKayttaytyminenTesti(unittest.TestCase):
    """Kayttaytymistestit kirjaimellisilla luvuilla; eivat riipu PAINOT-paikanpitajista eivatka riskivahdin rajoista."""

    def setUp(self):
        for kohde, nimi, arvo in ((rajat, "MAX_POSITIO", 0.15), (rajat, "KATEISPUSKURI_MIN", 0.10)):
            p = mock.patch.object(kohde, nimi, arvo)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.dict(sk.PAINOT, {"BTCUSDT": 0.10, "ETHUSDT": 0.10}, clear=True)
        p.start()
        self.addCleanup(p.stop)

    def test_kynnys_5_prosenttiyksikkoa_kirjaimellisesti(self):
        self.assertIsNone(sk.paata("b", {"BTCUSDT": 0.10 - 0.0499, "ETHUSDT": 0.10}, {}, True)[0])
        self.assertEqual(sk.paata("b", {"BTCUSDT": 0.10 - 0.0501, "ETHUSDT": 0.10}, {}, True)[0],
                         {"BTCUSDT": 0.10, "ETHUSDT": 0.10})

    def test_tasan_kynnyksessa_ei_kauppaa_kuukausitarkistuksessa(self):
        # Raja on testattu poikkeaman arvolla tasan 0.05. Oikeassa laskennassa liukuluvut voivat nostaa
        # tasan viiden prosenttiyksikon eron hiuksen yli (0.15 - 0.10 = 0.05000000000000004).
        with mock.patch.object(sk.claude_salkku, "poikkeama", return_value=0.05):
            self.assertIsNone(sk.paata("b", {"BTCUSDT": 0.10, "ETHUSDT": 0.10}, {}, True)[0])

    def test_signaalipaivan_tasapainotus_vaatii_yli_kynnyksen(self):
        sig = {"BTCUSDT": (False, 90.0, 100.0), "ETHUSDT": (True, 110.0, 100.0)}
        pieni = {"BTCUSDT": 0.04, "ETHUSDT": 0.08}          # poikkeama 4 %-yks: vain BTC myydaan, ETH pysyy
        self.assertEqual(sk.paata("c", pieni, sig, True)[0], {"ETHUSDT": 0.08})
        iso = {"BTCUSDT": 0.07, "ETHUSDT": 0.08}            # poikkeama 7 %-yks: taysi tasapainotus
        self.assertEqual(sk.paata("c", iso, sig, True)[0], {"ETHUSDT": 0.10})
        with mock.patch.object(sk.claude_salkku, "poikkeama", return_value=0.05):   # tasan 5: ei tasapainotusta
            self.assertEqual(sk.paata("c", iso, sig, True)[0], {"ETHUSDT": 0.08})

    def test_keskiarvo_on_havaintojen_keskiarvo(self):
        p = DATA_ALKU + timedelta(days=250)
        sarja = [100.0] * 300
        sarja[249] = 99.0
        con = markkina({"BTCUSDT": sarja})
        for i in range(60, 70):                              # 190 havaintoa: jakaja on 190, ei 200
            poista(con, "BTCUSDT", DATA_ALKU + timedelta(days=i))
        paalla, sulku, ka = sk.signaali(con, "BTCUSDT", p)
        self.assertAlmostEqual(ka, (189 * 100.0 + 99.0) / 190, places=9)
        self.assertIs(paalla, False)

    def test_tasan_keskiarvossa_saanto_a_ja_c_ovat_kateisessa(self):
        p = DATA_ALKU + timedelta(days=250)
        con = markkina({"BTCUSDT": [100.0] * 300, "ETHUSDT": [100.0] * 300})
        sig = {s: sk.signaali(con, s, p) for s in ("BTCUSDT", "ETHUSDT")}
        self.assertEqual(sk.tavoite("a", sig), {})
        self.assertEqual(sk.tavoite("c", sig), {})

    def test_halytys_kolmannesta_katkopaivasta(self):
        m = {"loppuarvo": 10000.0, "tuotto": 0.0, "pudotus": 0.0, "kaupat": 0, "kulut": 0.0, "viivastyneet": 0,
             "ajettu_myohassa": 0}
        self.assertNotIn("HALYTYS", sk.raportti("a", [], dict(m, nykyinen_katko=2)))
        self.assertTrue(sk.raportti("a", [], dict(m, nykyinen_katko=3)).startswith("HALYTYS"))


class AjastettuAjoTesti(unittest.TestCase):
    """main() kuten ajastin sen ajaa: viimeinen ajopaiva kaikkien saannon kolikoiden mukaan (fable/68, loydos 5),
    datan jaljessa olon halytys ja alkupaiva ensimmaisesta ajastetusta paivasta (paatos 5B)."""

    def setUp(self):
        import tempfile
        self.hak = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, self.hak)
        p = mock.patch.object(rajat, "PYSAYTYS", os.path.join(self.hak, "ei-pysaytysta"))
        p.start()
        self.addCleanup(p.stop)
        self.laheta = mock.patch.object(sk, "_laheta").start()
        self.addCleanup(mock.patch.stopall)

    def _main(self, con, saanto, tanaan, alku=None):
        argv = ["--saanto", saanto, "--salkku-db", os.path.join(self.hak, "s_%s.db" % saanto)]
        if alku:
            argv += ["--alku", alku.isoformat()]
        with mock.patch("db.avaa", return_value=con):
            return sk.main(argv, tanaan=tanaan)

    def _sal(self, saanto):
        return sk.avaa(os.path.join(self.hak, "s_%s.db" % saanto), saanto)

    def test_myohastyva_eth_kynttila_ei_jata_paivaa_ohitetuksi(self):
        d = KOE_ALKU + timedelta(days=20)
        eth = [100 + i * 0.5 for i in range(paiva_i(d) + 1)]
        eth[paiva_i(d) - 1] = 50.0                          # sulku D-1 keskiarvon alle: c myy ETH:n paivana D
        taysi = markkina({"BTCUSDT": [100 + i * 0.5 for i in range(paiva_i(d) + 1)], "ETHUSDT": eth})
        vajaa = kopio(taysi)
        poista(vajaa, "ETHUSDT", d)                          # BTC:n kynttila D on kannassa, ETH:n ei viela
        self.assertEqual(self._main(vajaa, "c", d + timedelta(days=1), KOE_ALKU), 0)
        sal = self._sal("c")
        self.assertEqual(salkku._hae(sal, "viimeisin_paiva"), (d - timedelta(days=1)).isoformat())
        self.assertEqual(self._main(taysi, "c", d + timedelta(days=1), KOE_ALKU), 0)
        myynnit = [r for r in kaupat(sal) if r[1] == "ETHUSDT" and r[2] == "SELL"]
        self.assertEqual([r[0] for r in myynnit], [d.isoformat()])
        self.assertEqual(sal.execute("SELECT COUNT(*) FROM saanto_loki WHERE tila='ohitettu'").fetchone()[0], 0)

    def test_saanto_a_ei_odota_ethia(self):
        con = markkina({"BTCUSDT": [100 + i * 0.5 for i in range(270)], "ETHUSDT": [100.0] * 250})
        self.assertEqual(sk.viimeinen_ajopaiva(sk.viimeiset_paivat(con, "a")), DATA_ALKU + timedelta(days=269))
        self.assertEqual(sk.viimeinen_ajopaiva(sk.viimeiset_paivat(con, "c")), DATA_ALKU + timedelta(days=249))

    def test_kolikon_data_loppuu_halyttaa_eika_ohita_paivia(self):
        loppu = KOE_ALKU + timedelta(days=30)
        con = markkina({"BTCUSDT": [100 + i * 0.5 for i in range(paiva_i(loppu) + 1)],
                        "ETHUSDT": [100 + i * 0.5 for i in range(paiva_i(loppu) + 1)]})
        eth_loppu = loppu - timedelta(days=sk.KATKO_HALYTYS_PV + 1)
        con.execute("DELETE FROM hinnat WHERE symbol='ETHUSDT' AND ts>?", (ms(eth_loppu),))
        self.assertEqual(self._main(con, "b", loppu + timedelta(days=1), KOE_ALKU), 2)
        teksti = self.laheta.call_args[0][0]
        self.assertTrue(teksti.startswith("HALYTYS: saannon b hintadata on jaljessa"), teksti)
        self.assertIn("ETHUSDT %s" % eth_loppu.isoformat(), teksti)
        self.assertNotIn("BTCUSDT", teksti.split("\n")[0])
        teksti.encode("ascii")
        sal = self._sal("b")
        self.assertEqual(salkku._hae(sal, "viimeisin_paiva"), eth_loppu.isoformat())
        self.assertEqual(sal.execute("SELECT COUNT(*) FROM saanto_loki WHERE tila='ohitettu'").fetchone()[0], 0)

    def test_normaali_viive_ei_halyta(self):
        loppu = KOE_ALKU + timedelta(days=5)
        con = markkina({"BTCUSDT": [100 + i * 0.5 for i in range(paiva_i(loppu) + 1)],
                        "ETHUSDT": [100 + i * 0.5 for i in range(paiva_i(loppu) + 1)]})
        poista(con, "ETHUSDT", loppu)                       # ETH paivan jaljessa: odotetaan, ei halytysta
        self.assertEqual(self._main(con, "c", loppu + timedelta(days=1), KOE_ALKU), 0)
        self.assertNotIn("HALYTYS", self.laheta.call_args[0][0])
        self.assertIsNone(sk.data_halytys("c", {"BTCUSDT": loppu, "ETHUSDT": loppu - timedelta(days=2)},
                                          loppu + timedelta(days=1)))
        self.assertIsNotNone(sk.data_halytys("c", {"BTCUSDT": loppu, "ETHUSDT": loppu - timedelta(days=3)},
                                             loppu + timedelta(days=1)))

    def test_alkupaiva_on_ensimmainen_ajastettu_paiva(self):
        t = KOE_ALKU + timedelta(days=10)                   # asennuksen jalkeinen ensimmainen ajastettu paiva
        con = markkina({"BTCUSDT": [100 + i * 0.5 for i in range(paiva_i(t) + 2)],
                        "ETHUSDT": [100 + i * 0.5 for i in range(paiva_i(t) + 2)]})
        vajaa = kopio(con)
        con.execute("DELETE FROM hinnat WHERE ts>?", (ms(t),))
        vajaa.execute("DELETE FROM hinnat WHERE ts>=?", (ms(t),))   # ajohetkella eilinen kynttila on viimeisin
        self.assertEqual(self._main(vajaa, "b", t), 0)
        sal = self._sal("b")
        self.assertEqual(salkku._hae(sal, "aloituspaiva"), t.isoformat())
        self.assertIsNone(salkku._hae(sal, "viimeisin_paiva"))
        self.assertIn("koe alkaa %s" % t.isoformat(), self.laheta.call_args[0][0])
        self.assertEqual(self._main(vajaa, "b", t), 0)      # uusintaajo samana paivana: ei toista alkuviestia
        self.assertEqual(self.laheta.call_count, 1)
        self.assertEqual(self._main(con, "b", t + timedelta(days=1)), 0)
        paivat = [r[0] for r in sal.execute("SELECT paiva FROM saanto_loki ORDER BY paiva")]
        self.assertEqual(paivat, [t.isoformat()])
        self.assertTrue(all(r[0] == t.isoformat() for r in kaupat(sal)))
        self.assertEqual(self._main(con, "b", t + timedelta(days=30)), 2)   # data jaljessa: halytys
        self.assertTrue(self.laheta.call_args[0][0].startswith("HALYTYS"))
        self.assertEqual(salkku._hae(sal, "aloituspaiva"), t.isoformat())   # alkupaiva ei siirry myohemmin


class MainTesti(unittest.TestCase):
    def test_virhe_halyttaa(self):
        with mock.patch("os.path.exists", return_value=False), mock.patch.object(sk, "_laheta") as laheta, \
                mock.patch("db.avaa", side_effect=OSError("x")):
            self.assertEqual(sk.main(["--saanto", "b"]), 2)
        self.assertIn("HALYTYS", laheta.call_args[0][0])

    def test_kill_switch(self):
        with mock.patch("os.path.exists", return_value=True):
            self.assertEqual(sk.main(["--saanto", "a", "--ei-tg"]), 0)


if __name__ == "__main__":
    unittest.main()
