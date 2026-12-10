"""Dove fermarsi e quanto mettere: l'ottimizzatore delle soste.

Il problema è un classico (il "gas station problem"): lungo una strada ci sono
distributori con prezzi diversi, il serbatoio è piccolo, si vuole spendere il
meno possibile. Qui ci sono quattro complicazioni vere:

1. **raggiungere un distributore costa**: chilometri e minuti di deviazione,
   più i minuti della sosta. Il tempo ha un valore (``value_of_time_eur_h``):
   a zero si cerca solo il risparmio, alzandolo si premiano le soste comode;
2. **il distributore può essere chiuso**: ogni sosta porta una probabilità di
   trovarlo aperto all'orario d'arrivo (:mod:`pieno_viaggio.hours`). Sotto una
   soglia si scarta, sopra si paga un costo atteso proporzionale al rischio;
3. **le auto a gas sono bifuel**: finito il GPL, l'auto va a benzina da sola.
   Di norma l'autonomia è un vincolo (la distanza massima fra due soste, meno
   la riserva), ma una strategia apposita accetta di finire il gas se qualche
   km a benzina costa meno di una sosta scomoda, e lo dichiara;
4. **il gas che resta nel serbatoio all'arrivo vale qualcosa**: lo si conta al
   prezzo di riferimento (di solito la mediana dei distributori della zona
   d'arrivo, dove lo si ricomprerebbe), così un pieno caro fatto alla fine non
   sembra un buon affare solo perché "avanza".

Il metodo è una programmazione dinamica a etichette, nell'ordine dei
chilometri. Si usa un risultato noto (Khuller, Malekian, Mestre, *To fill or
not to fill*, 2007): in un piano ottimo, a ogni sosta si fa **il pieno** oppure
si mette **quanto basta** per arrivare alla sosta successiva con la riserva.
Questo tiene piccolo il numero di stati: le autonomie possibili alla partenza
da una sosta sono al massimo una per ogni sosta successiva, più il pieno.

Le autonomie sono in **km** (come le pensa chi guida); litri ed euro si
ricavano dal consumo del veicolo.
"""
from __future__ import annotations

import statistics
from dataclasses import dataclass
from datetime import datetime, timedelta

from .hours import SOGLIA_CERTO, Availability, level_for, availability, needs_attendant
from .models import Candidate, Plan, Preferences, Route, Stop, Vehicle

EPS = 1e-6
ACQUISTO_MINIMO_KM = 15.0     # fermarsi per meno di così (~1 L) non ha senso
PENALITA_SOSTA_MENO_SOSTE = 1000.0


@dataclass
class _Nodo:
    km: float
    cand: Candidate | None = None       # None per partenza e arrivo
    mezza_deviazione: float = 0.0       # km per arrivarci (e altrettanti per tornare)
    prezzo: float | None = None
    minuti: float = 0.0                 # minuti di guida dalla partenza (senza soste)


@dataclass
class _Arrivo:
    nodo: int
    livello: float          # autonomia a gas all'arrivo (km)
    costo: float            # obiettivo accumulato, prima di comprare
    soldi: float
    benzina_km: float
    ritardo: float          # minuti accumulati per soste e deviazioni
    soste: int
    da: "_Partenza | None"
    eta: datetime | None = None
    disp: Availability | None = None


@dataclass
class _Partenza:
    nodo: int
    livello: float          # autonomia ripartendo (km)
    costo: float
    soldi: float
    benzina_km: float
    ritardo: float
    soste: int
    arrivo: _Arrivo | None  # None solo per la partenza del viaggio
    comprati_km: float = 0.0
    pieno: bool = False


@dataclass(frozen=True)
class Strategy:
    """Una variante dell'ottimizzazione, con il nome che vede l'utente."""
    key: str
    label: str
    description: str
    motorway_only: bool = False
    min_probability: float | None = None
    value_of_time: float | None = None
    stop_penalty: float = 0.0
    allow_petrol: bool | None = None     # None = come nelle preferenze
    bifuel_only: bool = False


STRATEGIE = [
    Strategy("consigliato", "Consigliato",
             "Il miglior compromesso fra spesa, tempo e rischio di trovare chiuso."),
    Strategy("sicuro", "Solo orari certi",
             "Solo distributori con il personale dichiarato all'orario d'arrivo, o aree autostradali.",
             min_probability=SOGLIA_CERTO),
    Strategy("economico", "Il più economico",
             "Il tempo non conta: conta solo quanto si spende.", value_of_time=0.0),
    Strategy("autostrada", "Senza uscire dall'autostrada",
             "Solo aree di servizio sul percorso: zero caselli, zero deviazioni.",
             motorway_only=True),
    Strategy("meno_soste", "Meno soste possibili",
             "Il minor numero di fermate; a parità, la più conveniente.",
             stop_penalty=PENALITA_SOSTA_MENO_SOSTE),
    Strategy("benzina", "Con qualche km a benzina",
             "Si lascia finire il gas se il distributore comodo è appena oltre l'autonomia: "
             "l'auto passa a benzina da sola, e quei km si pagano a benzina.",
             allow_petrol=True, bifuel_only=True),
]


PASSO_RITARDO_MIN = 15


def station_availability(station, when: datetime, fuel: str, prefs: Preferences,
                         margin_min: float | None = None) -> Availability:
    """Si può fare rifornimento lì a quell'ora? Per il GPL: c'è il personale?

    Con ``margin_min`` (di default ``prefs.delay_margin_min``) la sosta deve
    reggere anche a un ritardo: si guarda tutta la finestra [arrivo, arrivo +
    margine] a passi di un quarto d'ora e la probabilità è la media (un
    ritardo qualsiasi entro il margine, ugualmente probabile). Un distributore
    che chiude dieci minuti dopo il passaggio previsto scende così da "certo" a
    "incerto", e l'etichetta dice quanti minuti di margine restano.
    """
    presidio = needs_attendant(fuel, station.has_self, prefs.trust_self_lpg)

    def alle(t: datetime) -> Availability:
        return availability(station.hours, t, motorway=station.motorway, name=station.name,
                            attended_only=presidio)

    base = alle(when)
    margine = prefs.delay_margin_min if margin_min is None else margin_min
    if margine <= 0 or base.level == "chiuso":
        return base
    passi = list(range(PASSO_RITARDO_MIN, int(margine) + 1, PASSO_RITARDO_MIN))
    if not passi or passi[-1] < margine:
        passi.append(int(margine))
    campioni = [alle(when + timedelta(minutes=d)) for d in passi]
    p = (base.probability + sum(c.probability for c in campioni)) / (1 + len(campioni))
    if p >= base.probability - 0.02:
        return base
    if base.closes_in is not None:
        nota = f"margine {base.closes_in} min: se ritardi di più lo trovi chiuso"
    else:
        primo = next((d for d, c in zip(passi, campioni) if c.probability < 0.5), passi[-1])
        nota = f"con {primo} min di ritardo rischi di non trovare nessuno"
    return Availability(p, level_for(p), f"{base.label} · {nota}", base.detail,
                        closes_in=base.closes_in, opens_in=base.opens_in)


def reference_price(candidates: list[Candidate], route_length_km: float | None = None,
                    destination_window_km: float = 60.0) -> float | None:
    """Quanto vale il gas che avanza: la mediana dei prezzi nella zona d'arrivo.

    Se lì non ci sono distributori, la mediana di tutto il percorso.
    """
    prezzi = [c.price for c in candidates if c.price]
    if not prezzi:
        return None
    if route_length_km is not None:
        vicini = [c.price for c in candidates
                  if c.price and c.route_km >= route_length_km - destination_window_km]
        if len(vicini) >= 3:
            return statistics.median(vicini)
    return statistics.median(prezzi)


def optimize(route: Route, candidates: list[Candidate], vehicle: Vehicle, prefs: Preferences,
             departure: datetime, *, petrol_price: float = 1.90,
             ref_price: float | None = None, strategy: Strategy | None = None) -> Plan | None:
    """Il piano di soste migliore secondo ``strategy`` (``None`` se non ce n'è uno)."""
    strategy = strategy or STRATEGIE[0]
    U = vehicle.range_km
    riserva = max(0.0, min(prefs.reserve_km, U * 0.5))
    arrivo_min = max(riserva, prefs.arrival_min_km)
    upk = vehicle.units_per_km
    p_rif = ref_price if ref_price is not None else (reference_price(candidates) or 0.8)
    vot = strategy.value_of_time if strategy.value_of_time is not None else prefs.value_of_time_eur_h
    # Il gas che avanza all'arrivo vale il prezzo della zona d'arrivo più la sosta che
    # risparmia: arrivare a secco vuol dire fermarsi di nuovo appena arrivati. Senza
    # questa quota l'ottimizzatore consiglierebbe "metti 14 litri" per risparmiare
    # 30 centesimi, e una sosta in più a destinazione.
    p_credito = p_rif + (prefs.stop_minutes * vot / 60.0) / max(1.0, vehicle.tank_units)
    consenti_benzina = vehicle.bifuel and (
        strategy.allow_petrol if strategy.allow_petrol is not None else prefs.allow_petrol)
    benzina_eur_km = petrol_price * vehicle.petrol_l_100km / 100.0
    # Un km di riserva intaccata, nel caso peggiore, si fa a benzina invece che a gas.
    sovrapprezzo_riserva = max(0.0, benzina_eur_km - upk * p_rif)
    max_benzina = prefs.max_petrol_km if consenti_benzina else 0.0
    p_min = max(prefs.min_open_probability, strategy.min_probability or 0.0)
    L = route.distance_km

    usabili = [c for c in candidates
               if c.price and c.detour_km <= prefs.max_detour_km
               and (not strategy.motorway_only or (c.station.motorway and c.detour_km <= 1.0))]
    nodi = ([_Nodo(0.0)]
            + [_Nodo(c.route_km, c, c.detour_km / 2.0, c.price)
               for c in sorted(usabili, key=lambda c: c.route_km)]
            + [_Nodo(L)])
    fine = len(nodi) - 1
    for nodo in nodi:
        nodo.minuti = route.minutes_at(nodo.km)

    partenze: dict[int, list[_Partenza]] = {i: [] for i in range(len(nodi))}
    arrivi: dict[int, list[_Arrivo]] = {i: [] for i in range(len(nodi))}
    livello0 = max(0.0, min(1.0, prefs.start_fraction)) * U
    partenze[0].append(_Partenza(0, livello0, 0.0, 0.0, 0.0, 0.0, 0, None))
    cache_disp: dict[tuple[int, int], Availability] = {}

    def disponibilita(j: int, eta: datetime) -> Availability:
        chiave = (j, int(eta.timestamp() // 300))      # a passi di 5 minuti
        if chiave not in cache_disp:
            st = nodi[j].cand.station
            cache_disp[chiave] = station_availability(st, eta, vehicle.fuel, prefs)
        return cache_disp[chiave]

    for i in range(len(nodi)):
        # 1. dagli arrivi in i, le partenze da i (cioè: quanto comprare)
        if 0 < i < fine:
            for a in _pareto(arrivi[i]):
                for livello, pieno in _opzioni_acquisto(nodi, i, a.livello, U, riserva, arrivo_min):
                    comprati = livello - a.livello
                    spesa = comprati * upk * nodi[i].prezzo
                    partenze[i].append(_Partenza(
                        i, livello, a.costo + spesa, a.soldi + spesa, a.benzina_km,
                        a.ritardo, a.soste, a, comprati, pieno))
        # 2. dalle partenze da i, gli arrivi ai nodi successivi
        for p in _pareto(partenze[i]):
            portata = p.livello + max_benzina - (0.0 if consenti_benzina else riserva)
            for j in range(i + 1, len(nodi)):
                if nodi[j].km - nodi[i].km > portata + EPS:
                    break       # i nodi successivi sono ancora più lontani
                tratto = nodi[j].km - nodi[i].km + nodi[i].mezza_deviazione + nodi[j].mezza_deviazione
                resto = p.livello - tratto
                costo = p.costo
                if consenti_benzina:
                    benzina = max(0.0, -resto)
                    livello = max(0.0, resto)
                    if benzina > max_benzina + EPS:
                        continue
                    costo += benzina * benzina_eur_km + max(0.0, riserva - livello) * sovrapprezzo_riserva
                else:
                    if resto < riserva - EPS:
                        continue
                    benzina, livello = 0.0, resto
                if j == fine:
                    if livello < arrivo_min - EPS and (not consenti_benzina or arrivo_min > riserva + EPS):
                        continue
                    arrivi[j].append(_Arrivo(j, livello, costo, p.soldi, p.benzina_km + benzina,
                                             p.ritardo, p.soste, p))
                    continue
                c = nodi[j].cand
                eta = departure + timedelta(minutes=nodi[j].minuti + p.ritardo + c.detour_min / 2.0)
                disp = disponibilita(j, eta)
                if disp.probability < p_min:
                    continue
                if not prefs.allow_unknown_hours and disp.detail.startswith("orari non comunicati"):
                    continue
                minuti = prefs.stop_minutes + c.detour_min
                costo += (minuti * vot / 60.0
                          + (1.0 - disp.probability) * prefs.closed_penalty_eur
                          + strategy.stop_penalty)
                arrivi[j].append(_Arrivo(j, livello, costo, p.soldi, p.benzina_km + benzina,
                                         p.ritardo + minuti, p.soste + 1, p, eta, disp))

    if not arrivi[fine]:
        return None
    migliore = min(arrivi[fine], key=lambda a: (a.costo - a.livello * upk * p_credito, a.soste))
    return _costruisci_piano(migliore, nodi, route, vehicle, departure, strategy,
                             upk, p_rif, p_credito, benzina_eur_km, livello0, riserva)


def _opzioni_acquisto(nodi, i, livello_arrivo, U, riserva, arrivo_min):
    """Le autonomie con cui ripartire: il pieno, o quanto basta per una sosta successiva."""
    opzioni = []
    if U - livello_arrivo >= ACQUISTO_MINIMO_KM - EPS:
        opzioni.append((U, True))
    for k in range(i + 1, len(nodi)):
        serve = (nodi[k].km - nodi[i].km + nodi[i].mezza_deviazione + nodi[k].mezza_deviazione
                 + (arrivo_min if k == len(nodi) - 1 else riserva))
        if serve > U - EPS:
            break
        if serve - livello_arrivo >= ACQUISTO_MINIMO_KM - EPS:
            opzioni.append((serve, False))
    return opzioni


def _pareto(etichette):
    """Tiene solo le etichette non dominate: più autonomia E meno costo."""
    fuori = []
    miglior_costo = float("inf")
    for e in sorted(etichette, key=lambda e: (-e.livello, e.costo, e.ritardo)):
        if e.costo < miglior_costo - EPS:
            fuori.append(e)
            miglior_costo = e.costo
    return fuori


def _costruisci_piano(fine: _Arrivo, nodi, route, vehicle, departure, strategy,
                      upk, p_rif, p_credito, benzina_eur_km, livello0, riserva) -> Plan:
    catena: list[_Partenza] = []
    p = fine.da
    while p is not None and p.arrivo is not None:
        catena.append(p)
        p = p.arrivo.da
    catena.reverse()

    soste = []
    for p in catena:
        a = p.arrivo
        c = nodi[p.nodo].cand
        unita = p.comprati_km * upk
        soste.append(Stop(candidate=c, eta=a.eta, arrival_km_left=a.livello,
                          depart_km_left=p.livello, units=unita, price=nodi[p.nodo].prezzo,
                          cost=unita * nodi[p.nodo].prezzo, availability=a.disp, full=p.pieno))

    benzina_costo = fine.benzina_km * benzina_eur_km
    costo_viaggio = fine.soldi + benzina_costo + (livello0 - fine.livello) * upk * p_rif
    avvisi = []
    if fine.benzina_km > 0.5:
        avvisi.append(f"Circa {fine.benzina_km:.0f} km a benzina: il gas finisce prima della sosta "
                      f"e l'auto passa a benzina da sola (costo stimato {benzina_costo:.2f} €).")
    for s in soste:
        if s.arrival_km_left < riserva - 0.5:
            avvisi.append(f"Alla sosta di {s.candidate.station.place} arrivi con circa "
                          f"{s.arrival_km_left:.0f} km di gas, sotto la riserva di {riserva:.0f}.")
        if s.availability and s.availability.level == "incerto":
            avvisi.append(f"{s.candidate.station.title} ({s.candidate.station.place}): "
                          f"{s.availability.label}. Tieni pronta la riserva.")
    return Plan(
        label=strategy.label, description=strategy.description, stops=soste,
        fuel_cost=fine.soldi, petrol_km=fine.benzina_km, petrol_cost=benzina_costo,
        extra_minutes=fine.ritardo, arrival_km_left=fine.livello,
        arrival_time=departure + timedelta(minutes=route.duration_min + fine.ritardo),
        objective=fine.costo - fine.livello * upk * p_credito - fine.soste * strategy.stop_penalty,
        trip_cost=costo_viaggio,
        profile=_profilo(route.distance_km, livello0, soste, fine.livello),
        warnings=avvisi, key=strategy.key,
    )


def _profilo(L: float, livello0: float, soste: list[Stop],
             arrivo_finale: float) -> list[tuple[float, float]]:
    """Autonomia a gas lungo il viaggio, per il grafico: (km, autonomia).

    Se in un tratto il gas finisce, la linea tocca lo zero nel punto in cui
    finisce e lì resta fino alla sosta (quel pezzo si fa a benzina).
    """
    punti = [(0.0, livello0)]
    km, livello = 0.0, livello0
    for s in soste + [None]:
        verso = s.candidate.route_km if s else L
        arrivo = s.arrival_km_left if s else arrivo_finale
        if livello - (verso - km) < -EPS:            # il gas finisce in questo tratto
            punti.append((km + livello, 0.0))
            punti.append((verso, 0.0))
        else:
            punti.append((verso, arrivo))
        if s:
            punti.append((verso, s.depart_km_left))
            km, livello = verso, s.depart_km_left
    return punti


def plan_all(route: Route, candidates: list[Candidate], vehicle: Vehicle, prefs: Preferences,
             departure: datetime, *, petrol_price: float = 1.90,
             ref_price: float | None = None) -> list[Plan]:
    """Le strategie di :data:`STRATEGIE`, senza doppioni (piani identici si fondono).

    Se senza benzina non c'è nessun piano e l'auto è bifuel, si riprova
    accettando qualche km a benzina: meglio un piano dichiarato che nessun piano.
    """
    strategie = [s for s in STRATEGIE if vehicle.bifuel or not s.bifuel_only]
    piani = _esegui(strategie, route, candidates, vehicle, prefs, departure, petrol_price, ref_price)
    if not piani and vehicle.bifuel and not prefs.allow_petrol:
        con_benzina = [Strategy(s.key, s.label, s.description, s.motorway_only, s.min_probability,
                                s.value_of_time, s.stop_penalty, True, s.bifuel_only)
                       for s in strategie if s.key != "benzina"]
        piani = _esegui(con_benzina, route, candidates, vehicle, prefs, departure, petrol_price,
                        ref_price)
        for piano in piani:
            piano.warnings.insert(0, "Senza usare la benzina non c'è un piano possibile: "
                                     "qui si accetta di finire il gas in qualche tratto.")
    return piani


def _esegui(strategie, route, candidates, vehicle, prefs, departure, petrol_price, ref_price):
    piani: list[Plan] = []
    visti: dict[tuple, Plan] = {}
    uguali: dict[tuple, list[str]] = {}
    for s in strategie:
        piano = optimize(route, candidates, vehicle, prefs, departure, petrol_price=petrol_price,
                         ref_price=ref_price, strategy=s)
        if piano is None:
            continue
        if s.key == "benzina" and piano.petrol_km < 0.5:
            continue        # senza benzina è uno degli altri piani: niente doppione
        firma = piano.signature()
        if firma in visti:
            uguali[firma].append(s.label)
            continue
        visti[firma] = piano
        uguali[firma] = []
        piani.append(piano)
    for firma, nomi in uguali.items():
        if nomi:
            elenco = [f"«{n}»" for n in nomi]
            testo = elenco[0] if len(elenco) == 1 else ", ".join(elenco[:-1]) + " e " + elenco[-1]
            visti[firma].description += f" È anche il piano {testo}."
    return piani


def alternatives(stop: Stop, candidates: list[Candidate], route: Route, delay_before_min: float,
                 departure: datetime, prefs: Preferences, vehicle: Vehicle, n: int = 2,
                 earliest_km: float | None = None) -> list[tuple[Candidate, Availability]]:
    """Le riserve di una sosta: distributori che possono prenderne il posto.

    Si cercano dal primo punto da cui, col pieno, si arriva comunque alla sosta
    successiva (``earliest_km``, calcolato da chi chiama; altrimenti 30 km prima)
    fino al punto in cui l'autonomia d'arrivo finirebbe, e si ordinano per
    prezzo effettivo (prezzo + tempo + rischio spalmati sui litri di un pieno).
    Di notte conta: l'unica alternativa presidiata è spesso un'area di servizio
    qualche decina di km prima.
    """
    da = stop.candidate.route_km - 30.0 if earliest_km is None else earliest_km
    a = stop.candidate.route_km + max(0.0, stop.arrival_km_left - prefs.reserve_km)
    litri = max(1.0, vehicle.tank_units * 0.8)
    scelte = []
    for c in candidates:
        if c.station.id == stop.candidate.station.id or not c.price:
            continue
        if not (da <= c.route_km <= a) or c.detour_km > prefs.max_detour_km:
            continue
        eta = departure + timedelta(minutes=route.minutes_at(c.route_km) + delay_before_min
                                    + c.detour_min / 2.0)
        disp = station_availability(c.station, eta, vehicle.fuel, prefs)
        if disp.probability < max(0.5, prefs.min_open_probability):
            continue
        effettivo = (c.price + ((prefs.stop_minutes + c.detour_min) * prefs.value_of_time_eur_h / 60.0
                                + (1 - disp.probability) * prefs.closed_penalty_eur) / litri)
        scelte.append((effettivo, c, disp))
    scelte.sort(key=lambda t: t[0])
    return [(c, d) for _, c, d in scelte[:n]]


def gaps(route: Route, candidates: list[Candidate], max_gap_km: float) -> list[tuple[float, float]]:
    """I tratti più lunghi di ``max_gap_km`` senza distributori utilizzabili."""
    kms = sorted({0.0, route.distance_km} | {c.route_km for c in candidates})
    return [(a, b) for a, b in zip(kms, kms[1:]) if b - a > max_gap_km]
