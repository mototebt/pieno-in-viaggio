# ⛽ Pieno in Viaggio

Pianifica **dove fare rifornimento** lungo un viaggio, partendo da **serbatoio netto e
consumo** dell'auto (l'app ne ricava l'autonomia, cioè la distanza massima fra due
distributori) e dagli **orari dei distributori**. Pensata per il **GPL**, dove il problema vero è trovare qualcuno
alla pompa: per il GPL contano gli **orari con il personale**, non l'apertura.

## Cosa fa

- **Percorso** su strada (OSRM, dati OpenStreetMap) fra partenza, tappe e arrivo.
- **Distributori e prezzi** del giorno dal MIMIT (Osservaprezzi carburanti), con le
  aree di servizio autostradali distinte da quelle fuori autostrada.
- **Deviazioni reali**: per ogni distributore si misura col router quanti km e
  minuti costa raggiungerlo e tornare sul percorso, dalla carreggiata giusta.
- **Orari**: le schede MIMIT dei distributori vicini alle soste (lette solo dove
  servono). Per il GPL:
  - gli orari dichiarati sono gli orari **con il personale**;
  - un "H24" fuori autostrada vale di giorno, **non di notte** (di notte è self);
  - le aree autostradali si considerano presidiate giorno e notte (presunto);
  - chi non dichiara orari segue la curva degli orari tipici (feriale, sabato,
    domenica e festivi, Pasquetta compresa) e non è mai "certo".
- **Piani di sosta** ottimizzati (spesa, tempo, rischio di trovare chiuso):
  consigliato, solo orari certi, il più economico, senza uscire dall'autostrada,
  meno soste, con qualche km a benzina (auto bifuel). I piani uguali si fondono.
- **Auto senza marche né modelli**: carburante, serbatoio netto (per il GPL l'80%
  del serbatoio) e consumo ogni 100 km; se è bifuel, finito il gas va a benzina.
- **Preferenze come scelte rapide**: riserva di gas (10, 25 o 50 km), deviazione
  massima (3, 8 o 15 km) e margine per i ritardi (nessuno, 30 minuti, 1 ora): una
  sosta è sicura solo se trovi il personale anche arrivando con quel ritardo.
- **Mappa del passaggio**: ogni distributore ha il colore e il simbolo del suo
  stato all'ora in cui ci passi; il cursore **"Se ritardi di +0…+120 min"**
  ricolora la mappa in tempo reale, sposta gli orari lungo il percorso e mostra
  con ⏱ i minuti che restano prima che vada via il personale.
- **Riserve** per ogni sosta, link di navigazione Google Maps, grafico
  dell'autonomia, tabella di tutti i distributori, mappa e piano scaricabili
  (la mappa è una pagina autonoma da aprire sul telefono).

## Avvio

```bash
python -m venv .venv            # oppure: uv venv
.venv/Scripts/pip install -r requirements.txt     # Windows (Linux/Mac: .venv/bin/pip)
.venv/Scripts/streamlit run app.py
```

Riga di comando (piano in Markdown, più la mappa):

```bash
.venv/Scripts/python -m pieno_viaggio Napoli Gubbio --partenza 2026-12-11T18:00 --serbatoio 20 --consumo 8 --mappa output/mappa.html
```

Test: `.venv/Scripts/python -m pytest -q` (nessuna chiamata di rete; `tests/test_app.py`
apre anche l'interfaccia, così un push che la rompe non arriva online).

## Pubblicazione (Streamlit Community Cloud, come Meteo in Viaggio)

✅ **Online su <https://pieno-in-viaggio.streamlit.app/>**, dal repository pubblico
<https://github.com/mototebt/pieno-in-viaggio> (Python 3.13). Per una nuova app:

1. Il repository su GitHub (con GitHub Desktop: *Add local repository* → *Publish repository*).
2. Su <https://share.streamlit.io> → *Create app* → repository, branch `main`,
   file `app.py`; in *Advanced settings* **Python 3.13** → *Deploy*.
3. Da lì in poi ogni push su `main` ripubblica l'app da sola: **test verdi prima di pushare**
   (li ripete anche GitHub, `.github/workflows/tests.yml`).

Online i server sono all'estero. Il 10/12/2026 da Streamlit Cloud i CSV del MIMIT
hanno risposto (primo calcolo Napoli → Gubbio in circa 20 secondi); da GitHub invece
dal 19/10/2026 sono bloccati. Se succede anche qui, l'app passa da sola alla ricerca
dell'Osservaprezzi con l'estratto dell'anagrafica: provato simulandolo (CSV bloccati,
cache vuota), primo calcolo circa 40 secondi, piani identici.
Se nessuno la usa per un po', Streamlit Cloud la mette in pausa: al primo accesso
si risveglia con un clic.

## Dati e limiti

- **MIMIT** — CSV giornalieri (`anagrafica_impianti_attivi.csv`, `prezzo_alle_8.csv`)
  e API delle schede (`carburanti.mise.gov.it/ospzApi`). Licenza IODL 2.0.
  I CSV rispondono **solo dall'Italia**: dall'estero l'app ripiega sulla ricerca
  pubblica (più lenta). L'API rifiuta le chiamate dal browser (CORS): serve un
  server, e accetta una richiesta alla volta (con più richieste in parallelo
  risponde 429).
- **Estratto dell'anagrafica** (`pieno_viaggio/dati/anagrafica.json.gz`, 190 KB):
  per ogni impianto attivo, se è autostradale e in che comune sta. Serve alla
  ricerca di riserva, che queste cose non le dice; senza, online le aree di
  servizio non si riconoscerebbero (e di notte sono le uniche col personale).
  Va rigenerato ogni tanto **da un computer in Italia**:
  `.venv/Scripts/python tools/aggiorna_anagrafica.py`.
- **Orari**: li comunicano i gestori e possono essere vecchi; circa tre impianti
  su quattro non li dichiarano affatto. Per questo l'app distingue *dichiarato*,
  *di solito* e *a rischio*, e propone sempre le riserve.
- **GPL self**: il self-service GPL senza personale è ammesso dal DM 31/03/2014
  a condizioni precise, ma è rarissimo. C'è un'opzione per fidarsene, spenta.
- **Router**: il server pubblico di OSRM (`router.project-osrm.org`), gratuito e
  senza garanzie; si può puntare a un'altra istanza con `PIENO_OSRM_URL`.
- **Luoghi**: Photon (Komoot), con preferenza per l'Italia.
- **Mappa**: Leaflet con fondo OpenStreetMap (attribuzione obbligatoria, già inclusa).

Cache su disco in `.cache/` (CSV 6 ore, schede 12 ore); cartella diversa con
`PIENO_CACHE_DIR`.

## Struttura

| File | Cosa fa |
|---|---|
| `app.py` | interfaccia Streamlit (solo interfaccia) |
| `pieno_viaggio/trip.py` | la pipeline: `prepare_corridor` (lenta, in cache) e `plan_on` (veloce) |
| `pieno_viaggio/routing.py` | OSRM: percorso, deviazioni con la carreggiata giusta |
| `pieno_viaggio/mimit.py` | CSV e API del MIMIT, cache, schede una alla volta |
| `pieno_viaggio/corridor.py` | distributori vicini al percorso e loro deviazioni |
| `pieno_viaggio/hours.py` | orari, festività, probabilità di trovare il personale |
| `pieno_viaggio/optimizer.py` | programmazione dinamica delle soste, strategie, riserve |
| `pieno_viaggio/mapview.py` | la mappa col cursore del ritardo (pagina autonoma) |
| `pieno_viaggio/charts.py` | il grafico dell'autonomia |
| `pieno_viaggio/report.py` | testi, tabelle, link, esportazione Markdown |
| `pieno_viaggio/geocoding.py` | ricerca dei luoghi (Photon) |
| `pieno_viaggio/dati/anagrafica.json.gz` | estratto dell'anagrafica MIMIT (autostradale, comune, provincia) |
| `tools/aggiorna_anagrafica.py` | rigenera l'estratto (solo dall'Italia) |
