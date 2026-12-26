# Illan paivaretro: asennusohje Tonylle

Ajastintiedostot ovat tassa malleina (`.malli`), koska `.service`- ja `.timer`-tiedostot ovat tiimin rajattuja tiedostoja.
Tony kopioi ne itse kauppatiimin konttiin, kun PR on yhdistetty.

1. Paivita koodi konttiin (retro.py:ssa on uusi valitsin `--paiva`).
2. Kopioi mallit ilman `.malli`-paatetta hakemistoon `/etc/systemd/system/`:
   `kauppa-retro-paiva.service` ja `kauppa-retro-paiva.timer`.
3. `systemctl daemon-reload && systemctl enable --now kauppa-retro-paiva.timer`
4. Tarkista: `systemctl list-timers kauppa-retro-paiva.timer` ja ensimmaisen ajon jalkeen
   `journalctl -u kauppa-retro-paiva.service -n 20` seka `cat /srv/kauppa/havainnot/havainnot.md`.

Paivatila ei kutsu LLM:aa eika lahetä Telegramia. Ajo tulostaa yhden rivin lokiin. Sunnuntain viikkoretro (`kauppa-retro.timer`) jatkaa ennallaan ja säilyttää paivaosan.

# Sääntösalkun käyttökoe: asennusohje Tonylle (ehdotus, ei asennettu)

Mallit: `kauppa-saantokoe.service.malli` ja `kauppa-saantokoe.timer.malli`. Ajo käyttää vain paperirahaa eikä kutsu
kielimallia. Se lähettää joka päivä kolme lyhyttä raporttia (säännöt a, b ja c) samaan Telegram-kanavaan kuin muut
salkut. Hälytys on raportin ensimmäinen rivi.

1. Yhdistä PR ja päivitä koodi konttiin (`saantokoe.py`).
2. Älä aja `saantokoe.py`:tä käsin oletuskannalla ennen asennusta: ensimmäinen ajo kirjaa alkupäivän kantaan.
   Kokeile tarvittaessa tilapäiskannalla:
   `python3 saantokoe.py --saanto c --salkku-db /tmp/saanto-kokeilu.db --ei-tg`
3. Kopioi mallit ilman `.malli`-päätettä hakemistoon `/etc/systemd/system/`:
   `kauppa-saantokoe.service` ja `kauppa-saantokoe.timer`.
4. `systemctl daemon-reload && systemctl enable --now kauppa-saantokoe.timer`
   (`--now` ei aja palvelua heti, vaan käynnistää ajastimen; ensimmäinen ajo on seuraava klo 09.40 UTC.)
5. Tarkista: `systemctl list-timers kauppa-saantokoe.timer`. Ensimmäisen ajon jälkeen
   `journalctl -u kauppa-saantokoe.service -n 30` näyttää rivin "koe alkaa PVM" jokaiselle säännölle.
   Seuraavana päivänä raportissa näkyy ensimmäinen ajettu päivä.

Hälytykset (raportin ensimmäinen rivi alkaa sanalla HALYTYS):
- sääntö ei ole voinut toimia kolmeen peräkkäiseen päivään (hinta tai signaali puuttuu)
- jonkin säännön kolikon viimeisin hinta on yli kolme päivää vanha (esimerkiksi lataus on lakannut)
- ajo kaatui virheeseen (vain virheen tyyppi näkyy)

Rajoitus: jos ajastin ei käynnisty lainkaan, viestejä ei tule, eikä mikään hälytä siitä automaattisesti. Sykemittari
valvoo vain listassa `rajat.SALKUT` olevia salkkuja, eikä sääntösalkkuja ole siinä. Viestin puuttuminen on siksi
merkki tarkistaa ajastin.

Poisto: `systemctl disable --now kauppa-saantokoe.timer`. Kannat (`/srv/kauppa/data/salkku_saanto_*.db`) säilyvät.
