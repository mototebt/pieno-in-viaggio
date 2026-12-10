from datetime import date, datetime

from conftest import orari_feriali
from pieno_viaggio.hours import (DayHours, WeeklyHours, availability, easter, is_holiday,
                                 needs_attendant, parse_mimit)

VENERDI = date(2026, 12, 11)
DOMENICA = date(2026, 12, 13)


def alle(giorno, ora, minuto=0):
    return datetime(giorno.year, giorno.month, giorno.day, ora, minuto)


def test_pasqua_e_festivi():
    assert easter(2027) == date(2027, 3, 28)
    assert is_holiday(date(2026, 12, 25))
    assert is_holiday(date(2027, 3, 29))          # Pasquetta
    assert not is_holiday(VENERDI)


def test_parse_scheda_mimit():
    righe = [{"giornoSettimanaId": g, "flagOrarioContinuato": False,
              "oraAperturaMattina": "07:00", "oraChiusuraMattina": "12:30",
              "oraAperturaPomeriggio": "15:30", "oraChiusuraPomeriggio": "19:00"} for g in range(1, 7)]
    righe.append({"giornoSettimanaId": 7, "flagChiusura": True})
    righe.append({"giornoSettimanaId": 8})
    orari = parse_mimit(righe)
    assert orari.days[1].describe() == "07:00–12:30, 15:30–19:00"
    assert orari.days[7].kind == "chiuso"
    assert orari.days[8].kind == "nc"


def test_gpl_presidiato_negli_orari_dichiarati():
    a = availability(orari_feriali(), alle(VENERDI, 10), attended_only=True)
    assert a.level == "certo"
    assert "presidiato" in a.label and "12:30" in a.label
    assert a.closes_in == 150


def test_gpl_nella_pausa_pranzo_non_c_e_nessuno():
    a = availability(orari_feriali(), alle(VENERDI, 13), attended_only=True)
    assert a.level == "chiuso"
    assert "riapre alle 15:30" in a.label
    assert a.opens_in == 150


def test_benzina_fuori_orario_resta_il_self():
    a = availability(orari_feriali(), alle(VENERDI, 13), attended_only=False)
    assert a.level == "probabile"
    assert "self" in a.label


def test_domenica_chiuso_dichiarato():
    a = availability(orari_feriali(), alle(DOMENICA, 10), attended_only=True)
    assert a.level == "chiuso"


def test_h24_fuori_autostrada_di_notte_non_vale_per_il_gpl():
    h24 = WeeklyHours({g: DayHours("h24") for g in range(1, 8)})
    notte = availability(h24, alle(VENERDI, 2), attended_only=True)
    giorno = availability(h24, alle(VENERDI, 10), attended_only=True)
    assert notte.level == "chiuso"
    assert giorno.level == "probabile"          # mai "certo": il personale non è dichiarato
    assert availability(h24, alle(VENERDI, 2), attended_only=False).level == "certo"


def test_area_autostradale_senza_orari_e_presidiata():
    a = availability(None, alle(DOMENICA, 3), motorway=True, attended_only=True)
    assert a.level == "certo"
    assert "presidiato" in a.label


def test_orari_ignoti_mai_certi():
    giorno = availability(None, alle(VENERDI, 10), attended_only=True)
    notte = availability(None, alle(VENERDI, 2), attended_only=True)
    assert giorno.level == "probabile"
    assert notte.level == "chiuso"


def test_chi_deve_servire():
    assert needs_attendant("GPL", has_self_price=False)
    assert needs_attendant("GPL", has_self_price=True)              # il GPL self non basta…
    assert not needs_attendant("GPL", has_self_price=True, trust_self_lpg=True)  # …se non ti fidi
    assert not needs_attendant("Benzina", has_self_price=True)
    assert needs_attendant("Benzina", has_self_price=False)
