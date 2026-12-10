"""Rigenera pieno_viaggio/dati/anagrafica.json.gz dall'anagrafica MIMIT del giorno.

Da lanciare da un computer in Italia (dal 2026-10-19 www.mimit.gov.it non
accetta connessioni dall'estero):

    .venv/Scripts/python tools/aggiorna_anagrafica.py

Perché serve: online (Streamlit Cloud, server all'estero) l'app trova i
distributori con la ricerca dell'Osservaprezzi, che non dice quali sono in
autostrada né in che comune stanno. Questo estratto lo dice: per ogni impianto
attivo, [1 se autostradale, comune, provincia]. Dati MIMIT, licenza IODL 2.0.
"""
from __future__ import annotations

import gzip
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pieno_viaggio import mimit  # noqa: E402

DEST = Path(__file__).resolve().parents[1] / "pieno_viaggio" / "dati" / "anagrafica.json.gz"


def main() -> int:
    impianti, estrazione = mimit.load_csv_stations("GPL")      # scarica (o riusa) i CSV del giorno
    testo = (mimit.CACHE_DIR / "csv" / "anagrafica_impianti_attivi.csv").read_text(encoding="utf-8", errors="replace")
    registro = mimit.parse_registry(testo)
    dati = {
        "fonte": "MIMIT, anagrafica degli impianti attivi (IODL 2.0)",
        "estrazione": mimit.extraction_date(testo.split("\n", 1)[0]) or estrazione,
        "impianti": {str(sid): [1 if st.motorway else 0, st.comune, st.provincia]
                     for sid, st in sorted(registro.items())},
    }
    DEST.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(DEST, "wt", encoding="utf-8", compresslevel=9) as f:
        json.dump(dati, f, ensure_ascii=False, separators=(",", ":"))
    autostradali = sum(v[0] for v in dati["impianti"].values())
    print(f"{len(dati['impianti'])} impianti ({autostradali} autostradali), estrazione {dati['estrazione']}: "
          f"{DEST.stat().st_size / 1024:.0f} KB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
