"""Pieno in Viaggio — interfaccia Streamlit.

Qui c'è solo l'interfaccia: la logica sta nel pacchetto ``pieno_viaggio``
(percorso, distributori, orari, ottimizzazione, mappa). Avvio in locale:

    streamlit run app.py

Il calcolo ha due metà con tempi molto diversi:

1. il **corridoio** (percorso, distributori MIMIT, deviazioni misurate col
   router): 15–40 secondi, dipende solo da dove si va, dal carburante e dalla
   deviazione massima. Si tiene in memoria per 6 ore;
2. il **piano** (orari, soste, riserve): pochi secondi, dipende da data e ora
   di partenza e dalle preferenze. Si rifà da solo quando cambiano.

Così, scelte le tappe, si può cambiare l'ora di partenza e vedere subito come
cambiano soste e orari, senza ripetere le richieste lente.
"""
from __future__ import annotations

import logging
import time as _time
from dataclasses import asdict
from datetime import datetime, time, timedelta

import streamlit as st
from streamlit_searchbox import st_searchbox

from pieno_viaggio import mimit
from pieno_viaggio.charts import range_profile_html
from pieno_viaggio.geocoding import search_places
from pieno_viaggio.mapview import build_map_html
from pieno_viaggio.models import CARBURANTI, SERBATOIO_TIPICO, UNITA, Place, Preferences, Vehicle
from pieno_viaggio.report import (dove_rispetto, durata, euro, giorno_e_ora, num, plan_markdown, prezzo, quando,
                                  route_link, station_rows)
from pieno_viaggio.routing import RoutingError
from pieno_viaggio.trip import Corridor, TripResult, default_departure, now_italy, plan_on, prepare_corridor

logging.basicConfig(level=logging.INFO)

st.set_page_config(page_title="Pieno in Viaggio", page_icon="⛽", layout="wide")

MAX_TAPPE = 6
MIN_LETTERE_RICERCA = 3
DEBOUNCE_MS = 350           # come Meteo in Viaggio: Photon è gratuito, niente richieste a ogni tasto
DURATA_CORRIDOIO_S = 6 * 3600
GIORNI_AVANTI = 60

# Le preferenze sono poche scelte rapide; il resto (durata di una sosta, valore
# del tempo, GPL self) resta ai valori di Preferences.
PARTO_CON = {25: "¼", 50: "½", 75: "¾", 100: "pieno"}
RISERVE_KM = [10, 25, 50]             # gas da non intaccare, fra le soste e all'arrivo
DEVIAZIONI_KM = [3, 8, 15]            # andata e ritorno
MARGINI_MIN = {0: "nessuno", 30: "30 min", 60: "1 ora"}
AIUTO_SERBATOIO = {
    "GPL": "Quanto entra davvero con un pieno: il serbatoio del GPL si riempie solo all'80%, "
           "quindi in uno da 26 L ne entrano circa 20.",
    "Metano": "Quanti kg entrano davvero con un pieno.",
}

FASI = {
    "percorso": "Calcolo il percorso",
    "distributori": "Leggo distributori e prezzi del MIMIT",
    "deviazioni": "Misuro quanto si devia per raggiungere i distributori",
    "ottimizzazione": "Cerco le soste migliori",
    "orari": "Leggo gli orari dei distributori vicini alle soste",
}


# ------------------------------------------------------------------ tappe

@st.cache_data(ttl=3600, show_spinner=False)
def _cached_search(testo: str) -> list[Place]:
    return search_places(testo)


def _cerca_tappa(testo: str) -> list[tuple[str, Place]]:
    if len((testo or "").strip()) < MIN_LETTERE_RICERCA:
        return []
    return [(p.label, p) for p in _cached_search(testo)]


def _etichetta_tappa(i: int, n: int) -> tuple[str, str]:
    if i == 0:
        return "🏁 Partenza", "es. Napoli, oppure piazza Garibaldi Napoli"
    if i == n - 1:
        return "🏁 Arrivo", "es. Gubbio"
    return f"📍 Tappa {i}", "es. Orte"


def _campi_tappe() -> list[tuple[str, Place | None]]:
    """Le caselle delle tappe con i suggerimenti mentre si scrive (come in Meteo in Viaggio).

    I valori vivono in ``st.session_state["tappe"]``; le caselle usano chiavi
    che cambiano a ogni aggiunta o rimozione (``tappe_gen``), perché Streamlit
    vieta di riscrivere lo stato di una casella già creata. La tappa nuova va
    prima dell'arrivo: chi aggiunge una sosta vuole infilarla in mezzo.
    """
    st.session_state.setdefault("tappe", [("", None), ("", None)])
    st.session_state.setdefault("tappe_gen", 0)
    precedenti = st.session_state["tappe"]
    gen = st.session_state["tappe_gen"]
    n = len(precedenti)
    correnti: list[tuple[str, Place | None]] = []
    for i in range(n):
        etichetta, aiuto = _etichetta_tappa(i, n)
        testo_prec, luogo_prec = precedenti[i]
        chiave = f"tappa_{gen}_{i}"
        scelta = st_searchbox(
            _cerca_tappa, key=chiave, label=etichetta, placeholder=aiuto, debounce=DEBOUNCE_MS,
            default=luogo_prec,
            default_searchterm=(luogo_prec.label if luogo_prec else testo_prec),
            default_options=[(luogo_prec.label, luogo_prec)] if luogo_prec else None,
        )
        stato = st.session_state.get(chiave)
        digitato = str(stato.get("search") or "") if isinstance(stato, dict) else ""
        correnti.append((digitato, scelta))

    def _rigenera(nuove):
        st.session_state["tappe"] = nuove
        st.session_state["tappe_gen"] = gen + 1
        st.rerun()

    c_piu, c_meno = st.columns(2)
    if c_piu.button("➕ Tappa", width="stretch", disabled=n >= MAX_TAPPE):
        _rigenera(correnti[:-1] + [("", None), correnti[-1]])
    if c_meno.button("➖ Tappa", width="stretch", disabled=n <= 2):
        _rigenera(correnti[:-2] + [correnti[-1]])
    st.session_state["tappe"] = correnti
    return correnti


def _errore_tappe(tappe) -> str | None:
    if len([p for _, p in tappe if p is not None]) < 2:
        a_meta = [t.strip() for t, p in tappe if p is None and t and t.strip()]
        if a_meta:
            return ("Manca la scelta per " + ", ".join(f"“{t}”" for t in a_meta)
                    + ": seleziona un suggerimento dall'elenco che compare mentre scrivi.")
        return "Scegli almeno una partenza e un arrivo nella barra laterale."
    return None


# ------------------------------------------------------------- calcolo

@st.cache_resource
def _memoria_corridoi() -> dict:
    """Corridoi già calcolati, condivisi fra le sessioni: {chiave: (istante, Corridor)}."""
    return {}


def _chiave_corridoio(luoghi: list[Place], carburante: str, deviazione: float) -> tuple:
    return (tuple((round(p.lat, 5), round(p.lon, 5)) for p in luoghi), carburante, float(deviazione))


def _corridoio(luoghi, carburante, deviazione, avanzamento) -> Corridor:
    memoria = _memoria_corridoi()
    chiave = _chiave_corridoio(luoghi, carburante, deviazione)
    trovato = memoria.get(chiave)
    if trovato and _time.time() - trovato[0] < DURATA_CORRIDOIO_S:
        return trovato[1]
    corridoio = prepare_corridor(luoghi, carburante, deviazione, progress=avanzamento)
    memoria[chiave] = (_time.time(), corridoio)
    return corridoio


def _calcola(luoghi, veicolo: Vehicle, prefs: Preferences, partenza: datetime) -> TripResult:
    """Corridoio (in memoria se già fatto) e piano, con la barra di avanzamento."""
    posto = st.empty()          # a calcolo finito il riquadro sparisce
    stato = posto.status("Calcolo in corso…", expanded=False)
    barra = stato.progress(0.0)

    def avanzamento(fase: str, fatto: int, totale: int):
        testo = FASI.get(fase, fase)
        if totale > 1:
            testo += f" ({fatto}/{totale})"
        stato.update(label=testo + "…")
        barra.progress(min(1.0, fatto / totale) if totale else 0.0)

    try:
        corridoio = _corridoio(luoghi, veicolo.fuel, prefs.max_detour_km, avanzamento)
        risultato = plan_on(corridoio, veicolo, prefs, partenza, progress=avanzamento)
    except Exception:
        stato.update(label="Calcolo non riuscito", state="error")
        raise
    posto.empty()
    return risultato


# ------------------------------------------------------------ barra laterale

st.title("⛽ Pieno in Viaggio")
st.caption("Dove fermarsi a fare rifornimento lungo il viaggio, con l'autonomia del tuo serbatoio "
           "e gli orari dei distributori. Per il GPL contano gli **orari con il personale**: "
           "senza benzinaio il GPL non si fa.")

with st.sidebar:
    st.header("🧭 Viaggio")
    tappe = _campi_tappe()
    domani = default_departure()
    oggi = now_italy().date()
    c_d, c_t = st.columns(2)
    data_partenza = c_d.date_input("Data di partenza", value=domani.date(), min_value=oggi,
                                   max_value=oggi + timedelta(days=GIORNI_AVANTI), format="DD/MM/YYYY")
    ora_partenza = c_t.time_input("Ora di partenza", value=time(8, 0), step=timedelta(minutes=15))

    st.header("🚗 Auto")
    carburanti = list(CARBURANTI)
    carburante = st.selectbox("Carburante", carburanti, index=carburanti.index("GPL"))
    unita = UNITA[carburante]
    serbatoio_tipico, consumo_tipico = SERBATOIO_TIPICO[carburante]
    serbatoio = st.number_input(f"Serbatoio netto ({unita})", 5, 150, int(serbatoio_tipico), 1,
                                key="serbatoio_" + carburante,
                                help=AIUTO_SERBATOIO.get(carburante, "Quanto entra davvero con un pieno."))
    consumo = st.number_input(f"Consumo ({unita}/100 km)", 2.0, 30.0, float(consumo_tipico), 0.1, format="%.1f",
                              key="consumo_" + carburante,
                              help="Per calcolarlo: quello che metti con un pieno, diviso i km che ci fai, "
                                   "per 100.")
    st.caption(f"Autonomia con un pieno: **{serbatoio / consumo * 100:.0f} km**, "
               "cioè la distanza massima fra due distributori.")
    bifuel = False
    if carburante in ("GPL", "Metano"):
        bifuel = st.checkbox("Va anche a benzina (bifuel)", value=True, key="bifuel_" + carburante,
                             help="Finito il gas l'auto passa a benzina da sola.")
    inizio = st.segmented_control("Parto con", list(PARTO_CON), default=100, required=True,
                                  format_func=PARTO_CON.get, width="stretch",
                                  help="Quanto è pieno il serbatoio quando parti.")
    veicolo = Vehicle.from_tank(carburante, float(serbatoio), float(consumo), bifuel=bifuel)

    st.header("⚙️ Preferenze di sosta")
    riserva = st.segmented_control("Riserva di gas", RISERVE_KM, default=10, required=True,
                                   format_func=lambda v: f"{v} km", width="stretch",
                                   help="Sotto questi km di gas non scendi mai: né fra una sosta e l'altra, "
                                        "né all'arrivo.")
    deviazione = st.segmented_control("Deviazione massima", DEVIAZIONI_KM, default=8, required=True,
                                      format_func=lambda v: f"{v} km", width="stretch",
                                      help="Quanto ti allontani al massimo dal percorso per un distributore, "
                                           "andata e ritorno.")
    margine = st.segmented_control("Margine per i ritardi", list(MARGINI_MIN), default=30, required=True,
                                   format_func=MARGINI_MIN.get, width="stretch",
                                   help="Una sosta conta come sicura solo se trovi il personale anche arrivando "
                                        "con questo ritardo. Sulla mappa puoi provare ritardi diversi.")
    prefs = Preferences(start_fraction=inizio / 100.0, reserve_km=float(riserva), arrival_min_km=float(riserva),
                        max_detour_km=float(deviazione), delay_margin_min=float(margine))
    avvia = st.button("⛽ Pianifica le soste", type="primary", width="stretch")

partenza = datetime.combine(data_partenza, ora_partenza)
errore = _errore_tappe(tappe)
luoghi = [p for _, p in tappe if p is not None]

# Il calcolo parte col bottone; poi, finché le tappe restano quelle, ogni cambio
# di ora o preferenze ripianifica da solo (il corridoio è già in memoria).
chiave_viaggio = (_chiave_corridoio(luoghi, veicolo.fuel, prefs.max_detour_km) if not errore else None)
chiave_piano = (chiave_viaggio, asdict(veicolo).__repr__(), asdict(prefs).__repr__(), partenza.isoformat())

if avvia and errore:
    st.warning(errore)
if avvia and not errore:
    st.session_state["viaggio"] = chiave_viaggio
if not errore and st.session_state.get("viaggio") == chiave_viaggio and chiave_viaggio is not None:
    if st.session_state.get("chiave_piano") != chiave_piano:
        try:
            st.session_state["risultato"] = _calcola(luoghi, veicolo, prefs, partenza)
            st.session_state["chiave_piano"] = chiave_piano
        except RoutingError as exc:
            st.error(f"Percorso non calcolabile: {exc}")
            st.session_state.pop("risultato", None)
        except mimit.DataUnavailable as exc:
            st.error(str(exc))
            st.session_state.pop("risultato", None)
        except Exception as exc:  # noqa: BLE001 — un errore di rete non deve far cadere l'app
            logging.exception("calcolo fallito")
            st.error(f"Qualcosa non ha funzionato ({type(exc).__name__}). Riprova fra poco.")
            st.session_state.pop("risultato", None)
elif st.session_state.get("risultato") is not None and st.session_state.get("viaggio") != chiave_viaggio:
    st.info("Hai cambiato tappe, carburante o deviazione: premi **Pianifica le soste** per ricalcolare.")

risultato: TripResult | None = st.session_state.get("risultato")

# ------------------------------------------------------------ risultati

def _mostra_soste(r: TripResult, ip: int) -> None:
    piano = r.plans[ip]
    if not piano.stops:
        st.success("Nessuna sosta necessaria: con quello che hai nel serbatoio arrivi a destinazione.")
    for i, s in enumerate(piano.stops):
        c, sta = s.candidate, s.candidate.station
        with st.container(border=True):
            st.markdown(f"**{i + 1}. {sta.title}** · {sta.place} · "
                        f"{'area di servizio autostradale' if sta.motorway else 'fuori autostrada'} · km {c.route_km:.0f}")
            a, b, cc = st.columns([2, 2, 1])
            a.markdown(f"Arrivo **{quando(s.eta, r.departure)}** · {s.availability.icon} {s.availability.label}")
            if s.availability.detail:
                a.caption(("Orario con personale" if r.vehicle.fuel == "GPL" else "Orario")
                          + f" del giorno: {s.availability.detail}")
            b.markdown(f"**{prezzo(s.price)} €/{r.vehicle.unit}** · {num(s.units)} {r.vehicle.unit} = "
                       f"**{euro(s.cost)}**{' (pieno)' if s.full else ''}")
            b.caption(f"Arrivi con {s.arrival_km_left:.0f} km di gas, riparti con {s.depart_km_left:.0f} · "
                      f"deviazione {num(c.detour_km)} km ({c.detour_min:.0f} min)")
            cc.link_button("🧭 Naviga", f"https://www.google.com/maps/dir/?api=1&destination="
                                        f"{sta.lat:.6f},{sta.lon:.6f}&travelmode=driving", width="stretch")
            riserve = r.backups.get((ip, i), [])
            if riserve:
                st.caption("Alternative, se lì non trovi nessuno: " + " · ".join(
                    f"{rb.station.title} ({rb.station.place}) {prezzo(rb.price)} €, {dove_rispetto(rb, s)}, "
                    f"deviazione {num(rb.detour_km)} km, {d.icon} {d.label}" for rb, d in riserve))


if risultato is None:
    st.info("Scrivi partenza e arrivo nella barra laterale, scegli **data e ora di partenza** e premi "
            "**Pianifica le soste**. Il primo calcolo di un percorso richiede circa mezzo minuto; "
            "poi puoi cambiare ora e preferenze e il piano si aggiorna in pochi secondi.")
    st.caption(mimit.ATTRIBUZIONE + " · percorsi: OSRM su dati OpenStreetMap · luoghi: Photon (Komoot).")
    st.stop()

r = risultato
st.markdown(f"**{r.route.name}** · {num(r.route.distance_km, 0)} km · {durata(r.route.duration_min)} di guida · "
            f"partenza {giorno_e_ora(r.departure)} · {r.vehicle.fuel}, autonomia {r.vehicle.range_km:.0f} km")
for m in r.messages:
    st.warning(m)

if not r.plans:
    st.error("Nessun piano di soste possibile con queste impostazioni.")
    ip = None
else:
    etichette = [f"{p.label} · {euro(p.trip_cost)}" for p in r.plans]
    scelta = st.radio("Piano", etichette, horizontal=True, index=0,
                      help="Il costo è quello del viaggio: carburante consumato (anche quello che "
                           "avanzi o che avevi in partenza, al prezzo della zona) più l'eventuale benzina.")
    ip = etichette.index(scelta)
    piano = r.plans[ip]
    st.caption(piano.description)
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Spesa alla pompa", euro(piano.fuel_cost))
    k2.metric("Soste", str(piano.n_stops))
    k3.metric("Tempo in più", durata(piano.extra_minutes))
    k4.metric("Arrivo", quando(piano.arrival_time, r.departure),
              help=f"Con {piano.arrival_km_left:.0f} km di gas nel serbatoio.")
    _mostra_soste(r, ip)
    for w in piano.warnings:
        st.warning(w)
    link = route_link(r, piano)
    if link:
        st.link_button("🗺️ Apri il percorso con le soste in Google Maps", link)

st.subheader("🗺️ Chi trovi al passaggio")
st.caption("Ogni distributore ha il colore e il simbolo del suo stato all'ora in cui ci passi "
           + ("(per il GPL: c'è il personale?). " if r.vehicle.fuel == "GPL" else ". ")
           + "Sposta il cursore **Se ritardi di** per vedere chi chiude se il viaggio va lento: "
           "⏱ indica i minuti che restano prima della chiusura. Quadrato = area autostradale, "
           "cerchio = fuori autostrada, numero = sosta del piano, R = riserva.")
mappa = build_map_html(r, ip)
st.iframe(mappa, height=640)
nome_file = r.route.name.replace(" → ", "-").replace(" ", "_")
c1, c2 = st.columns(2)
c1.download_button("⬇️ Scarica la mappa (da aprire sul telefono)", mappa,
                   file_name=f"mappa_{nome_file}_{r.departure:%Y%m%d_%H%M}.html", mime="text/html")
c2.download_button("⬇️ Scarica il piano (Markdown)", plan_markdown(r, ip or 0),
                   file_name=f"piano_{nome_file}_{r.departure:%Y%m%d_%H%M}.md", mime="text/markdown")

if ip is not None:
    st.subheader("⛽ Autonomia a gas lungo il percorso")
    st.iframe(range_profile_html(r, r.plans[ip]))
    st.caption("La linea è il gas che resta, in km; il tratteggio è la riserva. Gli scalini sono le soste.")

with st.expander("📋 Tutti i distributori lungo il percorso"):
    righe = station_rows(r, ip)
    st.dataframe(
        righe, hide_index=True, width="stretch",
        column_config={
            "Prezzo €/L": st.column_config.NumberColumn(format="%.3f"),
            "Navigazione": st.column_config.LinkColumn(display_text="apri"),
        },
    )
    st.caption(f"{len(righe)} distributori entro {num(r.prefs.max_detour_km, 0)} km di deviazione. "
               "Stato all'orario di passaggio previsto, senza ritardi.")

st.caption(f"{r.data_source} · benzina di riferimento {prezzo(r.petrol_price)} €/L · "
           + mimit.ATTRIBUZIONE + " · percorsi: OSRM su dati OpenStreetMap · luoghi: Photon (Komoot). "
           "⚠️ Orari e prezzi sono quelli comunicati dai gestori: verificali prima di contarci.")
