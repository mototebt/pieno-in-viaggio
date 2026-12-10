"""Dal viaggio al piano: la pipeline completa, indipendente dall'interfaccia.

    luoghi → percorso (OSRM) → distributori (MIMIT) → corridoio e deviazioni
    → schede con orari e prezzi freschi → piani di sosta → riserve

Due metà: :func:`prepare_corridor` (percorso, distributori, deviazioni: lenta,
dipende solo da dove si va) e :func:`plan_on` (orari, piani, riserve: dipende
da ora di partenza e preferenze). :func:`plan_trip` le chiama entrambe.
"""
from __future__ import annotations

import logging
import statistics
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

from . import mimit
from .corridor import build_candidates
from .geo import RouteIndex
from .hours import Availability
from .models import Candidate, Place, Plan, Preferences, Route, Vehicle
from .optimizer import alternatives, gaps, plan_all, reference_price
from .routing import get_route

log = logging.getLogger(__name__)

PREZZO_BENZINA_DEFAULT = 1.90
PASSO_RISERVA_KM = 15.0       # canale di riserva MIMIT: un cerchio ogni 15 km
GIRI_ORARI = 3                # pianifica → leggi gli orari attorno alle soste → ripianifica
FINESTRA_ORARI_KM = 50.0      # attorno a ogni sosta si leggono gli orari di tutti
RAGGIO_RISERVA_KM = 10.0


@dataclass
class Corridor:
    """Il percorso e i distributori lungo il percorso: la parte lenta del calcolo.

    Dipende solo da dove si va, dal carburante e dalla deviazione massima: non
    dall'orario né dalle preferenze. L'interfaccia la tiene in cache e rifà
    solo la pianificazione quando cambiano ora di partenza o preferenze.
    """
    route: Route
    candidates: list[Candidate]
    data_source: str                 # "CSV MIMIT del 2026-12-09" / "ricerca Osservaprezzi MIMIT"
    fuel: str
    max_detour_km: float
    petrol_price: float = PREZZO_BENZINA_DEFAULT    # benzina self, mediana nazionale MIMIT
    messages: list[str] = field(default_factory=list)


@dataclass
class TripResult:
    route: Route
    vehicle: Vehicle
    prefs: Preferences
    departure: datetime
    candidates: list[Candidate]
    plans: list[Plan]
    backups: dict[tuple[int, int], list[tuple[Candidate, Availability]]]  # (piano, sosta) → riserve
    data_source: str
    petrol_price: float
    ref_price: float | None
    gaps: list[tuple[float, float]] = field(default_factory=list)
    messages: list[str] = field(default_factory=list)

    @property
    def usable(self) -> list[Candidate]:
        return [c for c in self.candidates if c.detour_km <= self.prefs.max_detour_km and c.price]


def _benzina_mediana(cache_dir: Path) -> float | None:
    """Mediana nazionale della benzina self, dal CSV dei prezzi se è già in cache."""
    path = cache_dir / "csv" / "prezzo_alle_8.csv"
    if not path.exists():
        return None
    listino = mimit.parse_prices(path.read_text(encoding="utf-8", errors="replace"), "Benzina")
    valori = [p.value for lista in listino.values() for p in lista if p.self_service]
    return round(statistics.median(valori), 3) if len(valori) > 100 else None


def prepare_corridor(places: list[Place], fuel: str, max_detour_km: float, *,
                     use_router: bool = True, cache_dir: Path = mimit.CACHE_DIR,
                     http_get=requests.get, progress=None) -> Corridor:
    """Percorso (OSRM), distributori (MIMIT) e deviazioni reali per raggiungerli.

    ``progress(fase, fatto, totale)`` riceve gli avanzamenti, per le barre
    dell'interfaccia. Gli errori fatali sollevano eccezioni con un messaggio in
    italiano; quelli recuperabili finiscono in ``messages``.
    """
    def avanza(fase: str):
        return (lambda fatto, totale: progress(fase, fatto, totale)) if progress else None

    messaggi: list[str] = []
    if progress:
        progress("percorso", 0, 1)
    route = get_route(places, http_get=http_get)
    index = RouteIndex(route.points, route.cum_km)

    if progress:
        progress("distributori", 0, 1)
    try:
        impianti, data_estrazione = mimit.load_csv_stations(fuel, cache_dir=cache_dir)
        fonte = f"CSV MIMIT del {data_estrazione}" if data_estrazione else "CSV MIMIT"
    except requests.RequestException as exc:
        log.warning("CSV MIMIT non disponibili (%s): ricerca lungo il percorso", exc)
        messaggi.append("I file del MIMIT non rispondono (succede fuori dall'Italia): "
                        "distributori cercati con la ricerca pubblica, più lenta.")
        punti = [index.point_at(k) for k in _passi(route.distance_km, PASSO_RISERVA_KM)]
        try:
            impianti = mimit.load_api_stations_along(punti, fuel, RAGGIO_RISERVA_KM,
                                                     progress=avanza("distributori"))
        except requests.RequestException as exc2:
            raise mimit.DataUnavailable(
                "Il MIMIT non risponde: impossibile leggere distributori e prezzi. Riprova fra poco."
            ) from exc2
        fonte = "ricerca Osservaprezzi MIMIT"

    candidati = build_candidates(route, index, impianti, max_detour_km,
                                 use_router=use_router, http_get=http_get,
                                 progress=avanza("deviazioni"))
    return Corridor(route=route, candidates=candidati, data_source=fonte, fuel=fuel,
                    max_detour_km=max_detour_km,
                    petrol_price=_benzina_mediana(cache_dir) or PREZZO_BENZINA_DEFAULT,
                    messages=messaggi)


def plan_on(corridor: Corridor, vehicle: Vehicle, prefs: Preferences, departure: datetime, *,
            petrol_price: float | None = None, load_details: bool = True,
            cache_dir: Path = mimit.CACHE_DIR, progress=None) -> TripResult:
    """Le soste per un corridoio già pronto: orari, piani, riserve.

    Gli orari si leggono dove servono: prima si pianifica con quello che c'è in
    cache (o con gli orari tipici), poi si leggono le schede dei distributori
    attorno alle soste trovate e si ripianifica. Due o tre giri bastano, e si
    evitano cento richieste per un viaggio che ne usa venti.
    """
    def avanza(fase: str):
        return (lambda fatto, totale: progress(fase, fatto, totale)) if progress else None

    route = corridor.route
    messaggi = list(corridor.messages)
    utili = [c for c in corridor.candidates if c.detour_km <= prefs.max_detour_km]
    if petrol_price is None:
        petrol_price = corridor.petrol_price

    if load_details and utili:
        mimit.load_details([c.station for c in utili], vehicle.fuel, cache_dir=cache_dir,
                           network=False)
    piani: list[Plan] = []
    for giro in range(GIRI_ORARI + 1):
        prezzo_rif = reference_price(utili, route.distance_km)
        if progress:
            progress("ottimizzazione", giro, GIRI_ORARI)
        piani = plan_all(route, utili, vehicle, prefs, departure, petrol_price=petrol_price,
                         ref_price=prezzo_rif)
        if not load_details or giro == GIRI_ORARI:
            break
        da_leggere = _da_leggere(piani, utili, prefs)
        if not da_leggere:
            break
        mimit.load_details(da_leggere, vehicle.fuel, cache_dir=cache_dir,
                           progress=avanza("orari"))
    prezzo_rif = reference_price(utili, route.distance_km)

    riserve: dict[tuple[int, int], list] = {}
    utile_km = vehicle.range_km - prefs.reserve_km
    for ip, piano in enumerate(piani):
        ritardo = 0.0
        kms = [s.candidate.route_km for s in piano.stops]
        for isosta, sosta in enumerate(piano.stops):
            prima = kms[isosta - 1] if isosta else 0.0
            dopo = kms[isosta + 1] if isosta + 1 < len(kms) else route.distance_km
            riserve[(ip, isosta)] = alternatives(sosta, utili, route, ritardo, departure, prefs,
                                                 vehicle, earliest_km=max(prima, dopo - utile_km))
            ritardo += prefs.stop_minutes + sosta.candidate.detour_min
    if piani:
        for isosta, sosta in enumerate(piani[0].stops):
            if not riserve.get((0, isosta)):
                nome = f"{sosta.candidate.station.title} ({sosta.candidate.station.place})"
                messaggi.append(
                    f"Sosta {isosta + 1}, {nome}: a quell'ora non c'è un'alternativa "
                    + ("con il personale " if vehicle.fuel == "GPL" and not prefs.trust_self_lpg else "aperta ")
                    + "nel tratto utile. "
                    + ("Se lì non riesci a fare rifornimento, prosegui a benzina."
                       if vehicle.bifuel else "Parti con un margine di carburante."))
    senza_orari = sum(1 for p in piani for s in p.stops if not s.candidate.station.details_loaded)
    if senza_orari:
        messaggi.append(f"{senza_orari} soste senza scheda MIMIT letta: orari tipici e prezzi del CSV.")

    buchi = gaps(route, utili, vehicle.range_km - prefs.reserve_km)
    if not piani:
        messaggi.append(_perche_nessun_piano(route, utili, vehicle, prefs, buchi))
    return TripResult(route=route, vehicle=vehicle, prefs=prefs, departure=departure,
                      candidates=corridor.candidates, plans=piani, backups=riserve,
                      data_source=corridor.data_source, petrol_price=petrol_price,
                      ref_price=prezzo_rif, gaps=buchi, messages=messaggi)


def plan_trip(places: list[Place], vehicle: Vehicle, prefs: Preferences, departure: datetime,
              *, petrol_price: float | None = None, use_router: bool = True,
              load_details: bool = True, cache_dir: Path = mimit.CACHE_DIR,
              http_get=requests.get, progress=None) -> TripResult:
    """Tutto in una chiamata: corridoio e pianificazione (per la riga di comando e i test)."""
    corridoio = prepare_corridor(places, vehicle.fuel, prefs.max_detour_km, use_router=use_router,
                                 cache_dir=cache_dir, http_get=http_get, progress=progress)
    return plan_on(corridoio, vehicle, prefs, departure, petrol_price=petrol_price,
                   load_details=load_details, cache_dir=cache_dir, progress=progress)


def _da_leggere(piani: list[Plan], utili: list[Candidate], prefs: Preferences):
    """Gli impianti senza scheda vicini alle soste dei piani (dove si decide davvero)."""
    finestre = [(s.candidate.route_km - FINESTRA_ORARI_KM,
                 s.candidate.route_km + FINESTRA_ORARI_KM)
                for p in piani for s in p.stops]
    return [c.station for c in utili
            if not c.station.details_loaded and any(a <= c.route_km <= b for a, b in finestre)]


def _passi(lunghezza: float, passo: float) -> list[float]:
    """I chilometri dei cerchi di ricerca: 0, passo, 2·passo, …, fino all'arrivo compreso."""
    kms = [0.0]
    while kms[-1] + passo < lunghezza:
        kms.append(kms[-1] + passo)
    kms.append(lunghezza)
    return kms


def _perche_nessun_piano(route, utili, vehicle, prefs, buchi) -> str:
    if buchi:
        a, b = max(buchi, key=lambda t: t[1] - t[0])
        return (f"Nessun piano possibile: fra il km {a:.0f} e il km {b:.0f} ci sono {b - a:.0f} km "
                f"senza distributori utilizzabili, più della tua autonomia utile "
                f"({vehicle.range_km - prefs.reserve_km:.0f} km). Prova ad aumentare la deviazione "
                "massima o a partire col pieno.")
    return ("Nessun piano possibile con queste condizioni: all'orario di passaggio i distributori "
            "utili risultano chiusi. Prova un altro orario di partenza o abbassa la soglia di "
            "probabilità di apertura.")


def now_italy() -> datetime:
    """L'ora italiana, senza fuso: i server (Streamlit Cloud) girano in UTC."""
    return datetime.now(ZoneInfo("Europe/Rome")).replace(tzinfo=None)


def default_departure(now: datetime | None = None) -> datetime:
    """Domani alle 8:00: l'orario più comune per partire, e con le pompe aperte."""
    now = now or now_italy()
    return (now + timedelta(days=1)).replace(hour=8, minute=0, second=0, microsecond=0)
