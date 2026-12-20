"""Peilisalkku (vain paperia): Tonyn oikean salkun osuudet ja saantopohjainen salkunhoito (A1169, A1187).

Kolme vertailua samasta lahtopisteesta (ALKU, ALKUPAOMA, samat aloitusostot):
  (a) pito          : aloitusosuudet ostetaan kerran, ei kauppoja, ei korkoa
  (b) pito + korko  : kuten (a), stablecoin-osuudelle simuloitu joustava Simple Earn -korko
  (c) hoito         : kuten (b) + tasapainotus tavoiteosuuksiin, kun jokin osuus poikkeaa yli POIKKEAMA
                      tai kun kalenterikuukausi vaihtuu; pudotusraja MAX_PUDOTUS (kaikki stablecoiniksi, lukko).
Ei vipua, ei futuureja, ei LLM:aa, ei oikeaa rahaa, ei avaimia. Ei kayta salkku.py:ta eika kirjoita salkkukantoihin:
peili on vertailusalkku kuten rajat.VERTAILU_PAINOT, ja se lasketaan joka ajossa alusta markkinadatasta (deterministinen).

Kulumalli kuten salkku.py:lla: toteutus paivan avaushintaan + rajat.SLIPPAGE, kulu rajat.KULU per kauppa, arvostus sulkuun.
USDC kasitellaan kateisena (1 USDC = 1 USDT, ei kauppakulua), kuten rajat.VERTAILU_PAINOT-kommentissa.

Korko: Binancen julkinen Simple Earn -laskurirajapinta (ei tunnusta). Daily run kirjaa paivan koron korkolokiin (jsonl).
Paivalle kaytetaan viimeisinta kirjausta, joka on tehty viimeistaan sina paivana. Ensimmaista kirjausta edeltaville
paiville kaytetaan ensimmaista kirjausta (merkitaan raporttiin "takautuva"). Ilman kirjauksia kaytetaan OLETUS_KORKO-arvoa.

Kaytto: python3 peili.py [--markkina-db P] [--korkoloki P] [--hae-korko] [--alku YYYY-MM-DD] [--ei-tg] [--tg-env P]
"""
import argparse
import json
import os
import sqlite3
import sys
import urllib.request
from datetime import date, datetime, timedelta, timezone

import rajat

STABIILI = "USDC"
TAVOITE = {STABIILI: 0.77, "BNBUSDT": 0.16, "SOLUSDT": 0.06, "BTCUSDT": 0.01}
ALKUPAOMA = 10000.0
ALKU = date(2026, 10, 15)          # sama aloituspaiva kuin flash- ja pro-salkuilla (vertailtavuus)
POIKKEAMA = 0.05                   # tasapainotus, kun jokin osuus poikkeaa tavoitteesta yli 5 %-yks
MAX_PUDOTUS = 0.20                 # suurimman pudotuksen raja huipusta: kaikki stablecoiniksi, lukko (Tony A1188)
# Varakorko, jos korkolokia ei ole (esim. viikkoseurannan vientihakemisto): Binance Simple Earn USDC, perus-APR
# (marketApr ilman porrastettua lisakorkoa) luettuna 1.12.2026. Konservatiivinen arvio.
OLETUS_KORKO = {"paiva": "2026-12-01", "perus": 0.0248, "porrastus": [], "lahde": "oletus (Binance perus-APR 1.12.2026)"}
KORKO_URL = ("https://www.binance.com/bapi/earn/v2/friendly/finance-earn/calculator/product/list"
             "?asset=USDC&type=Flexible")
KORKOLOKI = os.environ.get("KAUPPA_PEILI_KORKOLOKI", "/srv/kauppa/data/peili_korko.jsonl")
MAX_APR = 0.30                     # jarkevyysraja: yli 30 % vuosikorko hylataan datavirheena
PV = 86400000


class Peilivirhe(Exception):
    pass


def _ms(p):
    return int(datetime(p.year, p.month, p.day, tzinfo=timezone.utc).timestamp() * 1000)


def _paivat(a, b):
    p = a
    while p <= b:
        yield p
        p += timedelta(days=1)


# ---------- korko ----------

def _luku(x):
    v = float(x)
    if not (0.0 <= v <= MAX_APR):
        raise ValueError("korko rajojen ulkopuolella")
    return v


def jasenna_korko(vastaus, paiva):
    """Binancen laskurivastaus (dict) -> korkokirjaus. Vastaus on dataa: vain luvut luetaan ja tarkistetaan.
    perus = marketApr (kaikille summille), porrastus = [(alku, loppu, lisakorko)] summarajoittain."""
    tuotteet = (vastaus.get("data") or {}).get("savingFlexibleProduct") or []
    for t in tuotteet:
        if t.get("asset") != STABIILI:
            continue
        perus = _luku(t["marketApr"])
        porr = []
        for o in t.get("apyTierOption") or []:
            a, b, r = float(o["beginAmount"]), float(o["endAmount"]), _luku(o["ratio"])
            if not (0.0 <= a < b):
                raise ValueError("porrastus virheellinen")
            porr.append([a, b, r])
        return {"paiva": paiva.isoformat(), "perus": perus, "porrastus": porr, "lahde": "Binance Simple Earn (julkinen)"}
    raise ValueError("USDC-tuotetta ei loytynyt")


def hae_korko(paiva, hae=None):
    """Hakee paivan koron. hae(url) -> bytes (testeissa korvataan). Virhe nousee (kutsuja tulostaa vain tyypin)."""
    if hae is None:
        def hae(url):
            pyynto = urllib.request.Request(url, headers={"User-Agent": "kauppatiimi-peili/1"})
            with urllib.request.urlopen(pyynto, timeout=20) as r:
                return r.read(200000)
    return jasenna_korko(json.loads(hae(KORKO_URL)), paiva)


def lue_korot(polku):
    """Korkoloki (jsonl) -> kirjaukset paivajarjestyksessa. Puuttuva tiedosto -> []. Rikkinaiset rivit ohitetaan."""
    ulos = {}
    try:
        with open(polku, encoding="utf-8") as f:
            for rivi in f:
                try:
                    k = json.loads(rivi)
                    date.fromisoformat(k["paiva"])
                    k["perus"] = _luku(k["perus"])
                    k["porrastus"] = [[float(a), float(b), _luku(r)] for a, b, r in k.get("porrastus", [])]
                except (ValueError, KeyError, TypeError):
                    continue
                ulos[k["paiva"]] = k
    except OSError:
        return []
    return [ulos[p] for p in sorted(ulos)]


def kirjaa_korko(polku, kirjaus):
    """Lisaa kirjauksen lokiin, jos samalle paivalle ei ole jo kirjausta. Palauttaa True, jos kirjoitettiin."""
    if any(k["paiva"] == kirjaus["paiva"] for k in lue_korot(polku)):
        return False
    with open(polku, "a", encoding="utf-8") as f:
        f.write(json.dumps(kirjaus, sort_keys=True) + "\n")
    return True


def korko_paivalle(korot, p):
    """(kirjaus, takautuva). Viimeisin kirjaus <= p; ennen ensimmaista kirjausta ensimmainen (takautuva=True)."""
    if not korot:
        return OLETUS_KORKO, False
    valittu = None
    for k in korot:
        if k["paiva"] <= p.isoformat():
            valittu = k
    if valittu is None:
        return korot[0], True
    return valittu, False


def tehollinen_apr(kirjaus, maara):
    """Perus-APR koko summalle + porrastettu lisakorko vain porrasvalin osalle (summapainotettu)."""
    if maara <= 0:
        return 0.0
    lisa = sum(r * max(0.0, min(maara, b) - a) for a, b, r in kirjaus.get("porrastus", []))
    return kirjaus["perus"] + lisa / maara


# ---------- simulaatio ----------

def lue_hinnat(markkina, alku, loppu):
    """{symbol: {date: (open, close)}} TAVOITE-kolikoille (ei stablecoinia) jaksolta alku..loppu."""
    ulos = {}
    for s in TAVOITE:
        if s == STABIILI:
            continue
        ulos[s] = {}
        for ts, o, c in markkina.execute("SELECT ts, open, close FROM hinnat WHERE symbol=? AND ts>=? AND ts<=?",
                                         (s, _ms(alku), _ms(loppu))):
            ulos[s][datetime.fromtimestamp(ts / 1000, timezone.utc).date()] = (float(o), float(c))
    return ulos


def viimeinen_paiva(hinnat):
    """Viimeisin paiva, jolta kaikilla kolikoilla on hinta (None, jos ei yhteista paivaa)."""
    yhteiset = None
    for s, h in hinnat.items():
        yhteiset = set(h) if yhteiset is None else yhteiset & set(h)
    return max(yhteiset) if yhteiset else None


def simuloi(hinnat, alku, loppu, hoito, korko, korot=None, alkupaoma=ALKUPAOMA):
    """Paivittainen simulaatio. Palauttaa dictin: arvot [alkupaoma, sulku_1, ...], kaupat, kulut, tasapainotukset,
    kauppaloki [(paiva, symbol, puoli)], jarru (paiva tai None), korkotulo, viimeinen_korko (kirjaus, takautuva, apr) ja osuudet (viimeinen sulku)."""
    korot = korot or []
    kassa, maarat = float(alkupaoma), {}
    arvot, kaupat, kulut, tasap, kauppaloki = [float(alkupaoma)], 0, 0.0, [], []
    huippu, jarru, likvidoitu, korkotulo, viim_korko = float(alkupaoma), None, False, 0.0, None
    viim_tasap_kk = None
    for p in _paivat(alku, loppu):
        avaus, sulku = {}, {}
        for s in hinnat:
            if p not in hinnat[s]:
                raise Peilivirhe("hinta puuttuu: %s %s" % (s, p))
            avaus[s], sulku[s] = hinnat[s][p]
        v_open = kassa + sum(q * avaus[s] for s, q in maarat.items())
        tavoite = None
        if p == alku:
            tavoite = TAVOITE
        elif hoito and jarru is not None and not likvidoitu:
            tavoite = {STABIILI: 1.0}
        elif hoito and jarru is None:
            osuudet = {s: maarat.get(s, 0.0) * avaus[s] / v_open for s in hinnat}
            osuudet[STABIILI] = kassa / v_open
            poikkeama = max(abs(osuudet[s] - w) for s, w in TAVOITE.items())
            if poikkeama > POIKKEAMA or (p.year, p.month) != viim_tasap_kk:
                tavoite = TAVOITE
        if tavoite is not None:
            n_ennen = kaupat
            ehd = []
            for s in sorted(hinnat):
                ero = tavoite.get(s, 0.0) * v_open - maarat.get(s, 0.0) * avaus[s]
                if abs(ero) >= rajat.MIN_KAUPPA_OSUUS * v_open or (ero < 0 and tavoite.get(s, 0.0) == 0.0):
                    ehd.append((s, ero))
            for s, ero in ehd:                      # myynnit ensin
                if ero >= 0:
                    continue
                q = min(maarat.get(s, 0.0), -ero / avaus[s]) if tavoite.get(s, 0.0) > 0 else maarat.get(s, 0.0)
                if q <= 0:
                    continue
                hinta = avaus[s] * (1 - rajat.SLIPPAGE)
                kulu = q * hinta * rajat.KULU
                kassa += q * hinta - kulu
                kulut += kulu + q * avaus[s] * rajat.SLIPPAGE
                maarat[s] = maarat.get(s, 0.0) - q
                kaupat += 1
                kauppaloki.append((p.isoformat(), s, "SELL"))
            for s, ero in ehd:                      # ostot
                if ero <= 0:
                    continue
                ero = min(ero, kassa)
                hinta = avaus[s] * (1 + rajat.SLIPPAGE)
                q = ero / (hinta * (1 + rajat.KULU))
                kulu = q * hinta * rajat.KULU
                kassa -= q * hinta + kulu
                kulut += kulu + q * avaus[s] * rajat.SLIPPAGE
                maarat[s] = maarat.get(s, 0.0) + q
                kaupat += 1
                kauppaloki.append((p.isoformat(), s, "BUY"))
            if tavoite is TAVOITE:
                viim_tasap_kk = (p.year, p.month)
                if p != alku and kaupat > n_ennen:
                    tasap.append(p.isoformat())
            else:
                likvidoitu = True
        if korko:
            kirjaus, takautuva = korko_paivalle(korot, p)
            apr = tehollinen_apr(kirjaus, kassa)
            tulo = kassa * apr / 365.0           # joustava Simple Earn: korko paivittain, korkoa korolle
            kassa += tulo
            korkotulo += tulo
            viim_korko = (kirjaus, takautuva, apr)
        v = kassa + sum(q * sulku[s] for s, q in maarat.items())
        arvot.append(v)
        huippu = max(huippu, v)
        if hoito and jarru is None and 1 - v / huippu >= MAX_PUDOTUS:
            jarru = p.isoformat()               # myynti seuraavan paivan avaukseen (paatos sulun jalkeen)
    v = arvot[-1]
    osuudet = {s: maarat.get(s, 0.0) * sulku[s] / v for s in hinnat} if v > 0 and len(arvot) > 1 else {}
    osuudet[STABIILI] = kassa / v if v > 0 else 0.0
    return {"arvot": arvot, "kaupat": kaupat, "kauppaloki": kauppaloki, "kulut": kulut, "tasapainotukset": tasap, "jarru": jarru,
            "korkotulo": korkotulo, "viimeinen_korko": viim_korko, "osuudet": osuudet}


def pudotus(arvot):
    huippu, pahin = arvot[0], 0.0
    for a in arvot:
        huippu = max(huippu, a)
        pahin = max(pahin, 1 - a / huippu)
    return pahin


VERTAILUT = (("a", "pito", False, False), ("b", "pito+korko", False, True), ("c", "hoito", True, True))


def vertaa(hinnat, alku, loppu, korot=None):
    """{'a'|'b'|'c': simulaatio + nimi, tuotto, pudotus}. Sama lahtopiste kaikille."""
    ulos = {}
    for avain, nimi, hoito, korko in VERTAILUT:
        r = simuloi(hinnat, alku, loppu, hoito, korko, korot)
        r.update({"nimi": nimi, "tuotto": r["arvot"][-1] / r["arvot"][0] - 1, "pudotus": pudotus(r["arvot"])})
        ulos[avain] = r
    return ulos


def mittari(tulos):
    """A1189: hoito (c) voittaa seka pidon (a) etta pidon + koron (b) kulujen jalkeen ja sen suurin pudotus < MAX_PUDOTUS.
    Tuotot ovat valmiiksi kulujen ja koron jalkeen (simuloi). Palauttaa (taytetty, voittaa_a, voittaa_b, pudotus_ok)."""
    c = tulos["c"]
    voittaa_a = c["tuotto"] > tulos["a"]["tuotto"]
    voittaa_b = c["tuotto"] > tulos["b"]["tuotto"]
    pudotus_ok = c["pudotus"] < MAX_PUDOTUS
    return voittaa_a and voittaa_b and pudotus_ok, voittaa_a, voittaa_b, pudotus_ok


def mittaririvi(tulos, kylla="kylla"):
    """Yksi rivi: taytetaanko A1189:n mittari. kylla-sana parametrina (Telegram ASCII, viikkoseuranta aakkosin)."""
    ok, va, vb, po = mittari(tulos)

    def sana(x):
        return kylla if x else "ei"
    return "mittari: voittaa Earn ja pidon %s (A1189: voittaa (a) %s, voittaa (b) %s, pudotus %.2f %% < %.0f %% %s)" % (
        sana(ok), sana(va), sana(vb), tulos["c"]["pudotus"] * 100, MAX_PUDOTUS * 100, sana(po))


def _pros(x, etumerkki=True):
    return ("%+.2f %%" if etumerkki else "%.2f %%") % (x * 100)


def korkorivi(tulos):
    vk = tulos["c"]["viimeinen_korko"] or tulos["b"]["viimeinen_korko"]
    if vk is None:
        return "Korko: ei laskettu"
    kirjaus, takautuva, apr = vk
    return "Korko USDC: %.2f %% (perus %.2f %%, %s, kirjattu %s%s)" % (
        apr * 100, kirjaus["perus"] * 100, kirjaus["lahde"], kirjaus["paiva"],
        "; takautuvasti ennen ensimmaista kirjausta" if takautuva else "")


def raportti(tulos, alku, loppu):
    """Paivaraportti (Telegram ja loki): enintaan 6 rivia, ASCII."""
    paivia = (loppu - alku).days + 1
    rivit = ["Peilisalkku (paperi) %s, pv %d alusta %s; osuudet USDC 77 / BNB 16 / SOL 6 / BTC 1 %%" % (
        loppu.isoformat(), paivia, alku.isoformat())]
    for avain, _n, _h, _k in VERTAILUT:
        r = tulos[avain]
        rivit.append("(%s) %-10s %9.0f USDT %s | suurin pudotus %s | kaupat %d | kulut %.2f USDT%s" % (
            avain, r["nimi"], r["arvot"][-1], _pros(r["tuotto"]), _pros(r["pudotus"], False), r["kaupat"], r["kulut"],
            (" | tasapainotuksia %d" % len(r["tasapainotukset"])) if avain == "c" else ""))
    c = tulos["c"]
    tila = "PUDOTUSRAJA %s: kaikki USDC:ksi (lukko)" % c["jarru"] if c["jarru"] else \
        "viimeisin tasapainotus %s" % (c["tasapainotukset"][-1] if c["tasapainotukset"] else "ei viela (vain aloitusosto)")
    rivit.append("Hoito vs pito: %+.2f %%-yks, vs pito+korko: %+.2f %%-yks; %s; %s" % (
        100 * (c["tuotto"] - tulos["a"]["tuotto"]), 100 * (c["tuotto"] - tulos["b"]["tuotto"]), tila, mittaririvi(tulos)))
    rivit.append(korkorivi(tulos))
    return "\n".join(rivit)


def _ro(polku):
    """Vain luku. retro._ro kestaa myos WAL-kannan ilman -shm-tiedostoa (vientihakemisto, ReadOnlyPaths)."""
    import retro
    return retro._ro(polku)


def main(argv=None):
    import config
    ap = argparse.ArgumentParser(description="Peilisalkku (paperi): pito, pito + korko ja hoito")
    ap.add_argument("--markkina-db", default=config.DB_POLKU)
    ap.add_argument("--korkoloki", default=KORKOLOKI)
    ap.add_argument("--hae-korko", action="store_true", help="hae paivan Simple Earn -korko ja kirjaa se lokiin")
    ap.add_argument("--alku", default=ALKU.isoformat())
    ap.add_argument("--loppu", default=None, help="oletus: viimeisin yhteinen hintapaiva")
    ap.add_argument("--tg-env", default="/srv/kauppa/.env")
    ap.add_argument("--ei-tg", action="store_true")
    a = ap.parse_args(argv)
    if os.path.exists(rajat.PYSAYTYS):
        print("Peilisalkku: PYSAYTETTY (kill switch), ei ajoa")
        return 0
    if a.hae_korko:
        try:
            kirjaa_korko(a.korkoloki, hae_korko(datetime.now(timezone.utc).date()))
        except Exception as e:   # verkko tai data: ajo jatkuu viimeisimmalla kirjauksella, vain tyyppi tulostetaan
            print("Peilisalkku: koron haku epaonnistui (%s), kaytetaan viimeisinta kirjausta" % type(e).__name__)
    alku = date.fromisoformat(a.alku)
    try:
        markkina = _ro(a.markkina_db)
        loppu_raja = date.fromisoformat(a.loppu) if a.loppu else datetime.now(timezone.utc).date()
        hinnat = lue_hinnat(markkina, alku, loppu_raja)
        markkina.close()
        loppu = viimeinen_paiva(hinnat)
        if loppu is None or loppu < alku:
            print("Peilisalkku: ei hintadataa jaksolle")
            return 2
        teksti = raportti(vertaa(hinnat, alku, loppu, lue_korot(a.korkoloki)), alku, loppu)
    except (sqlite3.Error, OSError, Peilivirhe, ValueError) as e:
        print("Peilisalkku: VIRHE (%s)" % type(e).__name__)
        return 2
    print(teksti)
    if not a.ei_tg:
        import llm
        import notify
        try:
            notify.laheta(teksti, llm.lue_env(a.tg_env))
        except llm.LLMVirhe:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
