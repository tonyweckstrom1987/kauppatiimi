"""Toteutuneet tulokset (FIFO) salkun kantaan jokaisesta myynnista. Laskenta vain kirjanpito.fifo:lla (ei omaa laskentaa).
Taulu toteutuneet: kauppa_id = myyntikaupan id kaupat-taulussa. Kirjaus on idempotentti ja tayttaa myos aiemmat myynnit.
Kaytto (vain luku, CSV veroilmoitusta varten): python3 -m toteutuneet SALKKU.db [VVVV]"""
import csv
import sqlite3
import sys
import urllib.parse

import kirjanpito

SKEEMA = """CREATE TABLE IF NOT EXISTS toteutuneet (
  kauppa_id INTEGER PRIMARY KEY, paiva TEXT NOT NULL, symbol TEXT NOT NULL, maara REAL NOT NULL,
  tulo REAL NOT NULL, hankintameno REAL NOT NULL, voitto REAL NOT NULL)"""
SARAKKEET = ("kauppa_id", "paiva", "symbol", "maara", "tulo", "hankintameno", "voitto")
TOLERANSSI = 1e-6


def laske(con):
    """Kaikki myynnit FIFO-tuloksineen: [(kauppa_id, paiva, symbol, maara, tulo, hankintameno, voitto)].
    Nostaa ValueError, jos kirjanpito ei tasmaa (esim. myynti yli omistuksen)."""
    rivit = con.execute("SELECT id, paiva, symbol, puoli, maara, hinta, kulu FROM kaupat ORDER BY id").fetchall()
    real = kirjanpito.fifo([tuple(r[1:]) for r in rivit])
    myynnit = [r[0] for r in rivit if r[3] == "SELL"]
    if len(real) != len(myynnit):
        raise ValueError("myyntien maara ei tasmaa")
    return [(i,) + tuple(x) for i, x in zip(myynnit, real)]


def kirjaa(con):
    """Kirjaa puuttuvat myynnit tauluun toteutuneet. Palauttaa uusien rivien maaran.
    Jo kirjattua rivia ei ylikirjoiteta; jos se poikkeaa uudesta laskennasta, nostaa ValueError (kirjanpito muuttunut)."""
    rivit = laske(con)
    with con:
        con.execute(SKEEMA)
        vanhat = {r[0]: r for r in con.execute("SELECT %s FROM toteutuneet" % ", ".join(SARAKKEET))}
        uudet = []
        for r in rivit:
            v = vanhat.get(r[0])
            if v is None:
                uudet.append(r)
            elif v[1:3] != r[1:3] or any(abs(a - b) > TOLERANSSI for a, b in zip(v[3:], r[3:])):
                raise ValueError("kirjattu tulos poikkeaa laskennasta (kauppa %d)" % r[0])
        con.executemany("INSERT INTO toteutuneet VALUES (?,?,?,?,?,?,?)", uudet)
    return len(uudet)


def vuosisumma(con, vuosi):
    """(myyntien maara, toteutunut tulos) taulusta toteutuneet annetulle vuodelle."""
    n, s = con.execute("SELECT COUNT(*), COALESCE(SUM(voitto), 0) FROM toteutuneet WHERE substr(paiva, 1, 4)=?",
                       (str(vuosi),)).fetchone()
    return n, s


def main(argv, ulos=sys.stdout):
    if len(argv) < 2 or (len(argv) > 2 and not (argv[2].isdigit() and len(argv[2]) == 4)):
        print("kaytto: python3 -m toteutuneet SALKKU.db [VVVV]", file=sys.stderr)
        return 2
    try:
        con = sqlite3.connect("file:%s?mode=ro" % urllib.parse.quote(argv[1]), uri=True, timeout=10)
        try:
            rivit = laske(con)
        finally:
            con.close()
    except (sqlite3.Error, ValueError) as e:
        print("virhe: %s" % type(e).__name__, file=sys.stderr)
        return 1
    if len(argv) > 2:
        rivit = [r for r in rivit if r[1][:4] == argv[2]]
    w = csv.writer(ulos)
    w.writerow(SARAKKEET)
    for r in rivit:
        w.writerow([r[0], r[1], r[2]] + ["%.8f" % x for x in r[3:]])
    w.writerow(["yhteensa", "", "", "", "", "", "%.8f" % sum(r[6] for r in rivit)])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
