"""Saantosalkkukoe (vain paperia, ei kielimallia): automaation kayttokoe. Esirekisterointi:
docs/esirekisterointi-saantokoe-2027.md.

Kolme etukateen kirjattua saantoa, kukin omaan salkkukantaansa:
  (a) trendi      : BTC, kun edellisen paivan sulku > 200 pv keskiarvo, muuten kateinen
  (b) painot      : kiinteat tavoitepainot (PAINOT), tarkistus kerran kuussa, kauppa vain kun
                    jokin osuus poikkeaa tavoitteesta yli KYNNYS
  (c) painot+riski: kuten b, mutta kolikon tavoite on 0, kun sen sulku <= 200 pv keskiarvo (tarkistus paivittain)
Parametrit ovat kiinteita (ei hakua). Kaikki saannot myyvat heti kolikon, jonka tavoite on 0, ja avaavat uuden
position heti, kun signaali sen sallii.

Toteutus nykyisen rakenteen paalle: kaupat tekee salkku.suorita_paiva (samat riskivahdin rajat, kulut, slippage,
paivatappioraja, kauppamaararaja ja hatajarru kuin muilla paperisalkuilla). Tama moduuli ei muuta rajat.py:ta,
riskivahtia eika salkku.py:ta.

Toistettavuus ja turvallisuus:
  - paatos kayttaa vain paivaa D edeltavia sulkuja; toteutus D:n avaushintaan (ei tietoa tulevasta)
  - idempotentti: jo ajettu paiva ohitetaan (kaksoisajo ei tee mitaan, ei virhetta)
  - puuttuva hinta ei tee kauppaa: jos signaalia tai avaushintaa ei voi laskea, positiot pidetaan; jos omistetun
    kolikon hinta puuttuu, paiva ohitetaan kokonaan (ei kauppaa, ei arvostusta) ja seuraava paiva ajetaan normaalisti
  - kuukausitarkistus siirtyy seuraavaan ajettuun paivaan, jos kuun ensimmainen paiva jai ohi
  - saanto c, osittainen data: jos vain osalta kolikoista puuttuu signaali tai avaushinta, muiden kolikoiden signaali
    toteutetaan silti (myynti ei saa jaada odottamaan toisen kolikon dataa); puuttuva kolikko pidetaan ennallaan ja
    kuukausitarkistus siirtyy
  - pitka katko: kun saanto ei ole voinut toimia KATKO_HALYTYS_PV perakkaiseen paivaan, raportin alkuun tulee HALYTYS
  - jokaiselle kaupalle kirjataan syy yhtena lauseena (taulu kauppa_syy) ja jokaiselle paivalle tila (saanto_loki)
  - viimeinen ajettava paiva on viimeisin paiva, jolle KAIKILLA saannon kolikoilla on kynttila (ei vain BTC:lla);
    jos jonkin saannon kolikon data on jaljessa yli KATKO_HALYTYS_PV paivaa, raportin alkuun tulee HALYTYS
  - alkupaiva: ilman --alku-valitsinta ensimmainen ajo kirjaa ajopaivansa (UTC) kantaan aloituspaivaksi, eli koe
    alkaa ensimmaisesta ajastetusta paivasta asennuksen jalkeen. Kokeile siksi kasin vain tilapaiskannalla.

Kaytto: python3 saantokoe.py --saanto a|b|c [--salkku-db P] [--alku YYYY-MM-DD] [--vertailu] [--ei-tg]
"""
import argparse
import os
import sys
from datetime import date, datetime, timedelta, timezone

import claude_salkku
import rajat
import riskivahti
import salkku

SAANNOT = ("a", "b", "c")
KESKIARVO_PV = 200          # liukuvan keskiarvon ikkuna (paivaa ennen paivaa D)
MIN_HAVAINNOT = 190         # ikkunassa vahintaan nain monta sulkua, muuten ei signaalia (ei kauppaa)
KYNNYS = 0.05               # b ja c: kuukausitarkistuksen kauppa vain, kun poikkeama > 5 %-yks
A_KOLIKKO = "BTCUSDT"
# Omistajan paattamat painot (esirekisterointi kohta 7, 24.12.2026). Loput kateista.
PAINOT = {"BTCUSDT": 0.15, "ETHUSDT": 0.15}
KATKO_HALYTYS_PV = 3        # raportti halyttaa, kun saanto ei ole voinut toimia nain moneen perakkaiseen paivaan
OLETUS_DB = "/srv/kauppa/data/salkku_saanto_%s.db"
PV = 86400000

SKEEMA = """
CREATE TABLE IF NOT EXISTS saanto_loki (paiva TEXT PRIMARY KEY, saanto TEXT NOT NULL, tila TEXT NOT NULL,
  syy TEXT NOT NULL, ajettu TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS kauppa_syy (paiva TEXT NOT NULL, symbol TEXT NOT NULL, puoli TEXT NOT NULL,
  syy TEXT NOT NULL, PRIMARY KEY (paiva, symbol, puoli));
"""
TILAT = ("kauppa", "ei_kauppaa", "odottaa_hintaa", "ohitettu", "jarru")


class Saantovirhe(Exception):
    pass


def _ms(p):
    return int(datetime(p.year, p.month, p.day, tzinfo=timezone.utc).timestamp() * 1000)


def kolikot(saanto):
    return {A_KOLIKKO} if saanto == "a" else set(PAINOT)


def viimeiset_paivat(markkina, saanto):
    """{symbol: viimeisin kynttilapaiva tai None} saannon jokaiselle kolikolle."""
    ulos = {}
    for s in sorted(kolikot(saanto)):
        ts = markkina.execute("SELECT MAX(ts) FROM hinnat WHERE symbol=?", (s,)).fetchone()[0]
        ulos[s] = datetime.fromtimestamp(ts / 1000, timezone.utc).date() if ts else None
    return ulos


def viimeinen_ajopaiva(viimeiset):
    """Viimeinen paiva, jolle kaikilla saannon kolikoilla on kynttila, tai None, jos jonkin kolikon data puuttuu.
    (fable/68, loydos 5: jos vain BTC ratkaisee, ETH:n myohastyva kynttila jattaa paivan pysyvasti ohitetuksi.)"""
    if not viimeiset or any(v is None for v in viimeiset.values()):
        return None
    return min(viimeiset.values())


def data_halytys(saanto, viimeiset, tanaan):
    """HALYTYS-rivi, jos jonkin saannon kolikon data on jaljessa yli KATKO_HALYTYS_PV paivaa (normaalisti eilinen
    kynttila on kannassa: viive 1 pv). Kattaa myos tapauksen, jossa yhden kolikon data loppuu kokonaan: silloin
    ajo pysahtyy viimeiseen yhteiseen paivaan eika saanto_lokiin synny katkopaivia, joista muu halytys laukeaisi."""
    jaljessa = sorted(s for s, v in viimeiset.items() if v is None or (tanaan - v).days > KATKO_HALYTYS_PV)
    if not jaljessa:
        return None
    kuvaus = ", ".join("%s %s" % (s, viimeiset[s].isoformat() if viimeiset[s] else "ei dataa") for s in jaljessa)
    return ("HALYTYS: saannon %s hintadata on jaljessa yli %d paivaa (viimeisin kynttila: %s). Ajo odottaa, kunnes "
            "kaikkien kolikoiden data on kannassa." % (saanto, KATKO_HALYTYS_PV, kuvaus))


def aloituspaiva(sal, tanaan):
    """Kokeen alkupaiva (esirekisterointi, paatos 5B): ensimmainen ajastettu paiva asennuksen jalkeen. Ensimmainen
    ajo kirjaa ajopaivansa kantaan; myohemmat ajot lukevat sen. Ensimmainen ajettava paiva on siis ajopaiva itse,
    ja se ajetaan, kun sen kynttila on kannassa (yleensa seuraavan paivan ajossa)."""
    vanha = salkku._hae(sal, "aloituspaiva")
    if vanha:
        return date.fromisoformat(vanha)
    salkku._aseta(sal, "aloituspaiva", tanaan.isoformat())
    return tanaan


# ---------- signaali ja paatos (puhdasta laskentaa) ----------

def signaali(markkina, symbol, paiva):
    """(paalla, sulku, keskiarvo). paalla on None, jos dataa ei ole tarpeeksi (edellisen paivan sulku puuttuu tai
    ikkunassa alle MIN_HAVAINNOT sulkua). Lukee vain sulut paivilta D-KESKIARVO_PV .. D-1."""
    d = _ms(paiva)
    rivit = markkina.execute("SELECT ts, close FROM hinnat WHERE symbol=? AND ts>=? AND ts<?",
                             (symbol, d - KESKIARVO_PV * PV, d)).fetchall()
    sulut = dict(rivit)
    if (d - PV) not in sulut or len(sulut) < MIN_HAVAINNOT:
        return None, sulut.get(d - PV), None
    ka = sum(sulut.values()) / len(sulut)
    edellinen = sulut[d - PV]
    return edellinen > ka, edellinen, ka


def tavoite(saanto, signaalit, puuttuvat=()):
    """Raaka tavoite {symbol: paino} tai None, jos tarvittava signaali puuttuu. signaalit: {symbol: (paalla, sulku, ka)}.
    puuttuvat (vain c): kolikot, joiden dataa ei ole; ne jatetaan tavoitteesta pois eivatka esta muiden signaalia."""
    if saanto == "a":
        paalla = signaalit[A_KOLIKKO][0]
        if paalla is None:
            return None
        return {A_KOLIKKO: 1.0} if paalla else {}
    if saanto == "b":
        return dict(PAINOT)
    if saanto == "c":
        if any(signaalit[s][0] is None for s in PAINOT if s not in puuttuvat):
            return None
        return {s: w for s, w in PAINOT.items() if s not in puuttuvat and signaalit[s][0]}
    raise Saantovirhe("tuntematon saanto")


def _sig_teksti(signaalit, s):
    paalla, sulku, ka = signaalit.get(s, (None, None, None))
    if paalla is None:
        return "%s 200 pv keskiarvoa ei voi laskea" % s
    return "%s edellinen sulku %.2f %s 200 pv keskiarvon %.2f" % (s, sulku, "yli" if paalla else "ei yli", ka)


def paata(saanto, nyky, signaalit, tarkistuspaiva, puuttuvat=()):
    """Palauttaa (rajattu tavoite tai None, syyt {symbol: lause}, paivan syy). None = ei kauppoja.
    nyky: nykyiset painot avaushinnoilla. tarkistuspaiva: kuun ensimmainen ajettu paiva (b ja c).
    puuttuvat (vain c): kolikot ilman dataa; niita ei kaupata, ja kutsuja antaa tarkistuspaiva=False."""
    raaka = tavoite(saanto, signaalit, puuttuvat)
    if raaka is None:
        return None, {}, "signaali puuttuu (hinta puuttuu tai historiaa liian vahan): ei kauppaa, positiot pidetaan"
    rajattu, _h = riskivahti.siisti_ehdotus(raaka, set(raaka))
    syyt = {}
    for s in sorted((set(nyky) | set(rajattu)) - set(puuttuvat)):
        if nyky.get(s, 0.0) > 0 and rajattu.get(s, 0.0) == 0.0:
            syyt[s] = "saanto %s myy %s: %s, tavoite 0" % (
                saanto, s, _sig_teksti(signaalit, s) if s in signaalit else "%s ei kuulu saantoon" % s)
        elif rajattu.get(s, 0.0) > 0 and nyky.get(s, 0.0) <= 0:
            peruste = _sig_teksti(signaalit, s) if saanto in ("a", "c") else "kiintea tavoitepaino"
            syyt[s] = "saanto %s ostaa %s tavoitteeseen %.1f %%: %s" % (saanto, s, rajattu[s] * 100, peruste)
    pk = claude_salkku.poikkeama(nyky, rajattu)
    if syyt and tarkistuspaiva and pk > KYNNYS:   # signaalipaiva on myos kuun tarkistuspaiva: taysi tasapainotus
        for s in sorted(set(nyky) | set(rajattu)):
            syyt.setdefault(s, "saanto %s tasapainottaa %s kuukausitarkistuksessa: poikkeama %.1f %%-yks > kynnys %.0f" % (
                saanto, s, pk * 100, KYNNYS * 100))
        return rajattu, syyt, "signaali muuttui ja kuukausitarkistus: poikkeama %.1f %%-yks > kynnys %.0f" % (
            pk * 100, KYNNYS * 100)
    if syyt:   # vain muuttuneet kolikot; muut pidetaan nykyisessa osuudessa (riskivahti voi silti rajata)
        ehdotus = {s: w for s, w in nyky.items() if s not in syyt and w > 0}
        ehdotus.update({s: rajattu[s] for s in syyt if rajattu.get(s, 0.0) > 0})
        return ehdotus, syyt, "signaali muuttui: " + "; ".join(syyt[s] for s in sorted(syyt))
    if tarkistuspaiva and pk > KYNNYS:
        for s in sorted(set(nyky) | set(rajattu)):
            syyt[s] = "saanto %s tasapainottaa %s kuukausitarkistuksessa: poikkeama %.1f %%-yks > kynnys %.0f" % (
                saanto, s, pk * 100, KYNNYS * 100)
        return rajattu, syyt, "kuukausitarkistus: poikkeama %.1f %%-yks > kynnys %.0f" % (pk * 100, KYNNYS * 100)
    if tarkistuspaiva:
        return None, {}, "kuukausitarkistus: poikkeama %.1f %%-yks <= kynnys %.0f, ei kauppaa" % (pk * 100, KYNNYS * 100)
    return None, {}, "ei signaalin muutosta eika tarkistuspaivaa: ei kauppaa"


# ---------- paivaajo (salkku.suorita_paiva) ----------

def avaa(polku, saanto):
    if saanto not in SAANNOT:
        raise Saantovirhe("tuntematon saanto")
    con = salkku.avaa(polku)
    con.executescript(SKEEMA)
    vanha = salkku._hae(con, "saanto")
    if vanha is None:
        salkku._aseta(con, "saanto", saanto)
    elif vanha != saanto:
        raise Saantovirhe("kanta kuuluu saannolle %s" % vanha)
    return con


def _kirjaa(sal, pstr, saanto, tila, syy, ajettu, kaupat=(), syyt=None):
    with sal:
        sal.execute("INSERT OR REPLACE INTO saanto_loki VALUES (?,?,?,?,?)", (pstr, saanto, tila, syy[:500], ajettu))
        for k in kaupat:
            sal.execute("INSERT OR REPLACE INTO kauppa_syy VALUES (?,?,?,?)", (k[0], k[1], k[2], (syyt or {}).get(k[1], syy)[:300]))


def aja_paiva(sal, markkina, paiva, saanto, ajettu):
    """Yksi paiva. Palauttaa (tila, syy, kaupat). Kutsuja varmistaa, ettei paivaa ole jo ajettu."""
    pstr = paiva.isoformat()
    d = _ms(paiva)
    omat = salkku.positiot(sal)
    puuttuu = sorted(s for s in omat if salkku._hinnat(markkina, s, d) is None)
    if puuttuu:   # arvostus ei onnistu: ei kauppaa, paiva ohitetaan (salkku.suorita_paiva nostaisi Datavirheen)
        syy = "hinta puuttuu omistetulta kolikolta %s: ei kauppaa eika arvostusta" % ", ".join(puuttuu)
        salkku._aseta(sal, "viimeisin_paiva", pstr)
        _kirjaa(sal, pstr, saanto, "ohitettu", syy, ajettu)
        return "ohitettu", syy, []
    jarru = salkku._hae(sal, "jarru") == "1"
    kk = pstr[:7]
    tarkistuspaiva = saanto != "a" and salkku._hae(sal, "saanto_tarkistus_kk") != kk   # a: vain signaali
    signaalit = {s: signaali(markkina, s, paiva) for s in kolikot(saanto)}
    nyky = claude_salkku.nykypainot(sal, markkina, paiva)
    avaus_puuttuu = sorted(s for s in kolikot(saanto) if salkku._hinnat(markkina, s, d) is None)
    puuttuvat = set(avaus_puuttuu) | {s for s in kolikot(saanto) if signaalit[s][0] is None}
    osittain = saanto == "c" and nyky is not None and bool(puuttuvat) and puuttuvat != set(PAINOT)
    if osittain:   # muiden kolikoiden signaali toteutetaan; puuttuva pidetaan ennallaan, kuukausitarkistus siirtyy
        ehdotus, syyt, syy = paata(saanto, nyky, signaalit, False, puuttuvat)
        syy = "osittainen data (%s puuttuu, kuukausitarkistus siirtyy): %s" % (", ".join(sorted(puuttuvat)), syy)
        tila = "kauppa" if ehdotus is not None else "odottaa_hintaa"
    elif nyky is None or avaus_puuttuu:
        ehdotus, syyt = None, {}
        syy = "avaushinta puuttuu (%s): ei kauppaa, positiot pidetaan" % (", ".join(avaus_puuttuu) or "salkku")
        tila = "odottaa_hintaa"
    else:
        ehdotus, syyt, syy = paata(saanto, nyky, signaalit, tarkistuspaiva)
        tila = "kauppa" if ehdotus is not None else ("odottaa_hintaa" if syy.startswith("signaali puuttuu") else "ei_kauppaa")
    if jarru:
        ehdotus, syyt = None, {}
        syy = "hatajarru lukossa: kaikki kateisena, ei ostoja (lukko kunnes omistaja nollaa)"
        tila = "jarru"
    sallitut = kolikot(saanto) | set(omat)
    sim = salkku.suorita_paiva(sal, markkina, paiva, ehdotus, sallitut)
    if not jarru and any(h.startswith("HATAJARRU:") for h in sim["huomautukset"]):   # laukesi paivan alussa
        jarru, tila, syyt = True, "jarru", {}
        syy = "hatajarru lukossa: kaikki kateisena, ei ostoja (lukko kunnes omistaja nollaa)"
    if sim["kaupat"] and (jarru or ehdotus is None):
        syy = "hatajarru: drawdown yli rajan %.0f %%, kaikki kateiseksi" % (rajat.MAX_DRAWDOWN * 100)
        syyt, tila = {}, "jarru"
    elif ehdotus is not None:
        for k in sim["kaupat"]:
            syyt.setdefault(k[1], "riskivahti rajasi %s osuuden (enintaan %.0f %% per kolikko, kateista vahintaan %.0f %%)" % (
                k[1], rajat.MAX_POSITIO * 100, rajat.KATEISPUSKURI_MIN * 100))
    if ehdotus is not None and not sim["kaupat"] and tila != "jarru":
        tila = "ei_kauppaa"
        syy += " (riskivahti tai minimikauppa esti kaupat: %s)" % ("; ".join(sim["huomautukset"])[:200] or "-")
    if tila != "odottaa_hintaa" and not jarru and not osittain:
        salkku._aseta(sal, "saanto_tarkistus_kk", kk)
    _kirjaa(sal, pstr, saanto, tila, syy, ajettu, sim["kaupat"], syyt)
    return tila, syy, sim["kaupat"]


def aja(sal, markkina, saanto, alku, loppu, ajettu=None):
    """Ajaa paivat alku (tai viimeisin ajettu + 1) .. loppu. Idempotentti. Palauttaa [(paiva, tila, syy, kaupat)]."""
    ajettu = ajettu or datetime.now(timezone.utc).isoformat(timespec="seconds")
    edellinen = salkku._hae(sal, "viimeisin_paiva")
    p = alku if edellinen is None else max(alku, date.fromisoformat(edellinen) + timedelta(days=1))
    if edellinen is None and loppu >= alku:
        salkku._aseta(sal, "aloituspaiva", alku.isoformat())
    ulos = []
    while p <= loppu:
        tila, syy, kaupat = aja_paiva(sal, markkina, p, saanto, ajettu)
        ulos.append((p, tila, syy, kaupat))
        p += timedelta(days=1)
    return ulos


# ---------- mittarit ja vertailut ----------

def pudotus(arvot):
    huippu, pahin = None, 0.0
    for a in arvot:
        huippu = a if huippu is None else max(huippu, a)
        if huippu > 0:
            pahin = max(pahin, 1 - a / huippu)
    return pahin


def salkun_mittarit(sal):
    """Saantosalkun mittarit kannasta: loppuarvo, tuotto, suurin pudotus, kaupat, kulut, myohastyneet paivat."""
    alku = float(salkku._hae(sal, "alkupaoma"))
    arvot = salkku._arvohistoria(sal)
    n, kulut = sal.execute("SELECT COUNT(*), COALESCE(SUM(kulu + slippage_kulu), 0) FROM kaupat").fetchone()
    tilat = dict(sal.execute("SELECT tila, COUNT(*) FROM saanto_loki GROUP BY tila").fetchall())
    myohassa, katkot, juoksu = 0, [], 0
    for (tila,) in sal.execute("SELECT tila FROM saanto_loki ORDER BY paiva"):
        if tila in ("odottaa_hintaa", "ohitettu"):
            juoksu += 1
        elif juoksu:
            katkot.append(juoksu)
            juoksu = 0
    nykyinen = juoksu          # katko, joka on yha kaynnissa viimeisimpana ajettuna paivana
    if juoksu:
        katkot.append(juoksu)
    for pstr, aj in sal.execute("SELECT paiva, ajettu FROM saanto_loki"):
        try:
            if datetime.fromisoformat(aj).date() > date.fromisoformat(pstr) + timedelta(days=1):
                myohassa += 1
        except ValueError:
            myohassa += 1
    return {"loppuarvo": arvot[-1], "tuotto": arvot[-1] / alku - 1, "pudotus": pudotus(arvot), "kaupat": n,
            "kulut": kulut, "viivastyneet": tilat.get("odottaa_hintaa", 0) + tilat.get("ohitettu", 0),
            "katkot": len(katkot), "pitkat_katkot": sum(1 for k in katkot if k > 1), "pisin_katko": max(katkot or [0]),
            "ajettu_myohassa": myohassa, "tilat": tilat, "nykyinen_katko": nykyinen}


def vertailut(markkina, alku, loppu, alkupaoma=None):
    """Vertailut samasta alkupaivasta ja paaomasta: BTC osta ja pida, BTC kuukausiosto (12 eraa), pelkka kateinen.
    Kayttaa passiivinen_kk.simuloi (samat kulut). Palauttaa {nimi: mittarit} tai nostaa salkku.Datavirhe."""
    import passiivinen_kk as pk
    a = float(alkupaoma if alkupaoma is not None else rajat.ALKUPAOMA)
    h = {"open": {}, "close": {}}
    for ts, o, c in markkina.execute("SELECT ts, open, close FROM hinnat WHERE symbol=? AND ts>=? AND ts<=?",
                                     (A_KOLIKKO, _ms(alku), _ms(loppu))):
        p = datetime.fromtimestamp(ts / 1000, timezone.utc).date()
        h["open"][p], h["close"][p] = float(o), float(c)
    ulos = {}
    for nimi, era, erat in (("BTC osta ja pida", a, 1), ("BTC kuukausiosto", a / pk.ERIA, pk.ERIA)):
        r = pk.simuloi({A_KOLIKKO: h}, {A_KOLIKKO: 1.0}, alku, loppu, era, erat=erat, alkukassa=a)
        arvot = [a] + [v for _, v in r["arvot"]]
        ulos[nimi] = {"loppuarvo": arvot[-1], "tuotto": arvot[-1] / a - 1, "pudotus": pudotus(arvot),
                      "kaupat": len(r["kaupat"]), "kulut": r["kulut"]}
    ulos["pelkka kateinen"] = {"loppuarvo": a, "tuotto": 0.0, "pudotus": 0.0, "kaupat": 0, "kulut": 0.0}
    return ulos


def raportti(saanto, tulokset, mittari, vertailu=None, halytykset=()):
    """Lyhyt ASCII-raportti (Telegram ja loki). halytykset: valmiit HALYTYS-rivit raportin alkuun."""
    rivit = ["Saantosalkku %s (paperi): arvo %.0f USDT %+.2f %% | suurin pudotus %.2f %% | kaupat %d | kulut %.2f USDT" % (
        saanto, mittari["loppuarvo"], mittari["tuotto"] * 100, mittari["pudotus"] * 100, mittari["kaupat"], mittari["kulut"])]
    if mittari.get("nykyinen_katko", 0) >= KATKO_HALYTYS_PV:
        rivit.insert(0, "HALYTYS: saanto %s ei ole voinut toimia %d paivaan (hinta tai signaali puuttuu). Arvo on viimeiselta "
                     "arvostetulta paivalta. Omistajan paatos tarvitaan." % (saanto, mittari["nykyinen_katko"]))
    rivit[:0] = [h for h in halytykset if h]
    for p, tila, syy, kaupat in tulokset[-3:]:
        rivit.append("%s %s: %s" % (p.isoformat(), tila, syy[:200]))
    if not tulokset:
        rivit.append("ei uutta paivaa (jo ajettu)")
    if mittari["viivastyneet"] or mittari["ajettu_myohassa"]:
        rivit.append("Viivastyneet paivat: %d (hinta puuttui; katkoja %d, yli 1 pv %d, pisin %d pv), myohassa ajetut: %d" % (
            mittari["viivastyneet"], mittari["katkot"], mittari["pitkat_katkot"], mittari["pisin_katko"],
            mittari["ajettu_myohassa"]))
    for nimi, v in (vertailu or {}).items():
        rivit.append("Vertailu %s: %+.2f %% (ero %+.2f %%-yks) | pudotus %.2f %% | kaupat %d | kulut %.2f" % (
            nimi, v["tuotto"] * 100, (mittari["tuotto"] - v["tuotto"]) * 100, v["pudotus"] * 100, v["kaupat"], v["kulut"]))
    return "\n".join(rivit)


def main(argv=None, tanaan=None):
    ap = argparse.ArgumentParser(description="Saantosalkkukoe (paperi, ei kielimallia, automaation kayttokoe)")
    ap.add_argument("--saanto", choices=SAANNOT, required=True)
    ap.add_argument("--salkku-db", default=None)
    ap.add_argument("--alku", default=None,
                    help="alkupaiva; oletus: ensimmaisen ajon paiva (UTC), joka kirjataan kantaan")
    ap.add_argument("--vertailu", action="store_true", help="lisaa vertailut samasta alkupaivasta")
    ap.add_argument("--tg-env", default="/srv/kauppa/.env")
    ap.add_argument("--ei-tg", action="store_true")
    a = ap.parse_args(argv)
    if os.path.exists(rajat.PYSAYTYS):
        print("Saantosalkku: PYSAYTETTY (kill switch), ei ajoa")
        return 0
    import config
    import db
    tanaan = tanaan or datetime.now(timezone.utc).date()
    try:
        markkina = db.avaa(config.DB_POLKU)
        sal = avaa(a.salkku_db or OLETUS_DB % a.saanto, a.saanto)
        alku = date.fromisoformat(a.alku) if a.alku else aloituspaiva(sal, tanaan)
        viimeiset = viimeiset_paivat(markkina, a.saanto)
        halytys = data_halytys(a.saanto, viimeiset, tanaan)
        loppu = viimeinen_ajopaiva(viimeiset)
        tulokset = aja(sal, markkina, a.saanto, alku, loppu) if loppu is not None else []
        if salkku._hae(sal, "viimeisin_paiva") is None:
            teksti = "Saantosalkku %s: koe alkaa %s; ensimmainen paiva ajetaan, kun sen hinnat ovat kannassa" % (
                a.saanto, alku)
            if halytys:
                teksti = halytys + "\n" + teksti
            print(teksti)
            if halytys or salkku._hae(sal, "alkuviesti") != alku.isoformat():   # alkuviesti kerran, halytys aina
                salkku._aseta(sal, "alkuviesti", alku.isoformat())
                _laheta(teksti, a)
            return 2 if halytys else 0
        vert = vertailut(markkina, alku, loppu) if a.vertailu and loppu is not None else None
        teksti = raportti(a.saanto, tulokset, salkun_mittarit(sal), vert, [halytys])
    except Exception as e:   # sqlite, data ym.: vain tyyppi, ja halytys (ExecStart=- ohittaa paluukoodin)
        teksti = "Saantosalkku %s HALYTYS: VIRHE (%s), paiva jai ajamatta" % (a.saanto, type(e).__name__)
        print(teksti)
        _laheta(teksti, a)
        return 2
    print(teksti)
    _laheta(teksti, a)
    return 2 if halytys else 0


def _laheta(teksti, a):
    if a.ei_tg:
        return
    try:
        import llm
        import notify
        notify.laheta(teksti, llm.lue_env(a.tg_env))
    except Exception as e:   # lahetys ei saa kaataa ajoa; vain tyyppi
        print("Telegram-lahetys epaonnistui (%s)" % type(e).__name__)


if __name__ == "__main__":
    sys.exit(main())
