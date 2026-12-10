"""I distributori del corridoio: chi sta lungo il percorso, e quanto costa raggiungerlo."""
from __future__ import annotations

import logging

import requests

from .geo import RouteIndex
from .models import Candidate, Route, Station
from .routing import (MINUTI_CASELLO, estimate_detour, is_motorway, measure_detours,
                      nearest_non_motorway, OSRM_URL)

log = logging.getLogger(__name__)


def lateral_limit_km(max_detour_km: float) -> float:
    """Fin dove cercare in linea d'aria: oltre metà della deviazione massima è inutile."""
    return max(1.5, min(7.5, max_detour_km / 2.0))


def nearby_stations(index: RouteIndex, stations: dict[int, Station] | list[Station],
                    max_lateral_km: float) -> list[tuple[Station, object]]:
    """Gli impianti entro ``max_lateral_km`` dal percorso, con la loro proiezione."""
    lista = list(stations.values()) if isinstance(stations, dict) else list(stations)
    lats = [p[0] for p in index.points]
    lons = [p[1] for p in index.points]
    margine = max_lateral_km / 80.0 + 0.02
    la0, la1, lo0, lo1 = min(lats) - margine, max(lats) + margine, min(lons) - margine * 1.4, max(lons) + margine * 1.4
    fuori = []
    for st in lista:
        if not (la0 <= st.lat <= la1 and lo0 <= st.lon <= lo1):
            continue
        proiezione = index.project(st.lat, st.lon, max_km=max_lateral_km)
        if proiezione is not None:
            fuori.append((st, proiezione))
    fuori.sort(key=lambda t: t[1].route_km)
    return fuori


def build_candidates(route: Route, index: RouteIndex, stations, max_detour_km: float,
                     use_router: bool = True, http_get=requests.get, base_url: str = OSRM_URL,
                     progress=None) -> list[Candidate]:
    """I candidati con la deviazione misurata dal router (o stimata se non risponde)."""
    vicini = nearby_stations(index, stations, lateral_limit_km(max_detour_km))
    if not vicini:
        return []
    deviazioni = [None] * len(vicini)
    if use_router:
        bersagli = [(st.lat, st.lon, pr.route_km) for st, pr in vicini]
        deviazioni = measure_detours(route, index, bersagli, http_get=http_get,
                                     base_url=base_url, progress=progress)
        deviazioni = _riaggancia_sospetti(route, index, vicini, deviazioni, http_get, base_url)

    candidati = []
    for (st, pr), dev in zip(vicini, deviazioni):
        strada, in_autostrada = route.road_at(pr.route_km)
        if dev is None:
            km, minuti = estimate_detour(pr.lateral_km, in_autostrada, st.motorway, pr.side)
            fonte, nota = "stima", "deviazione stimata (router non disponibile)"
        else:
            km, minuti, fonte, nota = dev.km, dev.minutes, "router", ""
            if in_autostrada and not st.motorway and km > 0.2:
                minuti += MINUTI_CASELLO       # due caselli: il router non li conta
                nota = "si esce dall'autostrada"
        candidati.append(Candidate(
            station=st, route_km=pr.route_km, lateral_km=pr.lateral_km, side=pr.side,
            detour_km=km, detour_min=minuti, detour_source=fonte, road=strada,
            on_motorway=in_autostrada, note=nota,
        ))
    return candidati


def _riaggancia_sospetti(route, index, vicini, deviazioni, http_get, base_url):
    """Distributori stradali agganciati per errore all'autostrada: si rimisurano.

    Succede quando l'impianto sta a pochi metri dalla carreggiata (o le sue
    coordinate sono imprecise): OSRM lo appoggia sull'autostrada e la
    deviazione risulta zero, come se ci si potesse fermare senza uscire.
    """
    nomi_autostrade = {nome for _, _, nome, a in route.roads if a}
    sospetti = []
    for k, ((st, pr), dev) in enumerate(zip(vicini, deviazioni)):
        if dev is None or st.motorway or dev.km > 1.0:
            continue
        _, in_autostrada = route.road_at(pr.route_km)
        if in_autostrada and is_motorway(name=dev.snapped_name):
            sospetti.append(k)
    if not sospetti:
        return deviazioni
    nuovi_bersagli, posizioni = [], []
    for k in sospetti:
        st, pr = vicini[k]
        punto = nearest_non_motorway(st.lat, st.lon, nomi_autostrade, http_get, base_url)
        if punto is None:
            deviazioni[k] = None        # si ripiega sulla stima, prudente
            continue
        nuovi_bersagli.append((punto[0], punto[1], pr.route_km))
        posizioni.append(k)
    if nuovi_bersagli:
        rimisurate = measure_detours(route, index, nuovi_bersagli, http_get=http_get, base_url=base_url)
        for k, dev in zip(posizioni, rimisurate):
            deviazioni[k] = dev
    log.info("Distributori stradali agganciati all'autostrada e rimisurati: %d", len(sospetti))
    return deviazioni
