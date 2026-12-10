import json
import re
from datetime import datetime

from conftest import distributore, orari_feriali
from pieno_viaggio.mapview import RITARDI_MIN, build_map_html, map_data
from pieno_viaggio.models import Preferences, Vehicle
from pieno_viaggio.optimizer import plan_all
from pieno_viaggio.report import durata, euro, plan_markdown, prezzo, route_link, station_rows
from pieno_viaggio.trip import TripResult

GPL = Vehicle("prova", "GPL", range_km=250.0, tank_units=20.0, bifuel=True, petrol_l_100km=6.0)


def risultato(route, partenza):
    cand = [distributore(1, 150, 0.95, autostrada=True),
            distributore(2, 160, 0.80, orari=orari_feriali(), deviazione_km=1.0, deviazione_min=3.0,
                         nome="Chiude </script> presto")]
    prefs = Preferences()
    piani = plan_all(route, cand, GPL, prefs, partenza, petrol_price=1.9, ref_price=0.85)
    return TripResult(route=route, vehicle=GPL, prefs=prefs, departure=partenza, candidates=cand,
                      plans=piani, backups={}, data_source="prova", petrol_price=1.9, ref_price=0.85)


def test_gli_stati_cambiano_col_ritardo(route300):
    r = risultato(route300, datetime(2026, 12, 11, 10, 30))      # passaggio verso le 12:07
    dati = map_data(r, 0)
    chiude = next(s for s in dati["st"] if "Chiude" in s["n"])
    livelli = [stato[0] for stato in chiude["s"]]
    assert len(livelli) == len(RITARDI_MIN)
    assert livelli[0] == 0                       # all'ora prevista c'è il personale…
    assert livelli[-1] == 3                      # …con due ore di ritardo no
    assert chiude["s"][0][2] is not None and chiude["s"][0][2] <= 30   # cartellino ⏱
    area = next(s for s in dati["st"] if s["k"] == 1)
    assert all(stato[0] == 0 for stato in area["s"])                     # l'area resta presidiata
    assert dati["arrivi"][-1] - dati["arrivi"][0] == RITARDI_MIN[-1]
    assert all(len(t) >= 2 for t in dati["tacche"])


def test_la_pagina_non_si_rompe_con_nomi_strani(route300):
    pagina = build_map_html(risultato(route300, datetime(2026, 12, 11, 8, 0)), 0)
    corpo = pagina.split("var D = ", 1)[1].split(";\n", 1)[0]
    assert "</script>" not in corpo
    dati = json.loads(corpo.replace("<\\/", "</"))
    assert any("</script>" in s["n"] for s in dati["st"])
    assert re.search(r'id="rit" type="range"', pagina)


def test_formati_italiani():
    assert euro(16.656) == "16,66 €"
    assert prezzo(0.799) == "0,799"
    assert durata(11) == "11 min"
    assert durata(125) == "2 h 05 min"


def test_link_e_testo_del_piano(route300):
    r = risultato(route300, datetime(2026, 12, 11, 8, 0))
    link = route_link(r, r.plans[0])
    assert link.startswith("https://www.google.com/maps/dir/?api=1")
    assert "waypoints=" in link
    testo = plan_markdown(r, 0)
    assert "## " + r.plans[0].label in testo
    assert "naviga" in testo
    assert "**Auto:** a GPL (va anche a benzina) · serbatoio netto 20 L, consumo 8,0 L/100 km → autonomia 250 km" in testo
    righe = station_rows(r, 0)
    assert [x["km"] for x in righe] == sorted(x["km"] for x in righe)
