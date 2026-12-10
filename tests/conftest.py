"""Percorso e distributori finti: i test non toccano la rete."""
from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pieno_viaggio.geo import cumulative_km  # noqa: E402
from pieno_viaggio.hours import DayHours, WeeklyHours  # noqa: E402
from pieno_viaggio.models import Candidate, Place, Price, Route, Station  # noqa: E402

KM_PER_GRADO_LAT = 111.195


def percorso_dritto(lunghezza_km: float = 300.0, velocita_kmh: float = 100.0) -> Route:
    """Un'autostrada dritta verso nord, un punto ogni km, a velocità costante."""
    n = int(lunghezza_km) + 1
    punti = [(41.0 + i / KM_PER_GRADO_LAT, 14.0) for i in range(n)]
    km = cumulative_km(punti)
    minuti = [k / velocita_kmh * 60.0 for k in km]
    return Route(points=punti, cum_km=km, cum_min=minuti, roads=[(0.0, km[-1], "A1", True)],
                 places=[Place("Sud, Italia", *punti[0]), Place("Nord, Italia", *punti[-1])])


def orari_feriali(mattina=("07:00", "12:30"), pomeriggio=("15:30", "19:00"), domenica_chiuso=True):
    def minuti(t):
        h, m = t.split(":")
        return int(h) * 60 + int(m)
    feriale = DayHours("orari", ((minuti(mattina[0]), minuti(mattina[1])),
                                 (minuti(pomeriggio[0]), minuti(pomeriggio[1]))))
    giorni = {g: feriale for g in range(1, 7)}
    giorni[7] = DayHours("chiuso") if domenica_chiuso else feriale
    return WeeklyHours(giorni)


def distributore(sid: int, km: float, prezzo: float, *, autostrada=False, orari=None,
                 deviazione_km=0.0, deviazione_min=0.0, route: Route | None = None,
                 self_service=False, nome=None) -> Candidate:
    lat = 41.0 + km / KM_PER_GRADO_LAT
    st = Station(id=sid, name=nome or f"Impianto {sid}", brand="Prova",
                 kind="autostrada" if autostrada else "stradale", address="", comune="PROVA",
                 provincia="PV", lat=lat, lon=14.0 + (0.0 if autostrada else 0.01),
                 prices=[Price(prezzo, self_service, datetime(2026, 12, 10, 8, 0))],
                 hours=orari, details_loaded=orari is not None)
    return Candidate(station=st, route_km=km, lateral_km=0.0 if autostrada else 0.8,
                     side="destra", detour_km=deviazione_km, detour_min=deviazione_min,
                     detour_source="router", road="A1", on_motorway=True)


@pytest.fixture
def route300() -> Route:
    return percorso_dritto(300.0)
