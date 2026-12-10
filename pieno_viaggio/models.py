"""Strutture dati condivise: luoghi, distributori, veicolo, preferenze, piano."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from .hours import Availability, WeeklyHours

# Nome del carburante come lo scrive il MIMIT → codice della ricerca Osservaprezzi.
CARBURANTI = {"GPL": 4, "Metano": 3, "Benzina": 1, "Gasolio": 2}
UNITA = {"GPL": "L", "Metano": "kg", "Benzina": "L", "Gasolio": "L"}


@dataclass(frozen=True)
class Place:
    """Un luogo con coordinate: partenza, arrivo o tappa intermedia."""
    label: str
    lat: float
    lon: float

    @property
    def short(self) -> str:
        return self.label.split(",")[0].strip() or self.label


_MINUSCOLE = {"di", "de", "del", "dei", "degli", "della", "delle", "dello", "d'", "in", "nel", "nella",
              "sul", "sulla", "al", "alla", "e", "ed", "sopra", "sotto"}


def nome_comune(testo: str) -> str:
    """«SAN VITTORE DEL LAZIO» → «San Vittore del Lazio» (il MIMIT scrive tutto maiuscolo)."""
    parole = testo.strip().lower().split()
    fuori = []
    for i, w in enumerate(parole):
        if i and w in _MINUSCOLE:
            fuori.append(w)
        elif i and "'" in w and w.split("'")[0] + "'" in {"d'", "nell'", "dell'", "sull'", "all'"}:
            testa, coda = w.split("'", 1)
            fuori.append(f"{testa}'{coda[:1].upper()}{coda[1:]}")
        else:
            fuori.append("'".join(x[:1].upper() + x[1:] for x in w.split("'")))
    return " ".join(fuori)


@dataclass(frozen=True)
class Price:
    value: float                 # €/L (€/kg per il metano)
    self_service: bool
    updated: datetime | None = None


@dataclass
class Station:
    """Un impianto dell'anagrafica MIMIT, con i prezzi del solo carburante scelto."""
    id: int
    name: str
    brand: str
    kind: str                    # "autostrada" | "stradale"
    address: str
    comune: str
    provincia: str
    lat: float
    lon: float
    prices: list[Price] = field(default_factory=list)
    operator: str = ""
    hours: WeeklyHours | None = None
    services: list[str] = field(default_factory=list)
    details_loaded: bool = False  # scheda MIMIT letta (orari e prezzi freschi)
    source: str = "csv"           # "csv" (anagrafica completa) | "api" (ricerca di riserva)

    @property
    def motorway(self) -> bool:
        return self.kind == "autostrada"

    def best_price(self) -> Price | None:
        """Il prezzo più basso fra servito e self (il GPL è quasi sempre servito)."""
        return min(self.prices, key=lambda p: p.value) if self.prices else None

    @property
    def has_self(self) -> bool:
        return any(p.self_service for p in self.prices)

    @property
    def title(self) -> str:
        marca = self.brand if self.brand and self.brand.lower() not in self.name.lower() else ""
        return f"{marca} {self.name}".strip() if marca else self.name

    @property
    def place(self) -> str:
        return f"{nome_comune(self.comune)} ({self.provincia})" if self.comune else self.provincia


@dataclass
class Candidate:
    """Un distributore che si può raggiungere dal percorso, con il costo per farlo."""
    station: Station
    route_km: float              # chilometro del percorso da cui si devia
    lateral_km: float            # distanza in linea d'aria dal percorso
    side: str                    # "destra" | "sinistra"
    detour_km: float             # km in più, andata e ritorno
    detour_min: float            # minuti in più di guida, andata e ritorno
    detour_source: str = "stima" # "router" se misurata, "stima" se calcolata a occhio
    road: str = ""               # la strada del percorso in quel punto
    on_motorway: bool = False    # il percorso, lì, è autostrada
    note: str = ""

    @property
    def price(self) -> float | None:
        p = self.station.best_price()
        return p.value if p else None


# Serbatoio netto (quello che entra davvero con un pieno) e consumo tipici per
# carburante: i valori di partenza dell'interfaccia e della riga di comando.
SERBATOIO_TIPICO = {"GPL": (20.0, 8.0), "Metano": (12.0, 4.5), "Benzina": (40.0, 6.5), "Gasolio": (45.0, 5.5)}
# Litri di benzina per unità di gas: il GPL consuma circa il 30% in più della
# benzina (in volume); un kg di metano vale circa 1,4 L di benzina.
_BENZINA_PER_UNITA = {"GPL": 1 / 1.3, "Metano": 1.4}


@dataclass(frozen=True)
class Vehicle:
    """Il veicolo, senza marca né modello: quanto entra in un pieno e quanto consuma."""
    name: str
    fuel: str = "GPL"
    range_km: float = 250.0      # autonomia col pieno (= distanza massima fra due soste)
    tank_units: float = 20.0     # litri (o kg) che entrano in un pieno: il serbatoio netto
    bifuel: bool = True          # finito il gas, l'auto va a benzina da sola
    petrol_l_100km: float = 6.2  # consumo a benzina, solo per le bifuel

    @classmethod
    def from_tank(cls, fuel: str = "GPL", tank_units: float = 20.0, consumption_100km: float = 8.0,
                  bifuel: bool | None = None) -> "Vehicle":
        """Dal serbatoio netto e dal consumo (per 100 km) all'autonomia."""
        if bifuel is None:
            bifuel = fuel in _BENZINA_PER_UNITA
        return cls(name=f"Auto a {fuel}", fuel=fuel, range_km=tank_units / consumption_100km * 100.0,
                   tank_units=tank_units, bifuel=bifuel,
                   petrol_l_100km=round(consumption_100km * _BENZINA_PER_UNITA.get(fuel, 1.0), 1))

    @property
    def consumption_100km(self) -> float:
        return self.tank_units / self.range_km * 100.0

    @property
    def units_per_km(self) -> float:
        return self.tank_units / self.range_km

    @property
    def unit(self) -> str:
        return UNITA.get(self.fuel, "L")


AUTO_GPL = Vehicle.from_tank("GPL", *SERBATOIO_TIPICO["GPL"])


@dataclass(frozen=True)
class Preferences:
    """Come si vuole viaggiare. I default sono pensati per un GPL bifuel."""
    start_fraction: float = 1.0          # quanto è pieno il serbatoio alla partenza (0–1)
    reserve_km: float = 10.0             # margine da non intaccare fra una sosta e l'altra
    arrival_min_km: float = 10.0         # con quanta autonomia arrivare
    max_detour_km: float = 8.0           # deviazione massima, andata e ritorno
    stop_minutes: float = 8.0            # quanto dura una sosta (servito + pagamento)
    value_of_time_eur_h: float = 10.0    # quanto vale un'ora di viaggio in più
    closed_penalty_eur: float = 8.0      # costo atteso se la pompa è chiusa
    min_open_probability: float = 0.3    # sotto questa soglia il distributore si scarta
    allow_petrol: bool = False           # bifuel: si accetta di finire il gas e andare a benzina
    max_petrol_km: float = 60.0          # tratto massimo a benzina, solo bifuel
    allow_unknown_hours: bool = True     # considerare anche chi non dichiara orari
    trust_self_lpg: bool = False         # GPL self fuori orario: ammesso dal 2014, ma rarissimo
    delay_margin_min: float = 30.0       # una sosta deve reggere anche a questo ritardo


@dataclass
class Stop:
    """Una sosta del piano."""
    candidate: Candidate
    eta: datetime
    arrival_km_left: float       # autonomia all'arrivo alla pompa
    depart_km_left: float        # autonomia ripartendo
    units: float                 # litri (o kg) da mettere
    price: float
    cost: float
    availability: Availability
    full: bool                   # pieno, o "quanto basta"


@dataclass
class Plan:
    """Un piano di soste completo, con i suoi numeri."""
    label: str
    description: str
    stops: list[Stop]
    fuel_cost: float             # spesa alla pompa durante il viaggio
    petrol_km: float             # km fatti a benzina perché il gas è finito
    petrol_cost: float
    extra_minutes: float         # soste + deviazioni
    arrival_km_left: float       # autonomia all'arrivo
    arrival_time: datetime
    objective: float             # il numero che l'ottimizzatore ha minimizzato
    trip_cost: float             # costo energetico del viaggio (vedi optimizer)
    profile: list[tuple[float, float]] = field(default_factory=list)  # (km, autonomia)
    warnings: list[str] = field(default_factory=list)
    key: str = ""                # chiave della strategia che l'ha prodotto

    @property
    def n_stops(self) -> int:
        return len(self.stops)

    def signature(self) -> tuple:
        """Gli impianti, in ordine: due piani con le stesse soste sono lo stesso piano
        anche se cambiano i litri (la differenza è di centesimi, non di scelta)."""
        return tuple(s.candidate.station.id for s in self.stops)


@dataclass
class Route:
    """Il percorso calcolato dal router."""
    points: list[tuple[float, float]]    # (lat, lon)
    cum_km: list[float]
    cum_min: list[float]
    roads: list[tuple[float, float, str, bool]]   # (km inizio, km fine, nome, autostrada?)
    places: list[Place] = field(default_factory=list)

    @property
    def distance_km(self) -> float:
        return self.cum_km[-1]

    @property
    def duration_min(self) -> float:
        return self.cum_min[-1]

    def minutes_at(self, km: float) -> float:
        """Minuti di guida dalla partenza al chilometro ``km`` (interpolati)."""
        import bisect
        km = max(0.0, min(self.distance_km, km))
        i = max(1, min(len(self.cum_km) - 1, bisect.bisect_left(self.cum_km, km)))
        k0, k1 = self.cum_km[i - 1], self.cum_km[i]
        t = 0.0 if k1 == k0 else (km - k0) / (k1 - k0)
        return self.cum_min[i - 1] + t * (self.cum_min[i] - self.cum_min[i - 1])

    def road_at(self, km: float) -> tuple[str, bool]:
        for a, b, nome, autostrada in self.roads:
            if a <= km <= b:
                return nome, autostrada
        return "", False

    @property
    def name(self) -> str:
        if len(self.places) >= 2:
            return f"{self.places[0].short} → {self.places[-1].short}"
        return "Percorso"
