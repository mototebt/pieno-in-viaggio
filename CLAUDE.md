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
- **Niente marche o modelli d'auto** (richiesta esplicita): l'auto è carburante,
  serbatoio netto e consumo (`Vehicle.from_tank`); l'autonomia si calcola e si mostra.
- **Preferenze di sosta = poche scelte rapide** (richiesta esplicita): riserva,
  deviazione, margine per i ritardi. Niente cursori: il resto resta ai valori di
  `Preferences`. Nuove opzioni solo se servono davvero, e come scelte.
- API MIMIT delle schede: **una richiesta alla volta** (in parallelo → 429), e solo
  attorno alle soste (`trip._da_leggere`).
- Deviazioni: OSRM `table` con `bearings` (±50°) per la carreggiata giusta; i
  distributori stradali agganciati per sbaglio all'autostrada si ri-agganciano
  (`corridor._riaggancia_sospetti`).
- **Online i CSV MIMIT possono non rispondere** (www.mimit.gov.it blocca l'estero: da GitHub
  sì dal 2026-10-19, da Streamlit Cloud il 2026-12-10 no): la via di
  riserva (`mimit.search_zone` + estratto `pieno_viaggio/dati/anagrafica.json.gz`) deve
  restare funzionante. L'estratto si rigenera dall'Italia con `tools/aggiorna_anagrafica.py`.
- **Riserve**: si cercano da dove, col pieno, si arriva comunque alla sosta successiva
  (`trip.plan_on`, `earliest_km`): di notte l'unica alternativa presidiata è spesso
  un'area di servizio 30-50 km prima. Se non ce n'è nessuna, il piano lo dice.
- Niente pagine pubblicate su claude.ai (artifact) da questo account: mappe e piani
  si consegnano come file.
- Colori di stato (buono/attenzione/serio/critico) riservati agli stati dei
  distributori, sempre con simbolo ✓ ? ! ✕ e frase; il resto dell'interfaccia è blu/grigio.

## Comandi

- Test: `.venv/Scripts/python -m pytest -q`
- App: `.venv/Scripts/streamlit run app.py`
- Riga di comando: `.venv/Scripts/python -m pieno_viaggio Napoli Gubbio --partenza 2026-12-11T18:00 --serbatoio 20 --consumo 8`
