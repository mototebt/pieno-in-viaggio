# Pieno in Viaggio — istruzioni per Claude

Webapp Streamlit per pianificare i rifornimenti (soprattutto GPL) in base
all'autonomia e agli orari con il personale. Progetto gemello di *Meteo in
Viaggio* (stessa struttura: logica nel pacchetto, `app.py` solo interfaccia).

## Regole di lavoro

- **Niente sub-agent**, salvo richiesta esplicita dell'owner.
- Le affermazioni sullo stato (test, avvio, dati) si verificano con un tool prima di scriverle.
- Riassunti finali leggibili: esito in apertura, frasi complete, termini per esteso.
- Fatti non confermati: segnarli `⚠️ da verificare`.
- **Privacy**: nessun dato personale (nomi, email, targhe) nel codice, nei commenti o
  nelle richieste ai servizi esterni; User-Agent generico.
- Push, deploy e pubblicazioni solo su richiesta esplicita.

## Scelte da non rompere

- **GPL = orari con il personale** (`hours.availability(attended_only=True)`):
  H24 fuori autostrada vale solo di giorno; aree autostradali presidiate (presunto);
  orari ignoti mai "certo" (soglia `SOGLIA_CERTO` = 0,90).
- **Margine per i ritardi** (`Preferences.delay_margin_min`): la probabilità di una
  sosta è la media sulla finestra [arrivo, arrivo + margine] a passi di 15 minuti.
- La **mappa** calcola gli stati per ogni ritardo in Python, con la stessa funzione
  dell'ottimizzatore (`station_availability`): il browser sceglie solo quale mostrare.
- Niente "Quando partire": l'utente **sceglie** data e ora di partenza (richiesta esplicita).
- API MIMIT delle schede: **una richiesta alla volta** (in parallelo → 429), e solo
  attorno alle soste (`trip._da_leggere`).
- Deviazioni: OSRM `table` con `bearings` (±50°) per la carreggiata giusta; i
  distributori stradali agganciati per sbaglio all'autostrada si ri-agganciano
  (`corridor._riaggancia_sospetti`).
- Colori di stato (buono/attenzione/serio/critico) riservati agli stati dei
  distributori, sempre con simbolo ✓ ? ! ✕ e frase; il resto dell'interfaccia è blu/grigio.

## Comandi

- Test: `.venv/Scripts/python -m pytest -q`
- App: `.venv/Scripts/streamlit run app.py`
- Riga di comando: `.venv/Scripts/python -m pieno_viaggio Napoli Gubbio --partenza 2026-12-11T08:00`
