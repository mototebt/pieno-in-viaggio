from datetime import datetime

from pieno_viaggio.geo import RouteIndex, haversine_km
from pieno_viaggio.mimit import extraction_date, parse_prices, parse_registry
from pieno_viaggio.models import nome_comune

ANAGRAFICA = """Estrazione del 2026-12-09
idImpianto|Gestore|Bandiera|Tipo Impianto|Nome Impianto|Indirizzo|Comune|Provincia|Latitudine|Longitudine
1|GESTORE UNO|Api-Ip|Autostradale|MASCHERONE EST|A1 KM 21|FIANO ROMANO|RM|42.15|12.60
2|GESTORE DUE|Pompe Bianche|Stradale|VALMONTONE|VIA CASILINA KM 41|VALMONTONE|RM|41.77|12.92
3|RIGA ROTTA|senza colonne
4|FUORI|X|Stradale|ALL'ESTERO|via|PARIGI|XX|48.85|2.35
"""

PREZZI = """Estrazione del 2026-12-09
idImpianto|descCarburante|prezzo|isSelf|dtComu
1|GPL|0.899|0|09/12/2026 06:00:00
1|Benzina|1.999|1|09/12/2026 06:00:00
2|GPL|0.799|0|08/12/2026 07:30:00
2|GPL|0.700|0|01/01/2026 07:30:00
"""


def test_anagrafica():
    impianti = parse_registry(ANAGRAFICA)
    assert set(impianti) == {1, 2}                 # riga rotta e coordinate estere scartate
    assert impianti[1].motorway and not impianti[2].motorway
    assert impianti[2].comune == "VALMONTONE"


def test_prezzi_solo_del_carburante_e_recenti():
    prezzi = parse_prices(PREZZI, "GPL", today=datetime(2026, 12, 10))
    assert [p.value for p in prezzi[1]] == [0.899]
    assert [p.value for p in prezzi[2]] == [0.799]   # il prezzo di gennaio è troppo vecchio
    assert extraction_date(PREZZI.split("\n", 1)[0]) == "2026-12-09"


def test_proiezione_sul_percorso(route300):
    indice = RouteIndex(route300.points, route300.cum_km)
    lat, lon = route300.points[100]
    pr = indice.project(lat, lon + 0.01, 5.0)       # ~0,8 km a est del km 100
    assert abs(pr.route_km - 100) < 1.0
    assert 0.5 < pr.lateral_km < 1.2
    assert pr.side == "destra"                       # andando verso nord, l'est è a destra
    assert indice.project(lat, lon + 1.0, 5.0) is None
    assert abs(haversine_km((41.0, 14.0), (42.0, 14.0)) - 111.2) < 0.5


def test_nomi_dei_comuni():
    assert nome_comune("SAN VITTORE DEL LAZIO") == "San Vittore del Lazio"
    assert nome_comune("REGGIO NELL'EMILIA") == "Reggio nell'Emilia"
    assert nome_comune("SANT'ANGELO IN VADO") == "Sant'Angelo in Vado"
    assert nome_comune("L'AQUILA") == "L'Aquila"
    assert nome_comune("GUIDONIA MONTECELIO") == "Guidonia Montecelio"
