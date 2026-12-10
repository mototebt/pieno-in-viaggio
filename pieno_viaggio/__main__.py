"""Riga di comando: il piano in Markdown, senza aprire l'app.

    python -m pieno_viaggio Napoli Gubbio --partenza 2026-12-11T08:00 --mappa mappa.html

Le località si cercano con Photon e si prende il primo risultato (in Italia,
di preferenza): per luoghi ambigui meglio l'app, che mostra le alternative.
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

from .geocoding import search_places
from .mapview import build_map_html
from .models import CT200H_GPL, Preferences
from .report import plan_markdown
from .trip import default_departure, plan_trip


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m pieno_viaggio", description=__doc__.splitlines()[0])
    ap.add_argument("luoghi", nargs="+", help="partenza, tappe, arrivo (almeno due)")
    ap.add_argument("--partenza", help="data e ora, es. 2026-12-11T08:00 (default: domani alle 8)")
    ap.add_argument("--carburante", default=CT200H_GPL.fuel, choices=["GPL", "Metano", "Benzina", "Gasolio"])
    ap.add_argument("--autonomia", type=float, default=CT200H_GPL.range_km, help="km con un pieno")
    ap.add_argument("--pieno", type=float, default=CT200H_GPL.tank_units, help="litri (kg) per pieno")
    ap.add_argument("--margine", type=float, default=30.0, help="minuti di ritardo da reggere")
    ap.add_argument("--deviazione", type=float, default=8.0, help="km massimi di deviazione")
    ap.add_argument("--mappa", type=Path, help="scrive qui la mappa HTML")
    ap.add_argument("--md", type=Path, help="scrive qui il piano in Markdown")
    a = ap.parse_args(argv)
    if len(a.luoghi) < 2:
        ap.error("servono almeno partenza e arrivo")

    luoghi = []
    for testo in a.luoghi:
        trovati = search_places(testo)
        if not trovati:
            print(f"Luogo non trovato: {testo}", file=sys.stderr)
            return 2
        luoghi.append(trovati[0])
    from dataclasses import replace
    veicolo = replace(CT200H_GPL, fuel=a.carburante, range_km=a.autonomia, tank_units=a.pieno)
    if veicolo != CT200H_GPL:
        veicolo = replace(veicolo, name=f"Veicolo a {a.carburante}")
    prefs = Preferences(delay_margin_min=a.margine, max_detour_km=a.deviazione)
    partenza = datetime.fromisoformat(a.partenza) if a.partenza else default_departure()
    risultato = plan_trip(luoghi, veicolo, prefs, partenza)
    testo = plan_markdown(risultato, 0)
    if a.md:
        a.md.write_text(testo, encoding="utf-8")
    if a.mappa:
        a.mappa.write_text(build_map_html(risultato, 0 if risultato.plans else None), encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    print(testo)
    return 0 if risultato.plans else 1


if __name__ == "__main__":
    raise SystemExit(main())
