"""Il grafico dell'autonomia a gas lungo il percorso.

Una sola serie (i km di gas che restano), quindi niente legenda: lo dice il
titolo. La riserva è una linea tratteggiata perché è una **soglia**, non una
griglia; le soste sono gli scalini, con l'etichetta solo su di loro (mai un
numero su ogni punto). Un mirino segue il puntatore e si aggancia al
chilometro più vicino; le frecce della tastiera fanno lo stesso.

La tabella equivalente è quella delle soste, nella pagina: il grafico non è
l'unico modo per leggere un numero.
"""
from __future__ import annotations

import html
import json
from datetime import timedelta

from .models import Plan
from .trip import TripResult

L_VIEW, A_VIEW = 760, 250
M_SX, M_DX, M_SU, M_GIU = 46, 24, 30, 40
SERIE = "#257de0"
BENZINA = "#f18a59"


def _passo_tacche(massimo: float, desiderate: int = 5) -> int:
    for passo in (10, 20, 25, 50, 100, 200, 250, 500, 1000):
        if massimo / passo <= desiderate:
            return passo
    return 1000


def _autonomia_a(profilo: list[tuple[float, float]], km: float) -> float:
    """Autonomia al chilometro ``km`` (prima del rifornimento, se c'è una sosta lì)."""
    for (k0, a0), (k1, a1) in zip(profilo, profilo[1:]):
        if k0 <= km <= k1 and k1 > k0:
            return a0 + (a1 - a0) * (km - k0) / (k1 - k0)
    return profilo[-1][1] if km >= profilo[-1][0] else profilo[0][1]


def range_profile_html(result: TripResult, plan: Plan) -> str:
    """Pagina HTML (SVG + poco JavaScript) con il profilo dell'autonomia del piano."""
    route = result.route
    L = route.distance_km
    U = result.vehicle.range_km
    riserva = result.prefs.reserve_km
    pw, ph = L_VIEW - M_SX - M_DX, A_VIEW - M_SU - M_GIU

    def x(km: float) -> float:
        return M_SX + pw * km / L

    def y(a: float) -> float:
        return M_SU + ph * (1 - a / U)

    parti = []
    # griglia orizzontale e tacche dell'asse y
    py = _passo_tacche(U)
    for v in range(0, int(U) + 1, py):
        parti.append(f'<line x1="{M_SX}" x2="{M_SX + pw}" y1="{y(v):.1f}" y2="{y(v):.1f}" '
                     f'stroke="{"#c2c2c2" if v == 0 else "#e7e7e7"}" stroke-width="1"/>')
        parti.append(f'<text x="{M_SX - 6}" y="{y(v) + 4:.1f}" class="tick" text-anchor="end">{v}</text>')
    # tacche dell'asse x
    px = _passo_tacche(L, 8)
    for v in range(0, int(L) + 1, px):
        parti.append(f'<text x="{x(v):.1f}" y="{M_SU + ph + 16}" class="tick" text-anchor="middle">{v}</text>')
    parti.append(f'<text x="{M_SX + pw}" y="{M_SU + ph + 32}" class="ax" text-anchor="end">km dalla partenza</text>')
    if route.places:
        parti.append(f'<text x="{M_SX}" y="{M_SU + ph + 32}" class="ax" text-anchor="start">'
                     f'{html.escape(route.places[0].short)} → {html.escape(route.places[-1].short)}</text>')
    parti.append(f'<text x="2" y="{M_SU - 14}" class="ax" text-anchor="start">km di gas</text>')

    # soglia della riserva
    if riserva > 0:
        parti.append(f'<line x1="{M_SX}" x2="{M_SX + pw}" y1="{y(riserva):.1f}" y2="{y(riserva):.1f}" '
                     f'stroke="#666" stroke-width="1" stroke-dasharray="4 4"/>')
        parti.append(f'<text x="{M_SX + pw}" y="{y(riserva) - 5:.1f}" class="ax" text-anchor="end">'
                     f'riserva {riserva:.0f} km</text>')

    prof = plan.profile
    linea = " ".join(f"{x(k):.1f},{y(a):.1f}" for k, a in prof)
    area = f"{x(prof[0][0]):.1f},{y(0):.1f} {linea} {x(prof[-1][0]):.1f},{y(0):.1f}"
    parti.append(f'<polygon points="{area}" fill="{SERIE}" fill-opacity="0.10" stroke="none"/>')
    parti.append(f'<polyline points="{linea}" fill="none" stroke="{SERIE}" stroke-width="2" '
                 f'stroke-linejoin="round" stroke-linecap="round"/>')
    # tratti a benzina: il gas è a zero fra due punti consecutivi
    for (k0, a0), (k1, a1) in zip(prof, prof[1:]):
        if a0 <= 0.01 and a1 <= 0.01 and k1 - k0 > 0.3:
            parti.append(f'<line x1="{x(k0):.1f}" x2="{x(k1):.1f}" y1="{y(0):.1f}" y2="{y(0):.1f}" '
                         f'stroke="{BENZINA}" stroke-width="3" stroke-linecap="round"/>')
            parti.append(f'<text x="{(x(k0) + x(k1)) / 2:.1f}" y="{y(0) - 6:.1f}" class="ax" '
                         f'text-anchor="middle">a benzina</text>')

    # soste: marcatore e due righe di etichetta, a sinistra dello scalino (lì
    # la linea è in basso: si arriva alla sosta col serbatoio quasi vuoto)
    for i, s in enumerate(plan.stops):
        cx, cy = x(s.candidate.route_km), y(s.depart_km_left)
        parti.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="5" fill="{SERIE}" stroke="#fff" stroke-width="2"/>')
        a_sinistra = cx - M_SX > 140
        ancora = "end" if a_sinistra else "start"
        dx = -10 if a_sinistra else 10
        nome = html.escape(f"{i + 1}. {s.candidate.station.place}")
        dettaglio = html.escape(f"{s.eta:%H:%M} · +{s.units:.1f} {result.vehicle.unit}".replace(".", ","))
        ty = min(cy + 4, M_SU + ph - 18)
        parti.append(f'<text x="{cx + dx:.1f}" y="{ty:.1f}" class="lab" text-anchor="{ancora}">{nome}</text>')
        parti.append(f'<text x="{cx + dx:.1f}" y="{ty + 14:.1f}" class="ax" text-anchor="{ancora}">{dettaglio}</text>')

    # campioni per il mirino: un punto per chilometro
    partenza = result.departure
    soste = [(s.candidate.route_km, result.prefs.stop_minutes + s.candidate.detour_min, s)
             for s in plan.stops]
    campioni = []
    km = 0.0
    while km <= L + 1e-6:
        ritardo = sum(m for k, m, _ in soste if k < km - 1e-6)
        quando = partenza + timedelta(minutes=route.minutes_at(km) + ritardo)
        testo = f"{_autonomia_a(prof, km):.0f} km di gas"
        sosta = next((s for k, _, s in soste if abs(k - km) < 0.5), None)
        if sosta is not None:
            testo = f"{sosta.arrival_km_left:.0f} → {sosta.depart_km_left:.0f} km di gas (sosta)"
        campioni.append([round(x(km), 1), testo, f"km {km:.0f} · {quando:%H:%M}"])
        km += 1.0

    svg = (f'<svg viewBox="0 0 {L_VIEW} {A_VIEW}" role="img" tabindex="0" '
           f'aria-label="Autonomia a gas lungo il percorso, piano {html.escape(plan.label)}">'
           + "".join(parti)
           + f'<line id="mirino" x1="0" x2="0" y1="{M_SU}" y2="{M_SU + ph}" stroke="#191919" '
             f'stroke-width="1" visibility="hidden"/>'
           + f'<rect id="presa" x="{M_SX}" y="{M_SU}" width="{pw}" height="{ph}" fill="transparent"/>'
           + "</svg>")
    dati = json.dumps(campioni, ensure_ascii=False).replace("</", "<\\/")
    return _PAGINA.replace("__SVG__", svg).replace("__DATI__", dati)


_PAGINA = r"""<!DOCTYPE html>
<html lang="it"><head><meta charset="utf-8">
<style>
body{margin:0;font-family:system-ui,-apple-system,"Segoe UI",sans-serif;color:#191919;background:#fff}
.box{position:relative;max-width:900px}
svg{width:100%;height:auto;display:block;outline:none}
svg:focus-visible{box-shadow:0 0 0 2px #257de0;border-radius:4px}
.tick{font-size:11px;fill:#666;font-variant-numeric:tabular-nums}
.ax{font-size:11px;fill:#666}
.lab{font-size:12px;fill:#191919;font-weight:600}
#tip{position:absolute;pointer-events:none;background:#fff;border-radius:6px;padding:5px 8px;
  box-shadow:0 1px 4px rgba(11,11,11,.18),0 0 0 1px rgba(11,11,11,.10);font-size:12px;
  white-space:nowrap;display:none}
#tip b{font-size:13px}
#tip span{color:#666}
</style></head><body>
<div class="box">__SVG__<div id="tip"></div></div>
<script>
(function(){
  var C = __DATI__;
  var svg = document.querySelector("svg"), presa = document.getElementById("presa");
  var mirino = document.getElementById("mirino"), tip = document.getElementById("tip");
  var cur = -1;
  function mostra(i){
    if (i < 0 || i >= C.length) return;
    cur = i;
    var c = C[i];
    mirino.setAttribute("x1", c[0]); mirino.setAttribute("x2", c[0]);
    mirino.setAttribute("visibility", "visible");
    tip.textContent = "";
    var b = document.createElement("b"); b.textContent = c[1]; tip.appendChild(b);
    tip.appendChild(document.createElement("br"));
    var s = document.createElement("span"); s.textContent = c[2]; tip.appendChild(s);
    tip.style.display = "block";
    var scala = svg.getBoundingClientRect().width / svg.viewBox.baseVal.width;
    var px = c[0] * scala, w = tip.offsetWidth;
    tip.style.left = Math.max(0, Math.min(px + 10, svg.getBoundingClientRect().width - w)) + "px";
    tip.style.top = "6px";
  }
  function nascondi(){ mirino.setAttribute("visibility", "hidden"); tip.style.display = "none"; }
  function vicino(evt){
    var pt = svg.createSVGPoint(); pt.x = evt.clientX; pt.y = evt.clientY;
    var p = pt.matrixTransform(svg.getScreenCTM().inverse());
    var best = 0, d = Infinity;
    for (var i = 0; i < C.length; i++) { var dd = Math.abs(C[i][0] - p.x); if (dd < d) { d = dd; best = i; } }
    return best;
  }
  presa.addEventListener("pointermove", function(e){ mostra(vicino(e)); });
  presa.addEventListener("pointerleave", nascondi);
  svg.addEventListener("keydown", function(e){
    if (e.key === "ArrowRight") { mostra(Math.min(C.length - 1, (cur < 0 ? 0 : cur) + 5)); e.preventDefault(); }
    if (e.key === "ArrowLeft") { mostra(Math.max(0, (cur < 0 ? 0 : cur) - 5)); e.preventDefault(); }
    if (e.key === "Escape") nascondi();
  });
  svg.addEventListener("blur", nascondi);
})();
</script></body></html>
"""
