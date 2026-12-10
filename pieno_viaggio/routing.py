"""Percorso e deviazioni su strada, con OSRM (dati OpenStreetMap, senza chiave).

Due domande al router:

1. **il percorso** dalla partenza all'arrivo, con i chilometri e i minuti di
   ogni tratto e il nome delle strade (serve a sapere dove si è in autostrada);
2. **quanto costa davvero raggiungere ogni distributore**: si chiede la strada
   da un punto del percorso *prima* del distributore, fino al distributore, e
   da lì a un punto *dopo*. La differenza con il percorso diretto è la
   deviazione, andata e ritorno.

La seconda domanda risolve da sola i casi che in linea d'aria sono
indistinguibili, tutti misurati sul Napoli–Gubbio il 2026-12-10:

- l'area di servizio sulla carreggiata giusta costa 0 km (Mascherone Est);
- quella sulla carreggiata opposta ne costa 60 (Mascherone Ovest);
- quella su un'altra autostrada che passa lì accanto ne costa 14 (Colle Tasso, A24);
- sulle superstrade a carreggiate separate vale lo stesso (Orte, SS675: il
  distributore "dir. sud" costa 4 km, quello sul nostro lato 0).

Perché la domanda funzioni, i punti prima e dopo devono agganciarsi alla
carreggiata giusta: per questo si passa a OSRM la direzione di marcia
(``bearings``). Resta un tranello, gestito qui: un distributore *stradale* a
pochi metri dall'autostrada viene agganciato all'autostrada stessa e sembra a
deviazione zero (IP di Ponzano Romano, a 20 m dall'A1). In quel caso si cerca
la strada vicina che non sia l'autostrada e si rimisura.

Il server pubblico di OSRM è un servizio dimostrativo: va usato con garbo
(poche richieste, una alla volta). Le deviazioni si chiedono a gruppi con il
servizio ``table``: una richiesta ogni ~30 distributori.
"""
from __future__ import annotations

import logging
import os
import re
import time
from dataclasses import dataclass

import requests

from .geo import RouteIndex, cumulative_km
from .models import Place, Route

log = logging.getLogger(__name__)

OSRM_URL = os.environ.get("PIENO_OSRM_URL", "https://router.project-osrm.org")
USER_AGENT = "PienoInViaggio/0.1 (pianificatore di soste carburante)"
TIMEOUT = (15, 60)
PAUSA_S = 0.4                 # fra una richiesta e l'altra al server pubblico
TENTATIVI = 4

FINESTRA_KM = 12.0            # quanto prima e dopo il distributore si prende il percorso
GRUPPO = 30                   # distributori per richiesta table (3 coordinate ciascuno)
TOLLERANZA_DIREZIONE = 50     # gradi, per agganciare la carreggiata giusta
MINUTI_CASELLO = 3.0          # uscire e rientrare in autostrada: due caselli e due rampe

_RE_AUTOSTRADA_REF = re.compile(r"(^|[;\s])(A|RA)\s?\d+\b", re.IGNORECASE)
_RE_AUTOSTRADA_NOME = re.compile(
    r"^(autostrada|tangenziale|diramazione|raccordo autostradale|grande raccordo anulare|"
    r"autopista|autoroute)\b", re.IGNORECASE)


class RoutingError(RuntimeError):
    """Il router non ha dato una risposta utilizzabile."""


def is_motorway(ref: str = "", name: str = "") -> bool:
    """Riconosce un'autostrada (o simile, a caselli e rampe) dal numero o dal nome."""
    return bool(_RE_AUTOSTRADA_REF.search(ref or "")) or bool(_RE_AUTOSTRADA_NOME.search(name or ""))


def _get_json(url: str, params: dict | None, http_get) -> dict:
    """GET con qualche tentativo: il server pubblico a volte risponde 429 o 5xx."""
    attesa = 1.0
    ultimo: Exception | None = None
    for _ in range(TENTATIVI):
        try:
            risposta = http_get(url, params=params, timeout=TIMEOUT,
                                headers={"User-Agent": USER_AGENT})
            if risposta.status_code in (429, 500, 502, 503, 504):
                raise RoutingError(f"OSRM ha risposto {risposta.status_code}")
            dati = risposta.json()
            if not isinstance(dati, dict):
                raise RoutingError("Risposta di OSRM non valida")
            return dati
        except (requests.RequestException, ValueError, RoutingError) as exc:
            ultimo = exc
            time.sleep(attesa)
            attesa *= 2
    raise RoutingError(f"OSRM non risponde: {ultimo}")


# ------------------------------------------------------------------ percorso
def get_route(places: list[Place], http_get=requests.get, base_url: str = OSRM_URL) -> Route:
    """Il percorso su strada che tocca le tappe nell'ordine dato."""
    if len(places) < 2:
        raise ValueError("Servono almeno una partenza e un arrivo.")
    coords = ";".join(f"{p.lon:.6f},{p.lat:.6f}" for p in places)
    dati = _get_json(
        f"{base_url}/route/v1/driving/{coords}",
        {"overview": "full", "geometries": "geojson", "steps": "true",
         "annotations": "distance,duration"},
        http_get,
    )
    if dati.get("code") != "Ok" or not dati.get("routes"):
        raise RoutingError(_messaggio_osrm(dati, places))
    r = dati["routes"][0]
    punti = [(float(c[1]), float(c[0])) for c in r["geometry"]["coordinates"]]
    if len(punti) < 2:
        raise RoutingError("OSRM non ha restituito un percorso utilizzabile.")

    distanze, durate = [], []
    for leg in r.get("legs", []):
        ann = leg.get("annotation") or {}
        distanze += ann.get("distance") or []
        durate += ann.get("duration") or []
    totale_km = float(r.get("distance", 0.0)) / 1000.0
    totale_min = float(r.get("duration", 0.0)) / 60.0
    if len(distanze) == len(punti) - 1 and len(durate) == len(distanze):
        cum_km, cum_min = [0.0], [0.0]
        for d, t in zip(distanze, durate):
            cum_km.append(cum_km[-1] + d / 1000.0)
            cum_min.append(cum_min[-1] + t / 60.0)
    else:   # le annotazioni non tornano: distanze geometriche, tempi in proporzione
        cum_km = cumulative_km(punti)
        scala = totale_min / cum_km[-1] if cum_km[-1] > 0 else 0.0
        cum_min = [k * scala for k in cum_km]

    strade = []
    km = 0.0
    passi = [s for leg in r.get("legs", []) for s in leg.get("steps", [])]
    somma_passi = sum(s.get("distance", 0.0) for s in passi) / 1000.0 or 1.0
    fattore = cum_km[-1] / somma_passi
    for s in passi:
        d = s.get("distance", 0.0) / 1000.0 * fattore
        ref, nome = s.get("ref") or "", s.get("name") or ""
        etichetta = f"{ref} {nome}".strip() if ref and ref not in nome else (nome or ref)
        strade.append((km, km + d, etichetta, is_motorway(ref, nome)))
        km += d

    percorso = Route(points=punti, cum_km=cum_km, cum_min=cum_min, roads=strade,
                     places=list(places))
    log.info("Percorso: %.1f km, %.0f min (OSRM: %.1f km, %.0f min)",
             percorso.distance_km, percorso.duration_min, totale_km, totale_min)
    return percorso


def _messaggio_osrm(dati: dict, places: list[Place]) -> str:
    codice = dati.get("code", "")
    if codice == "NoRoute":
        return "Non esiste un percorso su strada fra le tappe indicate."
    if codice == "NoSegment":
        return ("Una delle tappe non è vicina a una strada percorribile: "
                "scegli un centro abitato o un indirizzo.")
    return f"Il calcolo del percorso non è riuscito ({codice or 'errore sconosciuto'})."


def main_roads(route: Route, min_km: float = 5.0) -> list[str]:
    """Le strade principali del percorso, nell'ordine, per il riassunto."""
    fuori: list[str] = []
    for a, b, nome, _ in route.roads:
        if b - a >= min_km and nome and (not fuori or fuori[-1] != nome):
            fuori.append(nome)
    return fuori


# ----------------------------------------------------------------- deviazioni
@dataclass(frozen=True)
class Detour:
    km: float
    minutes: float
    snapped_name: str = ""
    snapped_m: float = 0.0


def measure_detours(route: Route, index: RouteIndex,
                    targets: list[tuple[float, float, float]],
                    http_get=requests.get, base_url: str = OSRM_URL,
                    window_km: float = FINESTRA_KM, group: int = GRUPPO,
                    progress=None) -> list[Detour | None]:
    """Deviazione (andata e ritorno) per raggiungere ogni bersaglio dal percorso.

    ``targets`` sono terne (lat, lon, chilometro del percorso). Il risultato ha
    lo stesso ordine; ``None`` dove il router non ha saputo rispondere.
    """
    risultati: list[Detour | None] = [None] * len(targets)
    for inizio in range(0, len(targets), group):
        blocco = targets[inizio:inizio + group]
        try:
            misure = _misura_blocco(route, index, blocco, http_get, base_url, window_km)
        except RoutingError as exc:
            log.warning("Deviazioni non misurate per %d distributori: %s", len(blocco), exc)
            misure = [None] * len(blocco)
        risultati[inizio:inizio + len(blocco)] = misure
        if progress:
            progress(min(len(targets), inizio + group), len(targets))
        time.sleep(PAUSA_S)
    return risultati


def _misura_blocco(route: Route, index: RouteIndex, blocco, http_get, base_url, window_km):
    n = len(blocco)
    coordinate, direzioni, finestre = [], [], []
    for lat, lon, km in blocco:
        km_a = max(0.0, km - window_km)
        km_b = min(route.distance_km, km + window_km)
        a, b = index.point_at(km_a), index.point_at(km_b)
        coordinate += [a, (lat, lon), b]
        direzioni += [f"{index.bearing_at(km_a):.0f},{TOLLERANZA_DIREZIONE}", "",
                      f"{index.bearing_at(km_b):.0f},{TOLLERANZA_DIREZIONE}"]
        finestre.append((km_a, km_b))
    sorgenti = [3 * i for i in range(n)] + [3 * i + 1 for i in range(n)]
    destinazioni = [3 * i + 1 for i in range(n)] + [3 * i + 2 for i in range(n)]
    url = f"{base_url}/table/v1/driving/" + ";".join(f"{lo:.6f},{la:.6f}" for la, lo in coordinate)
    dati = _get_json(url, {
        "sources": ";".join(map(str, sorgenti)),
        "destinations": ";".join(map(str, destinazioni)),
        "annotations": "distance,duration",
        "bearings": ";".join(direzioni),
    }, http_get)
    if dati.get("code") != "Ok":
        raise RoutingError(f"table: {dati.get('code')} {dati.get('message', '')}")
    distanze, durate = dati.get("distances"), dati.get("durations")
    agganci = dati.get("destinations") or []
    fuori: list[Detour | None] = []
    for i, (km_a, km_b) in enumerate(finestre):
        try:
            d_as, d_sb = distanze[i][i], distanze[n + i][n + i]
            t_as, t_sb = durate[i][i], durate[n + i][n + i]
        except (TypeError, IndexError):
            fuori.append(None)
            continue
        if None in (d_as, d_sb, t_as, t_sb):
            fuori.append(None)
            continue
        diretto_km = km_b - km_a
        diretto_min = route.minutes_at(km_b) - route.minutes_at(km_a)
        aggancio = agganci[i] if i < len(agganci) else {}
        fuori.append(Detour(
            km=max(0.0, (d_as + d_sb) / 1000.0 - diretto_km),
            minutes=max(0.0, (t_as + t_sb) / 60.0 - diretto_min),
            snapped_name=aggancio.get("name") or "",
            snapped_m=float(aggancio.get("distance") or 0.0),
        ))
    return fuori


def nearest_non_motorway(lat: float, lon: float, motorway_names: set[str],
                         http_get=requests.get, base_url: str = OSRM_URL
                         ) -> tuple[float, float] | None:
    """Il punto stradale più vicino che **non** sia l'autostrada (vedi il tranello in cima)."""
    try:
        dati = _get_json(f"{base_url}/nearest/v1/driving/{lon:.6f},{lat:.6f}",
                         {"number": 10}, http_get)
    except RoutingError:
        return None
    nomi_vietati = {n.lower() for n in motorway_names if n}
    for wp in dati.get("waypoints") or []:
        nome = (wp.get("name") or "").strip()
        if not nome or nome.lower() in nomi_vietati or is_motorway(name=nome):
            continue
        lon2, lat2 = wp["location"]
        return (float(lat2), float(lon2))
    return None


def estimate_detour(lateral_km: float, route_on_motorway: bool, station_on_motorway: bool,
                    side: str) -> tuple[float, float]:
    """Deviazione stimata senza router: si usa solo se OSRM non risponde.

    Volutamente pessimista: una stima che sbaglia deve far sembrare il
    distributore più scomodo di quanto sia, non più comodo.
    """
    if station_on_motorway:
        if route_on_motorway and side == "destra" and lateral_km <= 0.5:
            return 0.3, 2.0
        return 99.0, 99.0
    km = 2.0 * lateral_km * 1.5 + (3.0 if route_on_motorway else 0.5)
    minuti = km / 40.0 * 60.0 + (MINUTI_CASELLO + 1.0 if route_on_motorway else 1.0)
    return km, minuti
