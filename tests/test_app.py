"""L'interfaccia si apre senza errori e la barra laterale chiede le cose giuste.

Gira l'app vera (senza browser né rete: finché non si preme il bottone non
parte nessuna richiesta), così un push che rompe l'interfaccia si ferma qui e
non arriva online.
"""
from pathlib import Path

from streamlit.testing.v1 import AppTest

APP = str(Path(__file__).resolve().parent.parent / "app.py")


def apri() -> AppTest:
    return AppTest.from_file(APP, default_timeout=60).run()


def test_l_auto_si_descrive_con_serbatoio_netto_e_consumo():
    at = apri()
    assert not at.exception
    assert [(n.label, n.value) for n in at.sidebar.number_input] == [
        ("Serbatoio netto (L)", 20), ("Consumo (L/100 km)", 8.0)]
    assert "**250 km**" in at.sidebar.caption[0].value
    assert [c.label for c in at.sidebar.checkbox] == ["Va anche a benzina (bifuel)"]


def test_le_preferenze_sono_poche_scelte():
    at = apri()
    assert [(s.label, s.value) for s in at.sidebar.button_group] == [
        ("Parto con", 100), ("Riserva di gas", 10), ("Deviazione massima", 8), ("Margine per i ritardi", 30)]
    assert not at.sidebar.slider and not at.sidebar.select_slider


def test_cambiando_carburante_cambiano_unita_e_bifuel():
    at = apri()
    at.sidebar.selectbox[0].set_value("Metano").run()
    assert [n.label for n in at.sidebar.number_input] == ["Serbatoio netto (kg)", "Consumo (kg/100 km)"]
    at.sidebar.selectbox[0].set_value("Gasolio").run()
    assert not at.exception and not at.sidebar.checkbox
