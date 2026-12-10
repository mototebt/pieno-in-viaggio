"""Geometria del percorso: distanze, proiezione dei distributori, lato della strada.

Tutto ruota attorno a una domanda: *a che chilometro del viaggio sta questo
distributore, quanto è lontano dalla strada e da che parte?*

- il **chilometro** serve all'ottimizzatore, che ragiona come chi guida
  ("fra 180 km c'è un GPL a 0,79");
- la **distanza dalla strada** è solo un primo filtro: la deviazione vera la
  misura il router (vedi :mod:`pieno_viaggio.routing`), perché 400 metri in
  linea d'aria da un'autostrada possono voler dire 10 km fra uscita e rientro;
- il **lato** conta sulle strade a carreggiate separate: un'area di servizio
  sulla sinistra è quella dell'altra direzione, e non ci si arriva.

La proiezione usa un piano locale per ogni segmento (equirettangolare): su
segmenti di poche centinaia di metri l'errore è trascurabile, e si evita una
dipendenza da librerie geografiche.
"""
from __future__ import annotations

import bisect
import math
from dataclasses import dataclass

R_TERRA_KM = 6371.0088
_KM_PER_GRADO = math.pi * R_TERRA_KM / 180.0

# Lato della lunghezza di una cella della griglia di ricerca, in gradi (~5 km).
_CELLA_GRADI = 0.05


def haversine_km(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Distanza in km fra due punti (lat, lon) sulla sfera."""
    la1, lo1 = map(math.radians, a)
    la2, lo2 = map(math.radians, b)
    h = (math.sin((la2 - la1) / 2) ** 2
         + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2)
    return 2 * R_TERRA_KM * math.asin(min(1.0, math.sqrt(h)))


def cumulative_km(points: list[tuple[float, float]]) -> list[float]:
    """Chilometri progressivi lungo una polilinea (il primo punto vale 0)."""
    out = [0.0]
    for i in range(1, len(points)):
        out.append(out[-1] + haversine_km(points[i - 1], points[i]))
    return out


def bearing_deg(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Direzione di marcia da a verso b, in gradi da nord in senso orario."""
    la1, lo1 = map(math.radians, a)
    la2, lo2 = map(math.radians, b)
    y = math.sin(lo2 - lo1) * math.cos(la2)
    x = math.cos(la1) * math.sin(la2) - math.sin(la1) * math.cos(la2) * math.cos(lo2 - lo1)
    return (math.degrees(math.atan2(y, x)) + 360.0) % 360.0


@dataclass(frozen=True)
class Proiezione:
    """Dove cade un punto rispetto al percorso."""
    route_km: float      # chilometro del percorso più vicino al punto
    lateral_km: float    # distanza in linea d'aria dal percorso
    side: str            # "destra" o "sinistra" rispetto al senso di marcia


class RouteIndex:
    """Indice spaziale di una polilinea, per proiettare molti punti in fretta.

    ``km`` sono i chilometri progressivi dei vertici: di solito quelli del
    router (più fedeli della somma delle distanze in linea d'aria), altrimenti
    si calcolano con :func:`cumulative_km`.
    """

    def __init__(self, points: list[tuple[float, float]], km: list[float] | None = None):
        if len(points) < 2:
            raise ValueError("Il percorso deve avere almeno due punti.")
        self.points = points
        self.km = km if km is not None else cumulative_km(points)
        if len(self.km) != len(points):
            raise ValueError("Servono tanti chilometri progressivi quanti punti.")
        self._celle: dict[tuple[int, int], list[int]] = {}
        for i in range(len(points) - 1):
            for cella in self._celle_del_segmento(i):
                self._celle.setdefault(cella, []).append(i)

    @property
    def length_km(self) -> float:
        return self.km[-1]

    # ------------------------------------------------------------ griglia
    @staticmethod
    def _cella(lat: float, lon: float) -> tuple[int, int]:
        return (math.floor(lat / _CELLA_GRADI), math.floor(lon / _CELLA_GRADI))

    def _celle_del_segmento(self, i: int):
        (la1, lo1), (la2, lo2) = self.points[i], self.points[i + 1]
        c1, c2 = self._cella(la1, lo1), self._cella(la2, lo2)
        for x in range(min(c1[0], c2[0]), max(c1[0], c2[0]) + 1):
            for y in range(min(c1[1], c2[1]), max(c1[1], c2[1]) + 1):
                yield (x, y)

    def _segmenti_vicini(self, lat: float, lon: float, raggio_km: float) -> set[int]:
        cx, cy = self._cella(lat, lon)
        passo = max(1, math.ceil(raggio_km / (_CELLA_GRADI * _KM_PER_GRADO * 0.7)))
        trovati: set[int] = set()
        for x in range(cx - passo, cx + passo + 1):
            for y in range(cy - passo, cy + passo + 1):
                trovati.update(self._celle.get((x, y), ()))
        return trovati

    # ---------------------------------------------------------- proiezione
    def project(self, lat: float, lon: float, max_km: float = 10.0) -> Proiezione | None:
        """Proietta un punto sul percorso; ``None`` se è più lontano di ``max_km``."""
        migliore: tuple[float, float, str] | None = None
        for i in self._segmenti_vicini(lat, lon, max_km):
            d, km, lato = self._su_segmento(i, lat, lon)
            if migliore is None or d < migliore[0]:
                migliore = (d, km, lato)
        if migliore is None or migliore[0] > max_km:
            return None
        return Proiezione(route_km=migliore[1], lateral_km=migliore[0], side=migliore[2])

    def _su_segmento(self, i: int, lat: float, lon: float) -> tuple[float, float, str]:
        (la1, lo1), (la2, lo2) = self.points[i], self.points[i + 1]
        kx = math.cos(math.radians((la1 + la2) / 2)) * _KM_PER_GRADO
        ky = _KM_PER_GRADO
        bx, by = (lo2 - lo1) * kx, (la2 - la1) * ky
        px, py = (lon - lo1) * kx, (lat - la1) * ky
        l2 = bx * bx + by * by
        t = 0.0 if l2 == 0 else max(0.0, min(1.0, (px * bx + py * by) / l2))
        d = math.hypot(px - bx * t, py - by * t)
        km = self.km[i] + t * (self.km[i + 1] - self.km[i])
        # prodotto vettoriale: positivo = il punto sta a sinistra del senso di marcia
        lato = "sinistra" if (bx * py - by * px) > 0 else "destra"
        return d, km, lato

    # ------------------------------------------------- punti lungo il percorso
    def _indice(self, km: float) -> int:
        km = max(0.0, min(self.length_km, km))
        return max(1, min(len(self.km) - 1, bisect.bisect_left(self.km, km)))

    def point_at(self, km: float) -> tuple[float, float]:
        """Il punto del percorso al chilometro ``km`` (interpolato)."""
        i = self._indice(km)
        k0, k1 = self.km[i - 1], self.km[i]
        t = 0.0 if k1 == k0 else (max(0.0, min(self.length_km, km)) - k0) / (k1 - k0)
        (la1, lo1), (la2, lo2) = self.points[i - 1], self.points[i]
        return (la1 + (la2 - la1) * t, lo1 + (lo2 - lo1) * t)

    def bearing_at(self, km: float) -> float:
        """La direzione di marcia al chilometro ``km``.

        Si misura su un tratto di ~200 m attorno al punto e non sul singolo
        segmento: i vertici del router possono stare a pochi metri l'uno
        dall'altro, e un segmento cortissimo dà una direzione rumorosa.
        """
        a = self.point_at(max(0.0, km - 0.1))
        b = self.point_at(min(self.length_km, km + 0.1))
        if a == b:
            i = self._indice(km)
            a, b = self.points[i - 1], self.points[i]
        return bearing_deg(a, b)
