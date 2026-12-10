"""La mappa del viaggio: distributori colorati secondo l'orario del passaggio.

La domanda a cui risponde è quella di chi va a GPL: *quando passo di lì, c'è
qualcuno che me lo mette?* Ogni distributore ha il colore del suo stato
all'ora in cui ci si arriva (col piano scelto: le soste prima allungano i
tempi), e un **cursore del ritardo** (+0 … +120 minuti) mostra cosa succede se
il viaggio va lento: i distributori che chiudono poco dopo il passaggio
cambiano colore sotto gli occhi, e quelli che chiudono entro un'ora portano un
cartellino "⏱ 25′" con i minuti che restano.

Scelte di forma (dalle regole di visualizzazione del progetto):

- lo stato usa i **colori di stato** (buono, attenzione, serio, critico) e
  sempre insieme a un **simbolo** (✓ ? ! ✕) e a una frase nel tooltip: mai il
  solo colore;
- la **forma** dice il tipo: quadrato = area di servizio autostradale, cerchio
  = fuori autostrada (la domanda "autostradali o fuori");
- le soste del piano sono più grandi, con il numero; le riserve hanno la R;
- il cursore sta in una riga **sopra** la mappa, e cambia tutto quello che c'è
  sotto (marcatori, orari lungo il percorso, conteggi, arrivo).

Gli stati per ogni ritardo si calcolano qui in Python, con la stessa funzione
dell'ottimizzatore: il browser sceglie solo quale mostrare. Così la mappa non
può dire una cosa e il piano un'altra.

La pagina è autonoma (Leaflet da CDN, dati incorporati): l'app la mostra in un
riquadro, e la stessa pagina si scarica per aprirla sul telefono in viaggio.
"""
from __future__ import annotations

import html
import json
from datetime import datetime, timedelta

from .geo import haversine_km
from .hours import GIORNI
from .models import Candidate, Plan
from .optimizer import station_availability
from .trip import TripResult

RITARDI_MIN = (0, 15, 30, 45, 60, 90, 120)
LIVELLI = ("certo", "probabile", "incerto", "chiuso")
CARTELLINO_MAX_MIN = 60          # oltre un'ora di margine il cartellino non serve
PASSO_PERCORSO_KM = 0.12         # un punto ogni 120 m basta a disegnare la strada

GOOGLE_MAPS = "https://www.google.com/maps/dir/?api=1&destination={lat:.6f},{lon:.6f}&travelmode=driving"


def maps_link(lat: float, lon: float) -> str:
    """Link di navigazione a Google Maps verso le coordinate MIMIT del distributore."""
    return GOOGLE_MAPS.format(lat=lat, lon=lon)


def _semplifica(punti: list[tuple[float, float]], passo_km: float) -> list[list[float]]:
    """Tiene un punto ogni ``passo_km`` (più l'ultimo): la mappa resta leggera."""
    if not punti:
        return []
    fuori = [punti[0]]
    for p in punti[1:-1]:
        if haversine_km(fuori[-1], p) >= passo_km:
            fuori.append(p)
    fuori.append(punti[-1])
    return [[round(a, 5), round(b, 5)] for a, b in fuori]


def delay_before_km(piano: Plan | None, km: float, minuti_sosta: float) -> float:
    """Minuti persi nelle soste del piano che vengono prima del chilometro ``km``."""
    if piano is None:
        return 0.0
    return sum(minuti_sosta + s.candidate.detour_min for s in piano.stops
               if s.candidate.route_km < km - 1e-6)


def _minuti_del_giorno(t: datetime, giorno0: datetime) -> int:
    """Minuti dalla mezzanotte del giorno di partenza (oltre 1440 = giorno dopo).

    Per difetto, come ``strftime("%H:%M")``: la mappa e il piano devono dire la stessa ora.
    """
    return int((t - giorno0).total_seconds() // 60)


def _orari_del_giorno(c: Candidate, quando: datetime) -> str:
    st = c.station
    if st.hours is None or not st.hours.informative:
        if st.motorway:
            return "area autostradale: H24 presunto"
        return "non comunicati al MIMIT"
    giorno, presunto = st.hours.for_day(quando.date())
    testo = giorno.describe() if giorno else "non comunicato"
    return testo + (" (festivo: presunti)" if presunto else "")


def _prezzo(c: Candidate) -> tuple[float | None, str, str]:
    p = c.station.best_price()
    if p is None:
        return None, "", ""
    quando = p.updated.strftime("%d/%m") if p.updated else ""
    return p.value, ("self" if p.self_service else "servito"), quando


def _tacche_orarie(result: TripResult, piano: Plan | None, ritardo: int) -> list[list]:
    """Dove si è a ogni ora piena (con quel ritardo): [lat, lon, "10:00", a sinistra?].

    Vicino a una sosta del piano l'etichetta va dall'altra parte, così il
    marcatore grande della sosta non la copre.
    """
    route = result.route
    partenza = result.departure
    giorno0 = partenza.replace(hour=0, minute=0, second=0, microsecond=0)
    minuti_sosta = result.prefs.stop_minutes
    tempi = []
    for km, minuti in zip(route.cum_km, route.cum_min):
        t = partenza + timedelta(minutes=minuti + delay_before_km(piano, km, minuti_sosta) + ritardo)
        tempi.append(_minuti_del_giorno(t, giorno0))
    fuori = []
    prima_ora = tempi[0] // 60 + 1
    ultima_ora = tempi[-1] // 60
    i = 1
    for ora in range(prima_ora, ultima_ora + 1):
        bersaglio = ora * 60
        while i < len(tempi) and tempi[i] < bersaglio:
            i += 1
        if i >= len(tempi):
            break
        a, b = tempi[i - 1], tempi[i]
        f = 0.0 if b == a else (bersaglio - a) / (b - a)
        (la0, lo0), (la1, lo1) = route.points[i - 1], route.points[i]
        punto = (la0 + f * (la1 - la0), lo0 + f * (lo1 - lo0))
        vicino_sosta = piano is not None and any(
            haversine_km(punto, (s.candidate.station.lat, s.candidate.station.lon)) < 4.0
            for s in piano.stops)
        fuori.append([round(punto[0], 5), round(punto[1], 5), f"{ora % 24:02d}:00",
                      1 if vicino_sosta else 0])
    return fuori


def map_data(result: TripResult, plan_index: int | None = 0) -> dict:
    """Tutto quello che serve alla pagina della mappa, in forma di dizionario JSON."""
    route = result.route
    prefs = result.prefs
    fuel = result.vehicle.fuel
    piano = (result.plans[plan_index]
             if result.plans and plan_index is not None and plan_index < len(result.plans) else None)
    partenza = result.departure
    giorno0 = partenza.replace(hour=0, minute=0, second=0, microsecond=0)

    ruoli: dict[int, str] = {}
    if piano is not None:
        for i, s in enumerate(piano.stops):
            ruoli[s.candidate.station.id] = str(i + 1)
        for (ip, _), riserve in result.backups.items():
            if ip == plan_index:
                for c, _ in riserve:
                    ruoli.setdefault(c.station.id, "R")

    utili = [c for c in result.candidates
             if c.price and (c.detour_km <= prefs.max_detour_km or c.station.id in ruoli)]
    stazioni = []
    for c in sorted(utili, key=lambda c: c.route_km):
        eta0 = partenza + timedelta(minutes=route.minutes_at(c.route_km)
                                    + delay_before_km(piano, c.route_km, prefs.stop_minutes)
                                    + c.detour_min / 2.0)
        stati = []
        for r in RITARDI_MIN:
            a = station_availability(c.station, eta0 + timedelta(minutes=r), fuel, prefs,
                                     margin_min=0)
            stati.append([LIVELLI.index(a.level), a.label, a.closes_in])
        prezzo, modo, aggiornato = _prezzo(c)
        st = c.station
        stazioni.append({
            "la": round(st.lat, 6), "lo": round(st.lon, 6),
            "n": st.title, "b": st.brand, "pl": st.place, "ad": st.address,
            "k": 1 if st.motorway else 0,
            "pr": prezzo, "pm": modo, "pu": aggiornato,
            "km": round(c.route_km), "dk": round(c.detour_km, 1), "dm": round(c.detour_min),
            "e": _minuti_del_giorno(eta0, giorno0),
            "g": GIORNI[eta0.weekday()],
            "h": _orari_del_giorno(c, eta0),
            "fo": "scheda MIMIT" if st.details_loaded else "solo anagrafica (orari non letti)",
            "s": stati,
            "r": ruoli.get(st.id, ""),
            "url": maps_link(st.lat, st.lon),
        })

    arrivi = []
    for r in RITARDI_MIN:
        extra = piano.extra_minutes if piano else 0.0
        arrivo = partenza + timedelta(minutes=route.duration_min + extra + r)
        arrivi.append(_minuti_del_giorno(arrivo, giorno0))

    presidio = fuel == "GPL" and not prefs.trust_self_lpg
    return {
        "titolo": route.name,
        "presidio": presidio,
        "carburante": fuel,
        "ritardi": list(RITARDI_MIN),
        "partenza": _minuti_del_giorno(partenza, giorno0),
        "arrivi": arrivi,
        "luoghi": [{"la": p.lat, "lo": p.lon, "n": p.short} for p in route.places],
        "percorso": _semplifica(route.points, PASSO_PERCORSO_KM),
        "tacche": [_tacche_orarie(result, piano, r) for r in RITARDI_MIN],
        "st": stazioni,
        "cartellino": CARTELLINO_MAX_MIN,
        "piano": piano.label if piano else "",
    }


def build_map_html(result: TripResult, plan_index: int | None = 0) -> str:
    """La pagina HTML completa della mappa (autonoma)."""
    dati = map_data(result, plan_index)
    payload = json.dumps(dati, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    titolo = html.escape(f"Pieno in Viaggio · {dati['titolo']}")
    return (_PAGINA.replace("__TITOLO__", titolo)
            .replace("__DATI__", payload))


_PAGINA = r"""<!DOCTYPE html>
<html lang="it">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITOLO__</title>
<meta name="claude:search" content="Mappa interattiva di un viaggio in auto con i distributori di carburante lungo il percorso, colorati secondo la probabilità di trovarli aperti e con il personale all'ora del passaggio. Un cursore simula un ritardo e ricolora i distributori; le soste del piano sono numerate. Ricorda una mappa stradale con i punti di rifornimento.">
<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css">
<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
<style>
.pv-root{
  color-scheme: light;
  --surface:#ffffff; --ink:#191919; --ink2:#666666; --grid:#e7e7e7;
  --good:#0aac23; --warning:#fbb315; --serious:#f18a59; --critical:#dc3c3d;
  --route:#257de0;
}
html,body{height:100%;margin:0}
body.pv-root{display:flex;flex-direction:column;background:var(--surface);color:var(--ink);
  font:14px/1.35 system-ui,-apple-system,"Segoe UI",sans-serif}
.pv-bar{display:flex;flex-wrap:wrap;align-items:center;gap:6px 18px;padding:8px 12px;
  border-bottom:1px solid var(--grid)}
.pv-slider{display:flex;align-items:center;gap:8px}
.pv-slider label{font-weight:600;white-space:nowrap}
.pv-slider input{width:170px;accent-color:var(--ink)}
.pv-val{font-weight:600;font-variant-numeric:tabular-nums;min-width:62px}
.pv-arrivo{color:var(--ink2);white-space:nowrap}
.pv-counts{display:flex;flex-wrap:wrap;gap:4px 12px;color:var(--ink2)}
.pv-chip{display:inline-flex;align-items:center;gap:5px;white-space:nowrap}
.pv-chip b{color:var(--ink);font-variant-numeric:tabular-nums}
#map{flex:1;min-height:320px}
#map .leaflet-tile-pane{filter:grayscale(1) contrast(.85) brightness(1.08)}
#map.pv-nofondo{background:#f4f3ee}
.pv-paese{background:none;border:none}
.pv-paese span{display:inline-block;transform:translate(calc(-100% - 16px),-50%);white-space:nowrap;color:#4a4a4a;
  font:600 11px/1 system-ui,-apple-system,"Segoe UI",sans-serif;
  text-shadow:0 0 2px #fff,0 0 2px #fff,0 0 3px #fff}
.pv-paese.pv-dx span{transform:translate(16px,-50%)}
.pv-legend .pv-nota{color:var(--ink)}
.pv-legend{display:flex;flex-wrap:wrap;gap:4px 16px;padding:6px 12px;color:var(--ink2);
  font-size:12px;border-top:1px solid var(--grid)}
.pv-legend span{display:inline-flex;align-items:center;gap:5px}
/* marcatori: colore = stato, simbolo = stato, forma = tipo */
.pv-icon{background:none;border:none}
.pv-m{position:relative;box-sizing:border-box;width:20px;height:20px;margin:3px;border:2px solid #fff;
  box-shadow:0 0 0 1px rgba(11,11,11,.30);display:flex;align-items:center;justify-content:center;
  font:700 11px/1 system-ui,-apple-system,"Segoe UI",sans-serif;color:#fff}
.pv-c{border-radius:50%}
.pv-q{border-radius:5px}
.pv-L0{background:var(--good)}
.pv-L1{background:var(--warning);color:#0b0b0b}
.pv-L2{background:var(--serious)}
.pv-L3{background:var(--critical)}
.pv-stop .pv-m{width:30px;height:30px;margin:2px;font-size:14px;box-shadow:0 0 0 2px var(--ink)}
.pv-res .pv-m{box-shadow:0 0 0 2px var(--ink)}
.pv-res .pv-m::after{content:"R";position:absolute;left:19px;top:-3px;background:var(--ink);color:#fff;
  font:700 9px/13px system-ui,sans-serif;border-radius:7px;padding:0 4px}
.pv-badge{position:absolute;left:25px;top:4px;background:#fff;color:var(--ink);border-radius:9px;
  padding:0 6px;font:600 11px/17px system-ui,-apple-system,"Segoe UI",sans-serif;white-space:nowrap;
  box-shadow:0 0 0 1px rgba(11,11,11,.22)}
.pv-stop .pv-badge{left:35px;top:8px}
.pv-zlo .pv-icon:not(.pv-stop):not(.pv-res) .pv-m{width:12px;height:12px;margin:7px;font-size:0;
  border-width:1.5px}
.pv-zlo .pv-icon:not(.pv-stop):not(.pv-res) .pv-badge{display:none}
.pv-tick{background:none;border:none}
.pv-tick span{display:inline-block;background:var(--ink);color:#fff;border-radius:4px;padding:1px 5px;
  font:600 11px/15px system-ui,-apple-system,"Segoe UI",sans-serif;font-variant-numeric:tabular-nums;
  box-shadow:0 0 0 2px #fff}
.pv-pop{font:13px/1.4 system-ui,-apple-system,"Segoe UI",sans-serif;color:var(--ink);min-width:220px}
.pv-pop .t{font-weight:700;font-size:14px}
.pv-pop .s{color:var(--ink2)}
.pv-pop .p{margin-top:4px}
.pv-pop .p b{font-size:15px}
.pv-pop .stato{margin:6px 0 2px;padding:5px 7px;border-radius:6px;background:#f4f4f4}
.pv-pop .stato b{display:inline-block;width:16px;height:16px;border-radius:50%;color:#fff;
  text-align:center;line-height:16px;font-size:11px;margin-right:6px}
.pv-pop a{display:inline-block;margin-top:6px;font-weight:600}
.leaflet-tooltip.pv-tip{font:12px/1.35 system-ui,-apple-system,"Segoe UI",sans-serif;color:var(--ink)}
</style>
</head>
<body class="pv-root">
<div class="pv-bar">
  <div class="pv-slider">
    <label for="rit">Se ritardi di</label>
    <input id="rit" type="range" min="0" max="6" step="1" value="0"
      aria-describedby="rit-val">
    <span class="pv-val" id="rit-val">+0 min</span>
  </div>
  <span class="pv-arrivo" id="arrivo"></span>
  <div class="pv-counts" id="conti" aria-live="polite"></div>
</div>
<div id="map" role="application" aria-label="Mappa del percorso con i distributori"></div>
<div class="pv-legend" id="legenda"></div>
<script>
(function(){
  var D = __DATI__;
  var COLORI = ["#0aac23", "#fbb315", "#f18a59", "#dc3c3d"];
  var INCHIOSTRO = ["#fff", "#0b0b0b", "#fff", "#fff"];
  var SIMBOLI = ["✓", "?", "!", "✕"];
  var NOMI = D.presidio
    ? ["personale dichiarato", "di solito c'è personale", "a rischio", "senza personale"]
    : ["aperto (dichiarato)", "di solito aperto", "a rischio", "chiuso"];
  var cur = 0;

  function hhmm(m){
    var g = Math.floor(m / 1440), r = ((m % 1440) + 1440) % 1440;
    var s = String(Math.floor(r / 60)).padStart(2, "0") + ":" + String(r % 60).padStart(2, "0");
    return g > 0 ? s + " (+" + g + "g)" : s;
  }
  function euro(v){ return v == null ? "—" : v.toFixed(3).replace(".", ","); }
  function el(tag, cls, testo){
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (testo != null) e.textContent = testo;
    return e;
  }

  // La mappa sta dentro una pagina che scorre: la rotellina zooma solo dopo un
  // clic sulla mappa, e sul telefono un dito fa scorrere la pagina (la mappa si
  // sposta e si ingrandisce con due dita).
  var map = L.map("map", {zoomControl: true, zoomSnap: 0.5, scrollWheelZoom: false,
    dragging: !L.Browser.mobile, tapHold: false});
  window.pvMappa = map;      // per le prove dal browser
  map.on("click", function(){ map.scrollWheelZoom.enable(); });
  map.getContainer().addEventListener("mouseleave", function(){ map.scrollWheelZoom.disable(); });
  // Fondo OpenStreetMap, spento in grigio dal CSS: i colori di stato devono
  // essere le uniche cose accese sulla mappa.
  var fondo = L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19,
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> · prezzi e orari: MIMIT (IODL 2.0)'
  }).addTo(map);
  // Senza fondo (pagina che non può caricare immagini da altri siti, o telefono
  // senza rete) restano percorso e distributori, e compaiono i nomi dei paesi.
  var caricate = 0, errori = 0, senzaFondo = false;
  fondo.on("tileload", function(){ caricate++; });
  fondo.on("tileerror", function(){
    errori++;
    if (!senzaFondo && caricate === 0 && errori >= 2) mostraPaesi();
  });
  function mostraPaesi(){
    senzaFondo = true;
    map.getContainer().classList.add("pv-nofondo");
    map.createPane("paesi").style.zIndex = 450;      // sopra il percorso, sotto i distributori
    var presi = [], ultimoKm = -1e9, etichette = [];
    D.st.forEach(function(s){
      var nome = (s.pl || "").replace(/\s*\([^)]*\)\s*$/, "");
      if (!nome || presi.indexOf(nome) >= 0 || s.km - ultimoKm < 25) return;
      var vicino = D.luoghi.some(function(p){ return map.distance([p.la, p.lo], [s.la, s.lo]) < 20000; });
      if (vicino) return;
      presi.push(nome); ultimoKm = s.km;
      var sp = el("span", null, nome);
      etichette.push({sp: sp, m: L.marker([s.la, s.lo], {pane: "paesi", interactive: false, keyboard: false,
        icon: L.divIcon({className: "pv-paese", html: sp, iconSize: [0, 0]})}).addTo(map)});
    });
    // Il nome va a sinistra del punto (a destra ci sono gli orari), se c'è posto.
    function lati(){
      etichette.forEach(function(e){
        var x = map.latLngToContainerPoint(e.m.getLatLng()).x;
        e.sp.parentNode.classList.toggle("pv-dx", x - 16 - e.sp.offsetWidth < 4);
      });
    }
    map.on("zoomend moveend resize", lati);
    lati();
    var leg = document.getElementById("legenda");
    leg.insertBefore(el("span", "pv-nota",
      "Fondo cartografico non disponibile qui: restano percorso, paesi e distributori."), leg.firstChild);
  }
  var linea = L.polyline(D.percorso, {color: "#257de0", weight: 4, opacity: 0.85}).addTo(map);
  // Dentro un riquadro (l'app) la mappa nasce spesso a dimensione zero: si
  // inquadra il percorso ogni volta che il riquadro cambia misura, finché chi
  // guarda non ha toccato la mappa (poi si rispetta il suo zoom).
  var toccata = false;
  ["mousedown", "touchstart", "wheel", "keydown"].forEach(function(ev){
    map.getContainer().addEventListener(ev, function(){ toccata = true; }, {passive: true});
  });
  function inquadra(){
    map.invalidateSize();
    if (!toccata) map.fitBounds(linea.getBounds(), {padding: [24, 24]});
  }
  inquadra();
  if (window.ResizeObserver) new ResizeObserver(inquadra).observe(document.getElementById("map"));
  window.addEventListener("load", inquadra);

  // Partenza e arrivo, con l'ora (l'arrivo si sposta col ritardo).
  var luoghi = D.luoghi.map(function(p, i){
    var m = L.circleMarker([p.la, p.lo], {radius: 6, color: "#fff", weight: 2,
      fillColor: "#191919", fillOpacity: 1}).addTo(map);
    m.bindTooltip("", {permanent: true, direction: i === 0 ? "left" : "right",
      className: "pv-tip", offset: [i === 0 ? -8 : 8, 0]});
    return m;
  });

  function icona(s){
    var st = s.s[cur], liv = st[0];
    var sosta = s.r && s.r !== "R";
    var cls = "pv-icon" + (sosta ? " pv-stop" : (s.r === "R" ? " pv-res" : ""));
    var simbolo = sosta ? s.r : SIMBOLI[liv];
    var cartellino = "";
    if (liv <= 1 && st[2] != null && st[2] <= D.cartellino) {
      cartellino = '<span class="pv-badge">⏱ ' + st[2] + "′</span>";
    }
    var lato = sosta ? 34 : 26;
    return L.divIcon({
      className: cls,
      html: '<div class="pv-m ' + (s.k ? "pv-q" : "pv-c") + " pv-L" + liv + '">' + simbolo + "</div>" + cartellino,
      iconSize: [lato, lato], iconAnchor: [lato / 2, lato / 2], tooltipAnchor: [0, -lato / 2]
    });
  }

  function passaggio(s){ return s.e + D.ritardi[cur]; }

  function suggerimento(s){
    var st = s.s[cur], box = el("div");
    box.appendChild(el("div", null, s.n));
    var r = el("div");
    r.appendChild(el("b", null, euro(s.pr) + " €"));
    r.appendChild(document.createTextNode(" · passi alle " + hhmm(passaggio(s))));
    box.appendChild(r);
    box.appendChild(el("div", null, SIMBOLI[st[0]] + " " + st[1]));
    return box;
  }

  function scheda(s){
    var st = s.s[cur], box = el("div", "pv-pop");
    var ruolo = s.r === "R" ? "Riserva · " : (s.r ? "Sosta " + s.r + " del piano · " : "");
    box.appendChild(el("div", "t", s.n));
    box.appendChild(el("div", "s", ruolo + (s.k ? "area di servizio autostradale" : "fuori autostrada") + " · " + s.pl));
    if (s.ad) box.appendChild(el("div", "s", s.ad));
    var p = el("div", "p");
    p.appendChild(el("b", null, euro(s.pr) + " €"));
    p.appendChild(document.createTextNode(" " + D.carburante + (s.pm ? " " + s.pm : "") + (s.pu ? " · prezzo del " + s.pu : "")));
    box.appendChild(p);
    box.appendChild(el("div", null, "km " + s.km + " del percorso · deviazione " +
      String(s.dk).replace(".", ",") + " km (" + s.dm + " min)"));
    var rit = D.ritardi[cur];
    box.appendChild(el("div", null, "Passi alle " + hhmm(passaggio(s)) + (rit ? " (con " + rit + " min di ritardo)" : "")));
    var stato = el("div", "stato");
    var b = el("b", null, SIMBOLI[st[0]]);
    b.style.background = COLORI[st[0]]; b.style.color = INCHIOSTRO[st[0]];
    stato.appendChild(b);
    stato.appendChild(document.createTextNode(st[1]));
    box.appendChild(stato);
    box.appendChild(el("div", "s", (D.presidio ? "Orario con personale, " : "Orario, ") + s.g + ": " + s.h));
    box.appendChild(el("div", "s", "Fonte: " + s.fo));
    var a = el("a", null, "Apri in Google Maps");
    a.href = s.url; a.target = "_blank"; a.rel = "noopener";
    box.appendChild(a);
    return box;
  }

  var marcatori = D.st.map(function(s){
    var sosta = s.r && s.r !== "R";
    var m = L.marker([s.la, s.lo], {icon: icona(s), keyboard: true, title: s.n,
      zIndexOffset: sosta ? 1000 : (s.r === "R" ? 500 : 0), riseOnHover: true});
    m.bindTooltip(function(){ return suggerimento(s); }, {className: "pv-tip", direction: "top"});
    m.bindPopup(function(){ return scheda(s); }, {maxWidth: 300});
    m.addTo(map);
    return m;
  });

  var tacche = L.layerGroup().addTo(map);

  function aggiorna(){
    var rit = D.ritardi[cur];
    document.getElementById("rit-val").textContent = "+" + rit + " min";
    marcatori.forEach(function(m, i){
      var s = D.st[i];
      m.setIcon(icona(s));
      if (m.isPopupOpen()) m.setPopupContent(scheda(s));
    });
    tacche.clearLayers();
    D.tacche[cur].forEach(function(t){
      L.marker([t[0], t[1]], {interactive: false, keyboard: false,
        icon: L.divIcon({className: "pv-tick", html: "<span>" + t[2] + "</span>",
          iconSize: [44, 18], iconAnchor: t[3] ? [50, 9] : [-6, 9]})}).addTo(tacche);
      L.circleMarker([t[0], t[1]], {radius: 3, color: "#fff", weight: 2, fillColor: "#191919",
        fillOpacity: 1, interactive: false}).addTo(tacche);
    });
    var conti = [0, 0, 0, 0];
    D.st.forEach(function(s){ conti[s.s[cur][0]] += 1; });
    var box = document.getElementById("conti");
    box.textContent = "";
    conti.forEach(function(n, liv){
      var chip = el("span", "pv-chip");
      var dot = el("span", "pv-m pv-c pv-L" + liv, SIMBOLI[liv]);
      dot.style.width = "18px"; dot.style.height = "18px"; dot.style.margin = "0"; dot.style.fontSize = "10px";
      chip.appendChild(dot);
      chip.appendChild(el("b", null, String(n)));
      chip.appendChild(document.createTextNode(" " + NOMI[liv]));
      box.appendChild(chip);
    });
    if (luoghi.length) {
      luoghi[0].setTooltipContent(D.luoghi[0].n + " · parti alle " + hhmm(D.partenza));
      var ultimo = luoghi.length - 1;
      luoghi[ultimo].setTooltipContent(D.luoghi[ultimo].n + " · arrivi alle " + hhmm(D.arrivi[cur]));
    }
    document.getElementById("arrivo").textContent =
      (D.piano ? "Piano «" + D.piano + "» · " : "") + "arrivo alle " + hhmm(D.arrivi[cur]);
  }

  function zoom(){
    document.body.classList.toggle("pv-zlo", map.getZoom() < 10);
  }
  map.on("zoomend", zoom);
  zoom();

  document.getElementById("rit").addEventListener("input", function(e){
    cur = Number(e.target.value);
    aggiorna();
  });

  // Legenda: simboli e forme (i colori stanno nei conteggi qui sopra).
  var leg = document.getElementById("legenda");
  [["■", "area autostradale"], ["●", "fuori autostrada"],
   ["①", "sosta del piano"], ["R", "riserva"],
   ["⏱", D.presidio ? "minuti prima che vada via il personale" : "minuti prima della chiusura"],
   ["▬", "orari di passaggio lungo il percorso"],
   [L.Browser.mobile ? "✌" : "🖱", L.Browser.mobile ? "la mappa si sposta con due dita"
                                                     : "clic sulla mappa per zoomare con la rotellina"]].forEach(function(v){
    var sp = el("span");
    sp.appendChild(el("b", null, v[0]));
    sp.appendChild(document.createTextNode(v[1]));
    leg.appendChild(sp);
  });

  aggiorna();
})();
</script>
</body>
</html>
"""
