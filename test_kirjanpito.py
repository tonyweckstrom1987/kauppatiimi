"""Testit kirjanpito.fifo:lle. Erityisesti suhteellinen pyoristyskynnys isoilla maarilla (PEPE/SHIB)."""
import unittest

import kirjanpito


class FifoPerus(unittest.TestCase):
    def test_osto_myynti_voitto(self):
        # Osto 100 kpl hintaan 1.0 (kulu 1), myynti 100 kpl hintaan 2.0 (kulu 1).
        kaupat = [
            ("2026-01-01", "BTCUSDT", "BUY", 100.0, 1.0, 1.0),
            ("2026-01-02", "BTCUSDT", "SELL", 100.0, 2.0, 1.0),
        ]
        (rivi,) = kirjanpito.fifo(kaupat)
        paiva, s, maara, tulo, meno, voitto = rivi
        self.assertEqual(s, "BTCUSDT")
        self.assertAlmostEqual(tulo, 199.0)          # 100*2 - 1
        self.assertAlmostEqual(meno, 101.0)          # 100*1 + 1
        self.assertAlmostEqual(voitto, 98.0)

    def test_osittaismyynnit_useasta_erasta(self):
        kaupat = [
            ("2026-01-01", "ETHUSDT", "BUY", 60.0, 1.0, 0.0),
            ("2026-01-02", "ETHUSDT", "BUY", 40.0, 2.0, 0.0),
            ("2026-01-03", "ETHUSDT", "SELL", 50.0, 3.0, 0.0),   # koko 1. era + ...ei, 50 < 60 -> vain 1. erasta
            ("2026-01-04", "ETHUSDT", "SELL", 50.0, 3.0, 0.0),   # loput 1. erasta (10) + 40 toisesta
        ]
        r1, r2 = kirjanpito.fifo(kaupat)
        self.assertAlmostEqual(r1[4], 50.0)          # meno: 50 kpl a 1.0
        self.assertAlmostEqual(r2[4], 10 * 1.0 + 40 * 2.0)   # 10 a 1.0 + 40 a 2.0 = 90


class FifoIsotMaarat(unittest.TestCase):
    """Regressio: PEPEUSDT 12.11. kaatui 'myynti yli omistuksen', koska kiintea 1e-12 oli
    pienempi kuin liukulukukohina isoilla maarilla. Kynnyksen pitaa olla suhteellinen."""

    def test_myynti_ostot_plus_pieni_kohina_ei_kaadu(self):
        S = 10_000_000.0
        for kohina in (1e-6, 1e-7, 1e-9, 2e-9):
            with self.subTest(kohina=kohina):
                kaupat = [
                    ("2026-11-10", "PEPEUSDT", "BUY", S, 8.5e-6, 1.0),
                    ("2026-11-12", "PEPEUSDT", "SELL", S + kohina, 8.5e-6, 1.0),
                ]
                (rivi,) = kirjanpito.fifo(kaupat)       # ei saa nostaa ValueErroria
                # meno ~ koko hankintameno; voitto jarkeva (lahella nollaa, kulut miinuksella)
                self.assertAlmostEqual(rivi[4], S * 8.5e-6 + 1.0, places=3)

    def test_myynti_miljardi_kpl_ei_kaadu(self):
        S = 5_000_000_000.0   # SHIB-luokka
        kaupat = [
            ("2026-11-10", "SHIBUSDT", "BUY", S, 2.4e-5, 1.0),
            ("2026-11-12", "SHIBUSDT", "SELL", S + 3e-6, 2.4e-5, 1.0),
        ]
        (rivi,) = kirjanpito.fifo(kaupat)
        self.assertEqual(rivi[1], "SHIBUSDT")


class FifoVirheet(unittest.TestCase):
    def test_aito_ylimyynti_nostaa(self):
        # Myynti selvasti yli omistuksen (2x) -> virhe pitaa yha nostaa.
        kaupat = [
            ("2026-01-01", "BTCUSDT", "BUY", 1.0, 100.0, 0.0),
            ("2026-01-02", "BTCUSDT", "SELL", 2.0, 100.0, 0.0),
        ]
        with self.assertRaises(ValueError):
            kirjanpito.fifo(kaupat)

    def test_ylimyynti_isossa_maarassa_nostaa(self):
        # Kohinaa suurempi todellinen ylitys isollakin maaralla -> virhe.
        S = 10_000_000.0
        kaupat = [
            ("2026-11-10", "PEPEUSDT", "BUY", S, 8.5e-6, 1.0),
            ("2026-11-12", "PEPEUSDT", "SELL", S * 1.001, 8.5e-6, 1.0),   # 0.1 % yli -> aito virhe
        ]
        with self.assertRaises(ValueError):
            kirjanpito.fifo(kaupat)

    def test_myynti_ilman_ostoa_nostaa(self):
        with self.assertRaises(ValueError):
            kirjanpito.fifo([("2026-01-01", "BTCUSDT", "SELL", 1.0, 100.0, 0.0)])

    def test_tuntematon_puoli_nostaa(self):
        with self.assertRaises(ValueError):
            kirjanpito.fifo([("2026-01-01", "BTCUSDT", "HOLD", 1.0, 100.0, 0.0)])


if __name__ == "__main__":
    unittest.main()
