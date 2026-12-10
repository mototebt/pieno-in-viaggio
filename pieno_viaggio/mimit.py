"""Distributori, prezzi e orari dall'Osservaprezzi carburanti del MIMIT.

Due canali, con le lezioni già pagate dal progetto TCO Auto
(``notes/ingest-fonti.md`` di quel repository):

**I CSV giornalieri** (anagrafica degli impianti + prezzi alle 8). Due file per
tutta Italia, ~7 MB: è il modo più rapido per trovare i distributori lungo un
percorso, e l'unico che dica se un impianto è **autostradale**. Trappole note:

- separatore ``|``, prima riga ``Estrazione del AAAA-MM-GG``;
- alcune righe hanno un ``|`` dentro i campi liberi: si scartano (sono poche);
- ``NA`` è Napoli, non un dato mancante (qui si legge tutto come testo);
- dal 19 ottobre 2026 ``www.mimit.gov.it`` risponde **solo dall'Italia**: il
  blocco non rifiuta la connessione, la lascia cadere. Per questo il timeout di
  connessione è corto e c'è la riserva.

**L'API dietro la ricerca pubblica** (``carburanti.mise.gov.it/ospzApi``),
che risponde da ovunque. Serve per due cose:

- la **scheda di ogni impianto**: orari di apertura, servizi e prezzi
  freschi (il CSV fotografa le 8 del giorno prima, la scheda l'ultima
  comunicazione del gestore);
- la **riserva** quando i CSV non arrivano (per esempio dal cloud, che sta
  all'estero): ricerca per cerchi lungo il percorso. Attenzione: con più
  punti nella stessa richiesta l'API cerca attorno al loro *baricentro*, non
  lungo la linea (verificato il 2026-12-10), quindi serve una richiesta per
  cerchio.

L'API rifiuta le chiamate dal browser di altri siti (CORS), quindi questi dati
si possono leggere solo da un server o da un programma, non da una pagina web.

Licenza dei dati: IODL 2.0 — Ministero delle Imprese e del Made in Italy.
"""
from __future__ import annotations

import csv
import functools
import gzip
import io
import json
import logging
import os
import re
import time
from datetime import datetime, timedelta
from pathlib import Path

import requests

from .hours import parse_mimit
from .models import CARBURANTI, Price, Station

log = logging.getLogger(__name__)

ANAGRAFICA_URL = "https://www.mimit.gov.it/images/exportCSV/anagrafica_impianti_attivi.csv"
PREZZI_URL = "https://www.mimit.gov.it/images/exportCSV/prezzo_alle_8.csv"
API_URL = "https://carburanti.mise.gov.it/ospzApi"
PAGINA_RICERCA = "https://carburanti.mise.gov.it/ospzSearch/"
USER_AGENT = "PienoInViaggio/0.1 (pianificatore di soste carburante)"
ATTRIBUZIONE = "Dati: Osservaprezzi carburanti, Ministero delle Imprese e del Made in Italy (IODL 2.0)"

TIMEOUT_CONNESSIONE = 10      # il blocco geografico non rifiuta: tace
VALIDITA_CSV_ORE = 6
VALIDITA_SCHEDA_ORE = 12
ETA_MAX_PREZZO_GIORNI = 30    # un prezzo più vecchio di così non è più un prezzo
# L'API limita le richieste: con tre in parallelo e 0,2 s di pausa ha risposto
# 429 a 61 schede su 104 (2026-12-10); una alla volta con 0,3 s ne ha lette 85
# di fila. Si va in fila, e al 429 si aspetta e si riprova.
PAUSA_API_S = 0.3
TENTATIVI_API = 4

CACHE_DIR = Path(os.environ.get("PIENO_CACHE_DIR", Path(__file__).resolve().parent.parent / ".cache"))
# Estratto dell'anagrafica (tools/aggiorna_anagrafica.py): dice chi è autostradale
# e in che comune sta, cose che la ricerca di riserva dell'API non dice.
ESTRATTO_ANAGRAFICA = Path(__file__).resolve().parent / "dati" / "anagrafica.json.gz"

_RE_AUTOSTRADA_INDIRIZZO = re.compile(r"\bautostrad|\bA\s?\d{1,2}\b[\s,-]", re.IGNORECASE)


class DataUnavailable(RuntimeError):
    """Il MIMIT non ha risposto in nessuno dei due canali."""


# ------------------------------------------------------------------- utilità
def _sessione() -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": USER_AGENT, "Accept": "application/json, text/csv, */*"})
    return s


def _scarica(url: str, dest: Path, session: requests.Session) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    risposta = session.get(url, timeout=(TIMEOUT_CONNESSIONE, 180))
    risposta.raise_for_status()
    if len(risposta.content) < 1000:
        raise requests.RequestException(f"file sospetto da {url}: {len(risposta.content)} byte")
    tmp = dest.with_suffix(".tmp")
    tmp.write_bytes(risposta.content)
    tmp.replace(dest)
    return dest


def _fresco(path: Path, ore: float) -> bool:
    return path.exists() and (time.time() - path.stat().st_mtime) < ore * 3600


def extraction_date(text_first_line: str) -> str | None:
    m = re.search(r"(\d{4}-\d{2}-\d{2})", text_first_line or "")
    return m.group(1) if m else None


def _data_mimit(testo: str) -> datetime | None:
    for formato in ("%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M"):
        try:
            return datetime.strptime(testo.strip(), formato)
        except (ValueError, AttributeError):
            continue
    return None


def _data_iso(testo: str | None) -> datetime | None:
    if not testo:
        return None
    try:
        dt = datetime.fromisoformat(testo.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is not None:   # in ora italiana, senza fuso: lo stesso orologio dei CSV
        from zoneinfo import ZoneInfo
        dt = dt.astimezone(ZoneInfo("Europe/Rome")).replace(tzinfo=None)
    return dt


def kind_from_address(address: str) -> str:
    return "autostrada" if _RE_AUTOSTRADA_INDIRIZZO.search(address or "") else "stradale"


# ------------------------------------------------------------------ i CSV
def parse_registry(text: str) -> dict[int, Station]:
    """L'anagrafica: ``idImpianto|Gestore|Bandiera|Tipo Impianto|Nome|Indirizzo|Comune|Provincia|Lat|Lon``."""
    righe = text.splitlines()
    if len(righe) < 2:
        return {}
    lettore = csv.reader(righe[1:], delimiter="|", quotechar='"')
    intestazione = [c.strip() for c in next(lettore)]
    attese = 10
    if len(intestazione) != attese:
        raise ValueError(f"anagrafica MIMIT: intestazione inattesa {intestazione}")
    impianti: dict[int, Station] = {}
    scartate = 0
    for r in lettore:
        if len(r) != attese:
            scartate += 1
            continue
        try:
            sid, lat, lon = int(r[0]), float(r[8]), float(r[9])
        except ValueError:
            scartate += 1
            continue
        if not (35.0 <= lat <= 47.5 and 6.0 <= lon <= 19.0):   # fuori Italia: coordinate rotte
            scartate += 1
            continue
        impianti[sid] = Station(
            id=sid, name=r[4].strip(), brand=r[2].strip(),
            kind="autostrada" if r[3].strip().lower().startswith("autostrad") else "stradale",
            address=" ".join(r[5].split()), comune=r[6].strip(), provincia=r[7].strip(),
            lat=lat, lon=lon, operator=r[1].strip(),
        )
    if scartate:
        log.info("anagrafica MIMIT: %d righe scartate su %d", scartate, scartate + len(impianti))
    return impianti


def parse_prices(text: str, fuel: str, today: datetime | None = None) -> dict[int, list[Price]]:
    """I prezzi del solo carburante ``fuel`` (nome esatto MIMIT: "GPL", "Metano"…)."""
    righe = text.splitlines()
    if len(righe) < 2:
        return {}
    lettore = csv.reader(righe[1:], delimiter="|", quotechar='"')
    next(lettore)
    limite = (today or datetime.now()) - timedelta(days=ETA_MAX_PREZZO_GIORNI)
    prezzi: dict[int, list[Price]] = {}
    for r in lettore:
        if len(r) != 5 or r[1].strip() != fuel:
            continue
        try:
            sid, valore = int(r[0]), float(r[2])
        except ValueError:
            continue
        quando = _data_mimit(r[4])
        if valore <= 0 or (quando is not None and quando < limite):
            continue
        prezzi.setdefault(sid, []).append(Price(valore, r[3].strip() == "1", quando))
    return prezzi


def load_csv_stations(fuel: str, cache_dir: Path = CACHE_DIR,
                      session: requests.Session | None = None) -> tuple[dict[int, Station], str]:
    """Tutti gli impianti italiani che vendono ``fuel``, dai CSV del giorno.

    Restituisce anche la data di estrazione dei prezzi. Solleva
    ``requests.RequestException`` se i CSV non si scaricano (es. dall'estero).
    """
    session = session or _sessione()
    cartella = cache_dir / "csv"
    anagrafica = cartella / "anagrafica_impianti_attivi.csv"
    prezzi = cartella / "prezzo_alle_8.csv"
    if not _fresco(anagrafica, VALIDITA_CSV_ORE):
        _scarica(ANAGRAFICA_URL, anagrafica, session)
    if not _fresco(prezzi, VALIDITA_CSV_ORE):
        _scarica(PREZZI_URL, prezzi, session)
    testo_prezzi = prezzi.read_text(encoding="utf-8", errors="replace")
    impianti = parse_registry(anagrafica.read_text(encoding="utf-8", errors="replace"))
    listino = parse_prices(testo_prezzi, fuel)
    data = extraction_date(testo_prezzi.split("\n", 1)[0]) or ""
    fuori = {}
    for sid, lista in listino.items():
        st = impianti.get(sid)
        if st is not None:
            st.prices = lista
            fuori[sid] = st
    log.info("CSV MIMIT del %s: %d impianti con %s", data, len(fuori), fuel)
    return fuori, data


# --------------------------------------------------------------- l'API
@functools.lru_cache(maxsize=1)
def anagrafica_estratto() -> dict[str, list]:
    """id (testo) → [1 se autostradale, comune, provincia]; vuoto se manca il file."""
    try:
        with gzip.open(ESTRATTO_ANAGRAFICA, "rt", encoding="utf-8") as f:
            return json.load(f).get("impianti", {})
    except (OSError, ValueError) as exc:
        log.warning("estratto dell'anagrafica MIMIT non leggibile (%s)", exc)
        return {}


def search_zone(lat: float, lon: float, radius_km: float, fuel: str,
                session: requests.Session | None = None) -> list[Station]:
    """Gli impianti con ``fuel`` entro ``radius_km`` da un punto (canale di riserva)."""
    session = session or _sessione()
    codice = CARBURANTI[fuel]
    risposta = session.post(f"{API_URL}/search/zone", json={
        "points": [{"lat": lat, "lng": lon}], "radius": radius_km,
        "fuelType": f"{codice}-x", "priceOrder": "asc",
    }, timeout=(TIMEOUT_CONNESSIONE, 60))
    risposta.raise_for_status()
    dati = risposta.json()
    if not dati.get("success", True):
        raise requests.RequestException("ricerca MIMIT fallita")
    fuori = []
    for s in dati.get("results") or []:
        loc = s.get("location") or {}
        prezzi = [Price(float(f["price"]), bool(f.get("isSelf")), _data_iso(s.get("insertDate")))
                  for f in s.get("fuels") or [] if f.get("name") == fuel and f.get("price")]
        if not prezzi or "lat" not in loc:
            continue
        info = anagrafica_estratto().get(str(s["id"]))
        fuori.append(Station(
            id=int(s["id"]), name=(s.get("name") or "").strip(),
            brand=re.sub(r"(?<=[a-z])(?=[A-Z])", " ", s.get("brand") or ""),   # «PompeBianche»
            kind="autostrada" if info and info[0] else kind_from_address(s.get("address") or ""),
            address=s.get("address") or "", comune=info[1] if info else "",
            provincia=info[2] if info else "",
            lat=float(loc["lat"]), lon=float(loc["lng"]), prices=prezzi, source="api",
        ))
    return fuori


def load_api_stations_along(points: list[tuple[float, float]], fuel: str, radius_km: float = 10.0,
                            session: requests.Session | None = None, progress=None
                            ) -> dict[int, Station]:
    """Riserva: impianti entro ``radius_km`` da una serie di punti lungo il percorso."""
    session = session or _sessione()
    impianti: dict[int, Station] = {}
    for i, (lat, lon) in enumerate(points):
        for st in search_zone(lat, lon, radius_km, fuel, session):
            impianti.setdefault(st.id, st)
        if progress:
            progress(i + 1, len(points))
        time.sleep(PAUSA_API_S)
    return impianti


def _scheda_in_cache(sid: int, cache_dir: Path) -> dict | None:
    path = cache_dir / "schede" / f"{sid}.json"
    if _fresco(path, VALIDITA_SCHEDA_ORE):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            return None
    return None


def _scheda(sid: int, cache_dir: Path, session: requests.Session) -> dict | None:
    """La scheda di un impianto: dalla cache se fresca, altrimenti dall'API (con pazienza)."""
    dati = _scheda_in_cache(sid, cache_dir)
    if dati is not None:
        return dati
    attesa = 2.0
    for _ in range(TENTATIVI_API):
        time.sleep(PAUSA_API_S)
        try:
            risposta = session.get(f"{API_URL}/registry/servicearea/{sid}",
                                   timeout=(TIMEOUT_CONNESSIONE, 30))
            if risposta.status_code == 429:
                ritardo = risposta.headers.get("Retry-After", "")
                time.sleep(float(ritardo) if ritardo.isdigit() else attesa)
                attesa *= 2
                continue
            risposta.raise_for_status()
            dati = risposta.json()
            break
        except (requests.RequestException, ValueError) as exc:
            log.warning("scheda MIMIT %s non letta: %s", sid, exc)
            return None
    else:
        log.warning("scheda MIMIT %s: troppe richieste, rinuncio", sid)
        return None
    cartella = cache_dir / "schede"
    cartella.mkdir(parents=True, exist_ok=True)
    (cartella / f"{sid}.json").write_text(json.dumps(dati, ensure_ascii=False), encoding="utf-8")
    return dati


def apply_details(station: Station, scheda: dict, fuel: str) -> None:
    """Aggiorna l'impianto con la scheda MIMIT: orari, servizi, prezzi freschi."""
    station.hours = parse_mimit(scheda.get("orariapertura"))
    station.services = [s.get("description", "") for s in scheda.get("services") or [] if s.get("description")]
    indirizzo = " ".join((scheda.get("address") or "").split())
    if indirizzo:
        if not station.address:
            station.address = indirizzo
        if not station.comune:
            m = re.search(r"\d{5}\s+(.+?)\s*\((\w{2})\)\s*$", indirizzo)
            if m:
                station.comune, station.provincia = m.group(1).strip(), m.group(2)
        if station.source == "api" and station.kind != "autostrada":
            station.kind = kind_from_address(indirizzo)   # se l'estratto non lo conosceva
    if not station.operator:
        station.operator = scheda.get("company") or ""
    freschi = [Price(float(f["price"]), bool(f.get("isSelf")), _data_iso(f.get("insertDate")))
               for f in scheda.get("fuels") or [] if f.get("name") == fuel and f.get("price")]
    if freschi:
        station.prices = freschi
    station.details_loaded = True


def load_details(stations: list[Station], fuel: str, cache_dir: Path = CACHE_DIR,
                 session: requests.Session | None = None, progress=None,
                 network: bool = True) -> int:
    """Legge le schede MIMIT, una alla volta. Restituisce quante ne ha applicate.

    Con ``network=False`` usa solo la cache: serve a partire subito con quello
    che si sa già, e a chiedere alla rete solo ciò che manca davvero.
    """
    session = session or _sessione()
    fatte = 0
    for i, st in enumerate(stations, start=1):
        if not st.details_loaded:
            scheda = (_scheda(st.id, cache_dir, session) if network
                      else _scheda_in_cache(st.id, cache_dir))
            if scheda:
                apply_details(st, scheda, fuel)
        if st.details_loaded:
            fatte += 1
        if progress:
            progress(i, len(stations))
    return fatte
