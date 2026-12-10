from datetime import datetime

from conftest import distributore
from pieno_viaggio.models import Preferences, Vehicle
from pieno_viaggio.trip import Corridor, plan_on

GPL = Vehicle("prova", "GPL", range_km=250.0, tank_units=20.0, bifuel=True, petrol_l_100km=6.0)
NOTTE = datetime(2026, 12, 11, 1, 0)


def corridoio(route, candidati):
    return Corridor(route=route, candidates=candidati, data_source="prova", fuel="GPL",
                    max_detour_km=8.0, messages=[])


def test_di_notte_la_riserva_puo_stare_molto_prima(route300, tmp_path):
    # 300 km col pieno da 250: la sosta va fra il km 60 e il 240. L'area al km 165
    # è 35 km prima di quella scelta, ma col pieno da lì si arriva lo stesso.
    cand = [distributore(1, 165, 0.95, autostrada=True), distributore(2, 200, 0.90, autostrada=True)]
    r = plan_on(corridoio(route300, cand), GPL, Preferences(), NOTTE, load_details=False, cache_dir=tmp_path)
    assert [s.candidate.station.id for s in r.plans[0].stops] == [2]
    assert [c.station.id for c, _ in r.backups[(0, 0)]] == [1]
    assert not any("alternativa" in m for m in r.messages)


def test_se_non_ci_sono_alternative_lo_dice(route300, tmp_path):
    cand = [distributore(2, 200, 0.90, autostrada=True)]
    r = plan_on(corridoio(route300, cand), GPL, Preferences(), NOTTE, load_details=False, cache_dir=tmp_path)
    assert r.backups[(0, 0)] == []
    assert any("prosegui a benzina" in m for m in r.messages)


def test_l_auto_si_descrive_con_serbatoio_e_consumo():
    from pieno_viaggio.models import AUTO_GPL, SERBATOIO_TIPICO, Vehicle
    auto = Vehicle.from_tank("GPL", 20.0, 8.0)
    assert auto.range_km == 250.0 and auto.tank_units == 20.0 and auto.bifuel
    assert auto.consumption_100km == 8.0 and auto.units_per_km == 0.08
    assert auto.petrol_l_100km == 6.2            # il GPL consuma ~30% in più della benzina
    assert Vehicle.from_tank("Metano", 12.0, 4.0).range_km == 300.0
    assert not Vehicle.from_tank("Gasolio", 45.0, 5.0).bifuel
    assert AUTO_GPL == auto and set(SERBATOIO_TIPICO) == {"GPL", "Metano", "Benzina", "Gasolio"}
    assert "Lexus" not in auto.name and auto.name == "Auto a GPL"
