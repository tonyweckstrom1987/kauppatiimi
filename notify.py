"""Telegram-ilmoitukset. Ei koskaan nosta poikkeusta eika tulosta tokenia.

Kirjaus (oletuksena pois): jos ymparistomuuttuja KAUPPA_TELEGRAM_KIRJAUS on tiedostopolku, jokaisesta
lahetysyrityksesta lisataan lokiin yksi JSON-rivi {aika, lahettaja, luokka, lahti, teksti}. Muoto on sama kuin
agentti-pohjan agentti/tg_kirjaus.py:n lokissa, joten sama renderointi voi lukea sen. Kirjaus tehdaan vasta
lahetyksen jalkeen, eika sen virhe muuta lahetyksen tulosta. Tunnus ja chat-id poistetaan tekstista.
"""
import fcntl
import json
import os
import sys
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

KIRJAUS_ENV = "KAUPPA_TELEGRAM_KIRJAUS"
KIRJAUS_TEKSTI_MAX = 1500
KIRJAUS_MAX_RIVEJA = 300
KIRJAUS_SAILYTA = 200
HALYTYS_ALUT = ("HALYTYS", "H\u00c4LYTYS", "[VIRHE]", "VIRHE")


def _lahettaja():
    nimi = Path(sys.argv[0]).stem if sys.argv and sys.argv[0] else "tuntematon"
    return "kauppatiimi." + ("".join(c if c.isalnum() or c in "_-" else "?" for c in nimi)[:40] or "tuntematon")


def _kirjaa(teksti, lahti, tok, chat):
    """Lisaa rivin lokiin, jos KAUPPA_TELEGRAM_KIRJAUS on asetettu. Ei koskaan nosta poikkeusta."""
    try:
        polku = os.environ.get(KIRJAUS_ENV)
        if not polku or polku == "pois":
            return False
        teksti = "".join(c for c in str(teksti) if c == "\n" or (c >= " " and c != "\x7f"))
        for salainen in (str(tok), str(chat)):
            if salainen:
                teksti = teksti.replace(salainen, "[poistettu]")
        rivi = json.dumps({"aika": datetime.now().astimezone().isoformat(timespec="seconds"),
                           "lahettaja": _lahettaja(),
                           "luokka": "halytys" if teksti.lstrip().upper().startswith(HALYTYS_ALUT) else "muu",
                           "lahti": bool(lahti), "teksti": teksti.strip()[:KIRJAUS_TEKSTI_MAX]}, ensure_ascii=False)
        with open(polku, "a+", encoding="utf-8") as f:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            f.write(rivi + "\n")
            f.flush()
            f.seek(0)
            rivit = f.read().splitlines()
            if len(rivit) > KIRJAUS_MAX_RIVEJA:
                f.seek(0)
                f.truncate()
                f.write("\n".join(rivit[-KIRJAUS_SAILYTA:]) + "\n")
        return True
    except Exception:
        return False


def _laheta(teksti, tok, chat, hae):
    data = urllib.parse.urlencode({"chat_id": chat, "text": teksti[:3500]}).encode()
    try:
        if hae:
            return bool(hae(tok, chat, teksti[:3500]))
        with urllib.request.urlopen("https://api.telegram.org/bot%s/sendMessage" % tok, data=data, timeout=20) as v:
            return json.loads(v.read().decode()).get("ok") is True
    except Exception:
        return False


def laheta(teksti, env, hae=None):
    """Palauttaa True/False. env: TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID."""
    tok, chat = env.get("TELEGRAM_BOT_TOKEN"), env.get("TELEGRAM_CHAT_ID")
    if not tok or not chat:
        return False
    ok = _laheta(teksti, tok, chat, hae)
    _kirjaa(teksti, ok, tok, chat)
    return ok
