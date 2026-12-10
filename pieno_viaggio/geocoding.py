"""Dal nome di un luogo alle coordinate, con Photon (Komoot) su dati OpenStreetMap.

Versione ridotta della ricerca di Meteo in Viaggio (``meteo_viaggio/photon.py``):
stesso servizio, stesse regole di ordinamento — prima i centri abitati, poi i
luoghi notevoli e gli indirizzi, per ultime regioni e nazioni, il cui punto è
un centroide che spesso non sta su una strada. Qui niente esonimi: il
pianificatore lavora sui distributori italiani.

In più si accettano coordinate scritte a mano ("42.4492, 12.4117"): servono
per le tappe che non hanno un nome cercabile, come l'uscita di un casello.
"""
from __future__ import annotations

import logging
import re

import requests

from .models import Place

log = logging.getLogger(__name__)

PHOTON_URL = "https://photon.komoot.io/api/"
USER_AGENT = "PienoInViaggio/0.1 (pianificatore di soste carburante)"
FUOCO_ITALIA = (42.5, 12.5)     # preferenza, non filtro
MAX_ALTERNATIVE = 6

_INSEDIAMENTI = {"city", "town", "village", "hamlet", "locality", "district"}
_LUOGHI_NOTEVOLI = {"other"}
_INDIRIZZI = {"street", "house"}
_AREE = {"state", "county", "country"}
_CONTORNO = ("city", "county", "state", "country")

_RE_COORDINATE = re.compile(r"^\s*(-?\d{1,2}(?:\.\d+)?)\s*[,;\s]\s*(-?\d{1,3}(?:\.\d+)?)\s*$")


def parse_coordinates(text: str) -> Place | None:
    m = _RE_COORDINATE.match(text or "")
    if not m:
        return None
    lat, lon = float(m.group(1)), float(m.group(2))
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    return Place(f"{lat:.5f}, {lon:.5f}", lat, lon)


def _etichetta(props: dict) -> str:
    nome = str(props.get("name") or "").strip()
    pezzi = [nome] if nome else []
    for chiave in _CONTORNO:
        valore = props.get(chiave)
        if valore and str(valore) not in pezzi:
            pezzi.append(str(valore))
    return ", ".join(pezzi) if pezzi else "(senza nome)"


def _priorita(props: dict) -> int:
    tipo = str(props.get("type") or "other")
    if tipo in _INSEDIAMENTI:
        return 0
    if tipo in _LUOGHI_NOTEVOLI:
        return 1
    if tipo in _INDIRIZZI:
        return 2
    return 3


def search_places(text: str, size: int = MAX_ALTERNATIVE, http_get=requests.get,
                  timeout: int = 10) -> list[Place]:
    """Le interpretazioni possibili di un luogo, dalla più probabile.

    Lista vuota se non si trova niente o se Photon non risponde: la ricerca non
    deve mai far cadere l'app.
    """
    testo = (text or "").strip()
    if not testo:
        return []
    coordinate = parse_coordinates(testo)
    if coordinate:
        return [coordinate]
    params = {"q": testo, "limit": size * 3, "lang": "default",
              "lat": FUOCO_ITALIA[0], "lon": FUOCO_ITALIA[1]}
    try:
        risposta = http_get(PHOTON_URL, params=params, headers={"User-Agent": USER_AGENT},
                            timeout=timeout)
        risposta.raise_for_status()
        features = (risposta.json() or {}).get("features") or []
    except Exception as exc:  # noqa: BLE001 — servizio giù: nessun suggerimento
        log.warning("Photon non risponde per '%s': %s", testo, exc)
        return []

    trovati: list[tuple[int, Place]] = []
    visti: set[tuple] = set()
    for f in features:
        coord = (f.get("geometry") or {}).get("coordinates") or []
        props = f.get("properties") or {}
        tipo = str(props.get("type") or "other")
        if len(coord) < 2 or tipo not in (_INSEDIAMENTI | _LUOGHI_NOTEVOLI | _INDIRIZZI | _AREE):
            continue
        etichetta = _etichetta(props)
        chiave = (etichetta, round(float(coord[1]), 3), round(float(coord[0]), 3))
        if chiave in visti:
            continue
        visti.add(chiave)
        trovati.append((_priorita(props), Place(etichetta, float(coord[1]), float(coord[0]))))
    trovati.sort(key=lambda t: t[0])
    return [p for _, p in trovati[:size]]
