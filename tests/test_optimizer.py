from dataclasses import replace
from datetime import datetime

from conftest import distributore, orari_feriali
from pieno_viaggio.models import Preferences, Vehicle
from pieno_viaggio.optimizer import optimize, plan_all, station_availability, STRATEGIE

GPL = Vehicle("prova", "GPL", range_km=250.0, tank_units=20.0, bifuel=True, petrol_l_100km=6.0)
VENERDI_8 = datetime(2026, 12, 11, 8, 0)
ECONOMICO = next(s for s in STRATEGIE if s.key == "economico")


def test_nessuna_sosta_se_basta_il_pieno():
    from conftest import percorso_dritto
    corto = percorso_dritto(200.0)
    piano = optimize(corto, [], GPL, Preferences(), VENERDI_8)
    assert piano is not None and piano.n_stops == 0
    assert piano.arrival_km_left >= Preferences().arrival_min_km


def test_serve_una_sosta_e_la_riserva_e_rispettata(route300):
    cand = [distributore(1, 120, 0.90, autostrada=True), distributore(2, 230, 0.90, autostrada=True)]
    piano = optimize(route300, cand, GPL, Preferences(), VENERDI_8)
    assert piano.n_stops == 1
    for s in piano.stops:
        assert s.arrival_km_left >= Preferences().reserve_km - 1e-6
    assert piano.arrival_km_left >= Preferences().arrival_min_km - 1e-6


def test_impossibile_senza_distributori(route300):
    assert optimize(route300, [], GPL, Preferences(), VENERDI_8) is None


def test_il_gpl_di_notte_va_in_autostrada(route300):
    """Alle 3 di notte un distributore con orari ignoti non ha il personale: si sceglie l'area."""
    cand = [distributore(1, 150, 0.95, autostrada=True),
            distributore(2, 160, 0.75, deviazione_km=1.0, deviazione_min=3.0)]
    notte = datetime(2026, 12, 11, 1, 0)
    piano = optimize(route300, cand, GPL, Preferences(), notte, strategy=ECONOMICO)
    assert [s.candidate.station.id for s in piano.stops] == [1]


def test_di_giorno_l_economico_sceglie_il_piu_conveniente(route300):
    cand = [distributore(1, 150, 0.95, autostrada=True),
            distributore(2, 160, 0.75, orari=orari_feriali(), deviazione_km=1.0, deviazione_min=3.0)]
    piano = optimize(route300, cand, GPL, Preferences(), VENERDI_8, strategy=ECONOMICO)
    assert [s.candidate.station.id for s in piano.stops] == [2]


def test_il_margine_per_i_ritardi_evita_chi_chiude_subito(route300):
    """Si passa alle 12:06 da un impianto che chiude alle 12:30: con 30 min di margine è un rischio."""
    cand = [distributore(1, 150, 0.95, autostrada=True),
            distributore(2, 160, 0.75, orari=orari_feriali(), deviazione_km=1.0, deviazione_min=3.0)]
    partenza = datetime(2026, 12, 11, 10, 30)
    senza = optimize(route300, cand, GPL, Preferences(delay_margin_min=0), partenza, strategy=ECONOMICO)
    con = optimize(route300, cand, GPL, Preferences(delay_margin_min=60), partenza, strategy=ECONOMICO)
    assert [s.candidate.station.id for s in senza.stops] == [2]
    assert [s.candidate.station.id for s in con.stops] == [1]


def test_etichetta_del_margine():
    c = distributore(2, 160, 0.75, orari=orari_feriali())
    a = station_availability(c.station, datetime(2026, 12, 11, 12, 10), "GPL",
                             Preferences(delay_margin_min=30))
    assert "margine 20 min" in a.label
    assert a.level != "certo"


def test_piani_senza_doppioni(route300):
    cand = [distributore(1, 120, 0.90, autostrada=True), distributore(2, 230, 0.90, autostrada=True),
            distributore(3, 200, 0.80, orari=orari_feriali(), deviazione_km=2.0, deviazione_min=4.0)]
    piani = plan_all(route300, cand, GPL, Preferences(), VENERDI_8)
    firme = [p.signature() for p in piani]
    assert len(firme) == len(set(firme))
    assert piani[0].key == "consigliato"


def test_benzina_solo_se_concessa(route300):
    """Unico distributore oltre l'autonomia: senza benzina nessun piano, con la benzina sì."""
    cand = [distributore(1, 270, 0.90, autostrada=True)]
    assert optimize(route300, cand, GPL, Preferences(), VENERDI_8) is None
    piano = optimize(route300, cand, GPL, replace(Preferences(), allow_petrol=True), VENERDI_8)
    assert piano is not None and piano.petrol_km > 0
