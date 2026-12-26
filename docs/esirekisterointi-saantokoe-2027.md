# Esirekisteröinti: sääntösalkun käyttökoe (paperirahaa)

Kirjattu ensimmäisen kerran 23.12.2026 ja kirjoitettu uudelleen 24.12.2026 omistajan päätösten mukaan, ennen kuin
koe on alkanut. Kokeen dataa ei ole laskettu välissä. Tämä ei ole sijoitusneuvo eikä tuottolupaus. Kaikki on
paperirahaa: ei pörssiavaimia eikä oikeita toimeksiantoja.

**Mitä koe mittaa:** koe on automaation käyttökoe, ei säännön valinta. Se mittaa, toimiiko sääntösalkku itsekseen:
ajettiinko joka päivä, oliko dataa, tuliko hälytys silloin kun pitää ja tehtiinkö säännön vaatimat kaupat ajallaan.
Koe ei valitse parasta sääntöä eikä arvioi tuottoa. Paperilla kulut ovat laskennalliset, joten koe ei voi todistaa
myöskään kulujen toteutumista.

**Hyväksyntä:** omistaja hyväksyy tämän sivun ja asentaa ajastuksen (`ajastin-mallit/`). Ennen sitä ajoa ei käynnistetä.

## 1. Säännöt (parametrit kiinteät, ei hakua)
Kaikki säännöt: päätös edellisen päivän päätöshinnalla, kauppa päivän avaushintaan, kulut `rajat.KULU` + `rajat.SLIPPAGE`
(0,1 % + 0,1 %), riskivahdin rajat ja hätäjarru kuten muissa paperisalkuissa (`salkku.suorita_paiva`). Ei kielimallia.

- **(a) Trendi:** BTC kun edellisen päivän päätöshinta on yli 200 päivän keskiarvon, muuten käteinen.
- **(b) Kiinteät painot:** BTC 15 %, ETH 15 %, käteinen 70 %. Tarkistus kerran kuussa (kuun ensimmäinen ajettu päivä).
  Kauppa vain, jos jokin osuus poikkeaa tavoitteesta yli 5 prosenttiyksikköä.
- **(c) b + riskiraja:** kuten b, mutta kolikon tavoite on 0, kun sen päätöshinta on 200 päivän keskiarvossa tai alle.
  Signaali tarkistetaan päivittäin; muu tasapainotus kuten b.

Yhteiset kiinteät arvot: keskiarvo 200 päivää, vähintään 190 havaintoa ikkunassa, kynnys 5 %-yks.
Sääntö myy aina kolikon, jonka tavoite on 0. Uusi positio avataan heti, kun signaali sen sallii.
Signaalin muuttuessa vain muuttunutta kolikkoa kaupataan; muut pysyvät nykyisessä osuudessaan, paitsi jos sama päivä
on kuun tarkistuspäivä ja poikkeama ylittää kynnyksen. Testit (`test_saantokoe.py`) lukitsevat nämä luvut ja rajatapaukset.

Riskirajat pysyvät samoina kuin muissa paperisalkuissa: enintään 15 % per kolikko ja 90 % yhteensä. Säännön (a)
BTC-osuus on siksi enintään 15 % kauppapäivänä. Kauppapäivinä riskivahti leikkaa myös yli 15 %:iin kasvaneet osuudet.

## 2. Puuttuva hintadata ja ajopäivä
- **Omistetun kolikon puuttuva hinta jäädyttää salkun:** jos salkun omistamalta kolikolta puuttuu päivän hinta, koko
  päivä ohitetaan. Kauppaa ei tehdä eikä salkkua arvosteta, koska hintaa ei keksitä. Myös säännön c riskiraja odottaa
  katkon ajan. Tämä hyväksyttiin tietoisesti (päätös 4A), koska vaihtoehto vaatisi muutoksen lukittuun `salkku.py`:hyn.
- **Säännössä c yhden kolikon puuttuva data** (signaali tai avaushinta, kun kolikkoa ei omisteta) ei estä toisen
  kolikon signaalia: kolikko, jonka data on kunnossa, myydään tai ostetaan signaalinsa mukaan, puuttuva kolikko pidetään
  ennallaan ja kuukausitarkistus siirtyy ensimmäiseen päivään, jona kaikkien kolikoiden data on saatavilla.
- **Ajon viimeinen päivä** on viimeisin päivä, jolle kaikilla säännön kolikoilla on hinta (ei vain BTC:llä). Jos ETH:n
  päivä myöhästyy, päivää ei ajeta ohitettuna, vaan ajo odottaa sitä seuraavaan ajastettuun ajoon.
- **Hälytykset:** kun sääntö ei ole voinut toimia kolmeen peräkkäiseen päivään, raportti alkaa hälytyksellä. Raportti
  hälyttää myös, jos jonkin säännön kolikon viimeisin hinta on yli kolme päivää vanha (esimerkiksi yhden kolikon
  lataus on lakannut), ja jos ajo kaatuu virheeseen. Hälytys menee samaan Telegram-kanavaan kuin muiden salkkujen raportit.

## 3. Mitattavat asiat
Mittarit luetaan kannasta (`saanto_loki`, `kaupat`, `kauppa_syy`) ja raportoidaan kuukausittain sekä kokeen lopussa.

1. **Ajettiinko joka päivä:** jokaiselle päivälle alusta viimeiseen ajopäivään on rivi `saanto_loki`-taulussa, ja
   ajo tapahtui viimeistään päivää seuraavana päivänä (mittari `ajettu_myohassa`).
2. **Oliko dataa:** päivät, joina hinta tai signaali puuttui (tilat `odottaa_hintaa` ja `ohitettu`), katkojen määrä ja
   pisin katko päivinä.
3. **Tuliko hälytys:** jokaisesta vähintään kolmen päivän katkosta, datan jäljessä olosta ja ajovirheestä tuli
   hälytys. Tämä tarkistetaan vertaamalla katkoja ja virheitä ajolokiin (`journalctl`) ja Telegram-viesteihin.
4. **Tehtiinkö kaupat ajallaan:** säännön vaatima kauppa tehtiin samana päivänä, jona signaali sen vaati. Myöhästyneet
   kaupat ja syy (katko, jarru, riskivahti) kirjataan. Huom: mittari `pitkat_katkot` laskee kaikki yli päivän katkot,
   ei vain niitä, joiden aikana signaali vaati kauppaa; myöhästyneet kaupat tarkistetaan siksi `kauppa_syy`-taulusta.

Raportissa näkyvät myös arvo, suurin pudotus, kaupat ja kulut sekä vertailut (BTC osta ja pidä koko pääomalla,
kuukausiosto ja pelkkä käteinen). Niillä ei valita sääntöä eikä arvioida koetta. Vertailut ovat eri sijoitusasteella
kuin sääntösalkku (enintään 15 % per kolikko), joten ero kertoo lähinnä sijoitusasteen erosta.

Kokeessa ei ole valintaperustetta eikä hylkäysrajoja. Aiempi versio valitsi säännön pienimmän pudotuksen perusteella,
ja siinä oli rajat kuluille sekä kaupoille puuttuvalla hinnalla tai kaksoisajolla. Ne poistettiin, koska ne eivät
mitanneet tavoitetta eivätkä voineet laueta paperilla: paperikulu on aina laskettu kulu, ja koodi estää kaupan
puuttuvalla hinnalla ja kaksoisajossa.

## 4. Jakso
- **Alkupäivä:** ensimmäinen ajastettu päivä asennuksen jälkeen, ei kiinteä päivämäärä. Ensimmäinen ajastettu ajo
  kirjaa ajopäivänsä (UTC) kunkin säännön kantaan aloituspäiväksi, ja raportti kertoo sen. Käsin ajettuja kokeiluja
  ennen asennusta tehdään vain tilapäiskannalla, jotta alkupäivä ei lukitu väärin.
- **Kesto:** 60–90 päivää alkupäivästä. Ensimmäinen arvio 60 päivän kohdalla, ja viimeistään 90 päivän kohdalla
  omistaja päättää jatkosta: jatketaanko, lopetetaanko vai kirjataanko uusi esirekisteröinti ennen seuraavaa jaksoa.
- **Rajoitus:** 60–90 päivää antaa ensimmäisen kuvan käyttövarmuudesta (2–3 kuukausitarkistusta). Harvinaiset
  tilanteet, kuten pitkä datakatko tai hätäjarru, voivat jäädä näkemättä. Koe ei voi todistaa, että sääntö tuottaa
  enemmän tai vähemmän kuin osta ja pidä.

## 5. Hätäjarru ja paluu
Jarru (`rajat.MAX_DRAWDOWN`, 25 % huipusta) myy kaiken seuraavan päivän avauksessa ja lukitsee salkun käteiseen.
Lukko pysyy kuukausia, koska käteisen arvo ei nouse: pudotus huipusta pysyy yli rajan, ja pelkkä nollaus
(`salkku.nollaa_jarru`) lukitsee salkun uudelleen jo seuraavana päivänä. Käyttökokeessa jarrun laukeaminen kirjataan
tapahtumana (tila `jarru`). Paluusääntö jää omistajan päätettäväksi (kohta 7).

## 6. Rytmi
- Päivittäin: ajastettu ajo kaikille kolmelle säännölle ja raportti (hälytykset ensin).
- Kuukausittain: lyhyt yhteenveto kohdan 3 mittareista.
- 60 ja viimeistään 90 päivän kohdalla: arvio ja omistajan päätös jatkosta.
- Virheet korjataan heti, ja korjaus kirjataan. Sääntöä ei muuteta tuloksen perusteella kesken jakson.

## 7. Omistajan päätökset
- **Mitä koe mittaa:** automaation käyttökoe, ei valintaa (päätetty 24.12.2026).
- **Kesto:** 60–90 päivää, sitten päätös jatkosta (päätetty 24.12.2026).
- **Puuttuva hintadata:** omistetun kolikon puuttuva hinta jäädyttää salkun, kolmen päivän katko hälyttää
  (päätetty 24.12.2026).
- **Alkupäivä:** ensimmäinen ajastettu päivä asennuksen jälkeen (päätetty 24.12.2026).
- **Painot ja rajat:** BTC 15 %, ETH 15 %, käteinen 70 %; enintään 15 % per kolikko (pysyvät ennallaan).
- **Muut paperisalkut** jatkavat ennallaan.
- **Avoin:** paluusääntö hätäjarrun jälkeen. Ehdotus (vaatii omistajan päätöksen ja muutoksen lukittuun koodiin):
  paluu aikaisintaan 30 päivän kuluttua, vain kirjallisella hyväksynnällä ja kun säännön oma signaali on päällä;
  huippu lasketaan uudelleen paluupäivästä.
