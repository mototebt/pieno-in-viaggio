"""Testi, tabelle e link del piano: tutto ciò che si legge, fuori dalla mappa.

Numeri all'italiana (0,899 €/L, 16,66 €), orari in ora locale, frasi intere.
Le stesse funzioni servono all'app, all'esportazione in Markdown (da mettere
nel Drive e leggere dal telefono) e alla riga di comando.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from urllib.parse import quote

from .hours import GIORNI
from .mapview import maps_link
from .models import Candidate, Plan
from .optimizer import station_availability
from .trip import TripResult


def euro(v: float | None, cifre: int = 2) -> str:
    return "—" if v is None else f"{v:.{cifre}f} €".replace(".", ",")


def prezzo(v: float | None) -> str:
    return "—" if v is None else f"{v:.3f}".replace(".", ",")


def num(v: float, cifre: int = 1) -> str:
    return f"{v:.{cifre}f}".replace(".", ",")


def durata(minuti: float) -> str:
    m = int(round(minuti))
    if m < 60:
        return f"{m} min"
    return f"{m // 60} h {m % 60:02d} min"


def quando(t: datetime, rispetto_a: datetime | None = None) -> str:
    """ "10:27", oppure "sab 10:27" se il giorno è diverso da quello di riferimento."""
    if rispetto_a is not None and t.date() != rispetto_a.date():
        return f"{GIORNI[t.weekday()][:3]} {t:%H:%M}"
    return f"{t:%H:%M}"


def giorno_e_ora(t: datetime) -> str:
    return f"{GIORNI[t.weekday()]} {t:%d/%m} alle {t:%H:%M}"


def route_link(result: TripResult, plan: Plan | None) -> str:
    """Google Maps con partenza, soste (e tappe) come punti intermedi, arrivo."""
    luoghi = result.route.places
    if len(luoghi) < 2:
        return ""
    intermedi = [(p.lat, p.lon, None) for p in luoghi[1:-1]]
    if plan is not None:
        intermedi += [(s.candidate.station.lat, s.candidate.station.lon, s.candidate.route_km)
                      for s in plan.stops]
    # Le tappe dell'utente non hanno un km: si ordinano per vicinanza lungo il percorso.
    from .geo import RouteIndex
    indice = RouteIndex(result.route.points, result.route.cum_km)
    def km_di(t):
        if t[2] is not None:
            return t[2]
        pr = indice.project(t[0], t[1], 50.0)
        return pr.route_km if pr else 0.0
    intermedi.sort(key=km_di)
    url = ("https://www.google.com/maps/dir/?api=1"
           f"&origin={luoghi[0].lat:.6f},{luoghi[0].lon:.6f}"
           f"&destination={luoghi[-1].lat:.6f},{luoghi[-1].lon:.6f}&travelmode=driving")
    if intermedi:
        url += "&waypoints=" + quote("|".join(f"{a:.6f},{b:.6f}" for a, b, _ in intermedi[:9]))
    return url


def dove_rispetto(riserva, sosta) -> str:
    """Dove sta una riserva rispetto alla sosta: «km 201, 31 km prima»."""
    diff = riserva.route_km - sosta.candidate.route_km
    if abs(diff) < 1:
        return f"km {riserva.route_km:.0f}, alla stessa altezza"
    return f"km {riserva.route_km:.0f}, {abs(diff):.0f} km {'dopo' if diff > 0 else 'prima'}"


def stop_rows(result: TripResult, plan_index: int) -> list[dict]:
    """Una riga per sosta (con le riserve), per la tabella del piano."""
    plan = result.plans[plan_index]
    righe = []
    for i, s in enumerate(plan.stops):
        c = s.candidate
        st = c.station
        riserve = result.backups.get((plan_index, i), [])
        righe.append({
            "Sosta": i + 1,
            "km": round(c.route_km),
            "Arrivo": quando(s.eta, result.departure),
            "Distributore": st.title,
            "Dove": f"{st.place} · {'area autostradale' if st.motorway else 'fuori autostrada'}",
            "Prezzo €/L": prezzo(s.price),
            "Litri": num(s.units),
            "Spesa": euro(s.cost),
            "Pieno": "sì" if s.full else "no",
            "Orario": f"{s.availability.icon} {s.availability.label}",
            "Orari del giorno": s.availability.detail,
            "Deviazione": f"{num(c.detour_km)} km · {c.detour_min:.0f} min",
            "Gas all'arrivo → ripartenza": f"{s.arrival_km_left:.0f} → {s.depart_km_left:.0f} km",
            "Riserve": "; ".join(f"{b.station.title} ({b.station.place}) {prezzo(b.price)}, "
                                 f"{dove_rispetto(b, s)}, {d.icon} {d.label}" for b, d in riserve) or "—",
            "Navigazione": maps_link(st.lat, st.lon),
        })
    return righe


def station_rows(result: TripResult, plan_index: int | None) -> list[dict]:
    """Tutti i distributori utilizzabili, con l'orario di passaggio: la tabella della mappa."""
    from .mapview import delay_before_km
    plan = result.plans[plan_index] if plan_index is not None and result.plans else None
    prefs = result.prefs
    righe = []
    for c in sorted((c for c in result.candidates if c.price and c.detour_km <= prefs.max_detour_km),
                    key=lambda c: c.route_km):
        eta = result.departure + timedelta(
            minutes=result.route.minutes_at(c.route_km)
            + delay_before_km(plan, c.route_km, prefs.stop_minutes) + c.detour_min / 2.0)
        a = station_availability(c.station, eta, result.vehicle.fuel, prefs, margin_min=0)
        st = c.station
        p = st.best_price()
        righe.append({
            "km": round(c.route_km),
            "Distributore": st.title,
            "Comune": st.place,
            "Tipo": "autostrada" if st.motorway else "fuori",
            "Prezzo €/L": round(p.value, 3) if p else None,
            "Servizio": ("self" if p.self_service else "servito") if p else "",
            "Prezzo del": p.updated.strftime("%d/%m") if p and p.updated else "",
            "Deviazione km": round(c.detour_km, 1),
            "Passaggio": quando(eta, result.departure),
            "Stato": f"{a.icon} {a.label}",
            "Orari del giorno": a.detail,
            "Navigazione": maps_link(st.lat, st.lon),
        })
    return righe


def plan_markdown(result: TripResult, plan_index: int = 0) -> str:
    """Il piano in Markdown, da leggere sul telefono (anche senza rete)."""
    r = result
    righe = [f"# ⛽ {r.route.name} · {r.vehicle.fuel}", ""]
    righe.append(f"- **Partenza:** {giorno_e_ora(r.departure)}")
    righe.append(f"- **Percorso:** {num(r.route.distance_km, 0)} km, {durata(r.route.duration_min)} di guida")
    v = r.vehicle
    auto = f"a {v.fuel}" + (" (va anche a benzina)" if v.bifuel else "")
    righe.append(f"- **Auto:** {auto} · serbatoio netto {num(v.tank_units, 0)} {v.unit}, "
                 f"consumo {num(v.consumption_100km)} {v.unit}/100 km → autonomia {v.range_km:.0f} km")
    righe.append(f"- **Dati:** {r.data_source} · benzina di riferimento {prezzo(r.petrol_price)} €/L")
    righe.append("")
    if not r.plans:
        righe += ["**Nessun piano possibile.**", ""] + [f"- {m}" for m in r.messages]
        return "\n".join(righe)
    for i, p in enumerate(r.plans):
        segno = " (scelto)" if i == plan_index else ""
        righe.append(f"## {p.label}{segno}")
        righe.append(f"_{p.description}_")
        righe.append("")
        righe.append(f"Spesa carburante **{euro(p.fuel_cost)}** · costo del viaggio {euro(p.trip_cost)} · "
                     f"{p.n_stops} {'sosta' if p.n_stops == 1 else 'soste'} · {durata(p.extra_minutes)} in più · arrivo "
                     f"{quando(p.arrival_time, r.departure)} con {p.arrival_km_left:.0f} km di gas")
        righe.append("")
        for j, s in enumerate(p.stops):
            c, st = s.candidate, s.candidate.station
            righe.append(f"{j + 1}. **{st.title}**, {st.place} "
                         f"({'area autostradale' if st.motorway else 'fuori autostrada'}), km {c.route_km:.0f}")
            righe.append(f"   - arrivo {quando(s.eta, r.departure)} · {s.availability.icon} {s.availability.label}")
            if s.availability.detail:
                righe.append(f"   - orari del giorno: {s.availability.detail}")
            righe.append(f"   - {prezzo(s.price)} €/L · {num(s.units)} {r.vehicle.unit} = {euro(s.cost)}"
                         f"{' (pieno)' if s.full else ''} · deviazione {num(c.detour_km)} km")
            righe.append(f"   - [naviga]({maps_link(st.lat, st.lon)})")
            for b, d in r.backups.get((i, j), []):
                righe.append(f"   - riserva: {b.station.title}, {b.station.place} · {prezzo(b.price)} €/L · "
                             f"{dove_rispetto(b, s)} · deviazione {num(b.detour_km)} km · {d.icon} {d.label} · "
                             f"[naviga]({maps_link(b.station.lat, b.station.lon)})")
        for w in p.warnings:
            righe.append(f"- ⚠️ {w}")
        link = route_link(r, p)
        if link:
            righe.append(f"- [Percorso con le soste in Google Maps]({link})")
        righe.append("")
    if r.messages:
        righe.append("## Note")
        righe += [f"- {m}" for m in r.messages]
        righe.append("")
    righe.append("⚠️ da verificare: orari e prezzi sono quelli comunicati al MIMIT dai gestori; "
                 "per il GPL contano gli orari **con il personale**.")
    return "\n".join(righe)
