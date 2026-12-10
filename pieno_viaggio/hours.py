"""Orari di apertura: quelli dichiarati al MIMIT, e cosa fare quando mancano.

Il problema vero del GPL non è il prezzo, è trovarlo **aperto**: si eroga quasi
solo servito (in Italia 155 impianti GPL self contro ~4.500 serviti, misura MIMIT
di luglio 2026), quindi a pranzo, la sera e la domenica pomeriggio la pompa c'è
ma nessuno la accende.

Da dove vengono gli orari, in ordine di fiducia:

1. **dichiarati dal gestore al MIMIT** (``orariapertura`` nella scheda
   dell'impianto). Sono ufficiali ma parziali: sui 114 distributori GPL lungo
   Napoli–Gubbio (misura del 2026-12-10) un terzo non ha orari, e quasi metà dei
   restanti li ha "non comunicati". Solo uno su quattro ha orari veri.
2. **regole sicure**: le aree di servizio autostradali sono H24 (le coppie che
   dichiarano qualcosa dichiarano tutte H24), e così chi ha "24 ore" nel nome.
3. **gli orari tipici** di un distributore servito, come *probabilità* e non
   come certezza: alle 10 di un martedì è quasi sempre aperto, alle 13:30 è una
   moneta lanciata, la domenica alle 16 quasi mai.

OpenStreetMap è stato valutato e scartato per ora: sugli stessi 114 impianti ne
copre 2 (2026-12-10), e il suo server Overpass rifiuta spesso per carico.

**Per il GPL conta solo l'orario con il personale.** Il self-service GPL senza
presidio è ammesso dal DM 31/03/2014 a condizioni tecniche precise, ma nella
pratica quasi nessun impianto lo offre: chi va a GPL sa che senza benzinaio non
si fa. Quindi, quando il carburante va erogato servito (``attended_only``):

- un **H24 dichiarato fuori autostrada** vale di giorno, non di notte: di notte
  quegli impianti sono quasi sempre solo self (Star Oil Guidonia, San Liberato
  sulla SS675, IP "24 ore" di Balanzano: tutti H24 dichiarati);
- gli **intervalli dichiarati** (7–12:30 e 15:30–19) sono l'orario presidiato;
- le **aree autostradali** restano presidiate giorno e notte (presunto).

Per benzina e gasolio, o per chi ha il self del proprio carburante, fuori orario
resta di solito il self: la pompa è utilizzabile anche senza personale.

Il risultato è sempre una :class:`Availability` con una probabilità e una frase
onesta: "presidiato, chiude alle 19:30" è diverso da "di solito presidiato a
quest'ora".
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

GIORNI = ["lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica"]
GIORNI_BREVI = ["lun", "mar", "mer", "gio", "ven", "sab", "dom", "festivi"]
FESTIVI = 8   # l'ottavo "giorno" delle schede MIMIT

# Probabilità di trovare aperto, per categoria di informazione.
P_DICHIARATO_APERTO = 0.92       # gli orari MIMIT possono essere vecchi
P_IN_CHIUSURA = 0.55             # aperto, ma chiude a ridosso dell'arrivo
P_DICHIARATO_CHIUSO = 0.03
P_AUTOSTRADA = 0.95
P_NOME_24H = 0.80               # "24 ore" nel nome: indizio, non dichiarazione
P_H24_PRESIDIATO_MAX = 0.85      # H24 dichiarato: il personale di giorno c'è, ma non è scritto
P_SELF_FUORI_ORARIO = 0.70       # benzina/gasolio: fuori orario c'è quasi sempre il self
P_SELF_IGNOTO = 0.80
BONUS_H24_DI_GIORNO = 0.10       # un H24 dichiarato è un impianto che apre presto e chiude tardi
SOGLIA_CERTO = 0.90              # "certo" solo con orari dichiarati o in autostrada
GIORNATA_INTERA_MIN = 20 * 60    # un "continuato" di 20 ore o più è un H24 travestito
MARGINE_CHIUSURA_MIN = 15        # arrivare 10 minuti prima della chiusura è un rischio

_NOME_24H = re.compile(r"\b(24\s*(ORE|H)|H\s*24)\b", re.IGNORECASE)


# ---------------------------------------------------------------- festività
def easter(year: int) -> date:
    """La domenica di Pasqua (algoritmo gregoriano anonimo, Meeus/Jones/Butcher)."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    mese, giorno = divmod(h + l - 7 * m + 114, 31)
    return date(year, mese, giorno + 1)


def italian_holidays(year: int) -> set[date]:
    """Le festività nazionali italiane (senza i santi patroni, che sono locali)."""
    fisse = [(1, 1), (1, 6), (4, 25), (5, 1), (6, 2), (8, 15), (11, 1), (12, 8),
             (12, 25), (12, 26)]
    giorni = {date(year, m, g) for m, g in fisse}
    giorni.add(easter(year) + timedelta(days=1))   # lunedì dell'Angelo
    return giorni


def is_holiday(day: date) -> bool:
    return day in italian_holidays(day.year)


# ------------------------------------------------------------------- orari
@dataclass(frozen=True)
class DayHours:
    """Gli orari di un giorno. ``intervals`` in minuti dalla mezzanotte, [apre, chiude)."""
    kind: str                                   # "h24" | "chiuso" | "orari" | "nc"
    intervals: tuple[tuple[int, int], ...] = ()

    @property
    def whole_day(self) -> bool:
        """H24, o intervalli che coprono quasi tutta la giornata (00:00–24:00 e simili)."""
        if self.kind == "h24":
            return True
        return self.kind == "orari" and sum(b - a for a, b in self.intervals) >= GIORNATA_INTERA_MIN

    def describe(self) -> str:
        if self.kind == "h24":
            return "H24"
        if self.kind == "chiuso":
            return "chiuso"
        if self.kind == "nc":
            return "non comunicato"
        return ", ".join(f"{_hhmm(a)}–{_hhmm(b)}" for a, b in self.intervals)


@dataclass(frozen=True)
class WeeklyHours:
    """Orari settimanali: chiavi 1..7 = lunedì..domenica, 8 = festivi."""
    days: dict[int, DayHours] = field(default_factory=dict)
    source: str = "MIMIT"

    @property
    def informative(self) -> bool:
        """Vero se almeno un giorno dice qualcosa di utilizzabile."""
        return any(d.kind in ("h24", "chiuso", "orari") for d in self.days.values())

    def for_day(self, day: date) -> tuple[DayHours | None, bool]:
        """Gli orari che valgono in quel giorno, e se sono presunti.

        Nei festivi vale la riga 8 se dice qualcosa; altrimenti si usano gli
        orari della domenica, e lo si dichiara (presunto = True).
        """
        if is_holiday(day):
            festivo = self.days.get(FESTIVI)
            if festivo is not None and festivo.kind in ("h24", "chiuso", "orari"):
                return festivo, False
            return self.days.get(7), True
        return self.days.get(day.isoweekday()), False

    def describe_week(self) -> str:
        parti = []
        for g in range(1, 8):
            d = self.days.get(g)
            parti.append(f"{GIORNI_BREVI[g - 1]} {d.describe() if d else '—'}")
        return " · ".join(parti)


def _hhmm(minuti: int) -> str:
    """Minuti dalla mezzanotte in "HH:MM"; oltre le 24 si riparte (02:00 di notte)."""
    if minuti == 1440:
        return "24:00"
    minuti %= 1440
    return f"{minuti // 60:02d}:{minuti % 60:02d}"


def _minuti(testo: str | None) -> int | None:
    if not testo:
        return None
    m = re.fullmatch(r"\s*(\d{1,2})[:.](\d{2})(?::\d{2})?\s*", testo)
    if not m:
        return None
    h, mi = int(m.group(1)), int(m.group(2))
    if h > 24 or mi > 59:
        return None
    return h * 60 + mi


def _intervallo(apre: str | None, chiude: str | None) -> tuple[int, int] | None:
    a, c = _minuti(apre), _minuti(chiude)
    if a is None or c is None:
        return None
    if c <= a:          # "00:00" a fine giornata, o apertura oltre la mezzanotte
        c += 1440
    return (a, c)


def parse_mimit(orari: list[dict] | None) -> WeeklyHours | None:
    """Converte ``orariapertura`` della scheda MIMIT in :class:`WeeklyHours`.

    Le schede reali (verificate il 2026-12-10 su 85 impianti) hanno sempre
    ``flagSelf`` vero e ``flagServito`` falso nei giorni 1–7, quindi quei due
    campi non dicono nulla sulla modalità e qui non si usano. Il giorno 8 di
    solito non ha orari: per i festivi si ripiega sulla domenica.
    """
    if not orari:
        return None
    giorni: dict[int, DayHours] = {}
    for riga in orari:
        try:
            g = int(riga.get("giornoSettimanaId"))
        except (TypeError, ValueError):
            continue
        if not 1 <= g <= 8:
            continue
        if riga.get("flagH24"):
            giorni[g] = DayHours("h24")
        elif riga.get("flagChiusura"):
            giorni[g] = DayHours("chiuso")
        elif riga.get("flagNonComunicato"):
            giorni[g] = DayHours("nc")
        else:
            intervalli = []
            if riga.get("flagOrarioContinuato"):
                iv = _intervallo(riga.get("oraAperturaOrarioContinuato"),
                                 riga.get("oraChiusuraOrarioContinuato"))
                if iv:
                    intervalli.append(iv)
            else:
                for a, c in (("oraAperturaMattina", "oraChiusuraMattina"),
                             ("oraAperturaPomeriggio", "oraChiusuraPomeriggio")):
                    iv = _intervallo(riga.get(a), riga.get(c))
                    if iv:
                        intervalli.append(iv)
            giorni[g] = DayHours("orari", tuple(sorted(intervalli))) if intervalli else DayHours("nc")
    return WeeklyHours(giorni) if giorni else None


# ------------------------------------------------------------ disponibilità
@dataclass(frozen=True)
class Availability:
    """Quanto è probabile trovare la pompa aperta a un certo orario."""
    probability: float
    level: str          # "certo" | "probabile" | "incerto" | "chiuso"
    label: str          # frase breve per la tabella
    detail: str = ""    # gli orari del giorno, o la regola usata
    closes_in: int | None = None   # minuti alla fine dell'orario dichiarato (se aperto)
    opens_in: int | None = None    # minuti alla riapertura dichiarata (se chiuso)

    @property
    def icon(self) -> str:
        return {"certo": "🟢", "probabile": "🟡", "incerto": "🟠", "chiuso": "🔴"}[self.level]


def level_for(p: float) -> str:
    if p >= SOGLIA_CERTO:
        return "certo"
    if p >= 0.6:
        return "probabile"
    if p >= 0.2:
        return "incerto"
    return "chiuso"


def _aperto_alle(giorno: DayHours | None, ieri: DayHours | None, minuto: int):
    """(aperto?, minuto di chiusura o None) secondo gli intervalli dichiarati."""
    if giorno is not None and giorno.kind == "orari":
        for a, c in giorno.intervals:
            if a <= minuto < c:
                return True, c
    # un intervallo di ieri che scavalca la mezzanotte (es. 18:00–02:00)
    if ieri is not None and ieri.kind == "orari":
        for a, c in ieri.intervals:
            if c > 1440 and minuto + 1440 < c:
                return True, c - 1440
    return False, None


def _prossima_apertura(giorno: DayHours | None, minuto: int) -> int | None:
    if giorno is None or giorno.kind != "orari":
        return None
    dopo = [a for a, _ in giorno.intervals if a > minuto]
    return min(dopo) if dopo else None


def typical_open_probability(when: datetime) -> float:
    """Probabilità che un distributore **servito** con orari ignoti sia aperto.

    È una stima dichiarata, non una misura: ricalca l'orario più diffuso
    (7–12:30 e 15–19:30 nei feriali, sabato pomeriggio corto, domenica a turno
    solo la mattina). Serve a ordinare i rischi, non a promettere.
    """
    m = when.hour * 60 + when.minute
    festivo = when.isoweekday() == 7 or is_holiday(when.date())
    sabato = when.isoweekday() == 6 and not festivo

    def fascia(tabella):
        for fine, p in tabella:
            if m < fine:
                return p
        return tabella[-1][1]

    if festivo:
        return fascia([(6 * 60, 0.03), (7 * 60 + 30, 0.12), (8 * 60, 0.25),
                       (12 * 60 + 30, 0.40), (13 * 60, 0.20), (24 * 60, 0.10)])
    if sabato:
        return fascia([(6 * 60, 0.04), (7 * 60, 0.30), (12 * 60 + 30, 0.80),
                       (15 * 60 + 30, 0.35), (19 * 60, 0.55), (20 * 60, 0.25),
                       (24 * 60, 0.06)])
    return fascia([(6 * 60, 0.04), (7 * 60, 0.35), (12 * 60 + 30, 0.85),
                   (15 * 60, 0.45), (19 * 60, 0.85), (20 * 60, 0.45),
                   (21 * 60, 0.20), (24 * 60, 0.06)])


def availability(hours: WeeklyHours | None, when: datetime, *,
                 motorway: bool = False, name: str = "",
                 attended_only: bool = False) -> Availability:
    """Quanto è probabile poter fare rifornimento all'ora ``when`` (ora locale italiana).

    ``attended_only``: il carburante si eroga solo servito (il GPL, di norma).
    Allora conta l'orario **con il personale**, non l'apertura della pompa.
    """
    giorno, presunto = (hours.for_day(when.date()) if hours else (None, False))
    ieri = hours.for_day((when - timedelta(days=1)).date())[0] if hours else None
    minuto = when.hour * 60 + when.minute
    nota_festivo = " (festivo: orari della domenica, presunti)" if presunto else ""
    aperto_parola = "presidiato" if attended_only else "aperto"

    if motorway and (giorno is None or giorno.kind in ("h24", "nc") or giorno.whole_day):
        p = P_AUTOSTRADA
        testo = ("presidiato H24 (area autostradale, presunto)" if attended_only
                 else "H24 (area autostradale, presunto)")
        return Availability(p, level_for(p), testo,
                            "le aree di servizio in autostrada restano aperte e servite giorno e notte")

    if giorno is not None and giorno.kind == "chiuso":
        p = P_DICHIARATO_CHIUSO
        return Availability(p, "chiuso", "chiuso oggi (dichiarato)", "giorno di chiusura" + nota_festivo)

    if giorno is not None and giorno.whole_day:
        orari = giorno.describe() + nota_festivo
        if not attended_only:
            p = P_DICHIARATO_APERTO
            return Availability(p, level_for(p), "aperto H24 (dichiarato)", orari)
        tipico = typical_open_probability(when)
        p = min(P_H24_PRESIDIATO_MAX, tipico + BONUS_H24_DI_GIORNO)
        if tipico >= 0.6:
            testo = "H24 dichiarato: a quest'ora di solito c'è il personale"
        elif tipico >= 0.2:
            testo = "H24 dichiarato, ma a quest'ora spesso solo self: GPL non garantito"
        else:
            testo = "H24 dichiarato, ma a quest'ora di solito solo self: niente GPL"
        return Availability(p, level_for(p), testo, orari + " · di notte gli H24 sono quasi sempre solo self")

    if (giorno is not None and giorno.kind == "orari") or (ieri is not None and ieri.kind == "orari"):
        aperto, chiude = _aperto_alle(giorno, ieri, minuto)
        orari_oggi = (giorno.describe() if giorno is not None else "—") + nota_festivo
        if aperto:
            resta = chiude - minuto if chiude is not None else None
            if resta is not None and resta < MARGINE_CHIUSURA_MIN:
                p = P_IN_CHIUSURA
                return Availability(p, level_for(p), f"chiude alle {_hhmm(chiude)}: arrivi al limite",
                                    orari_oggi, closes_in=resta)
            p = P_DICHIARATO_APERTO
            return Availability(p, level_for(p), f"{aperto_parola}, chiude alle {_hhmm(chiude)}",
                                orari_oggi, closes_in=resta)
        if giorno is not None and giorno.kind == "orari":
            riapre = _prossima_apertura(giorno, minuto)
            quando = f"riapre alle {_hhmm(riapre)}" if riapre is not None else "fino a domani"
            fra = riapre - minuto if riapre is not None else None
            if not attended_only:
                p = P_SELF_FUORI_ORARIO
                return Availability(p, level_for(p), f"fuori orario: di solito solo self ({quando})",
                                    orari_oggi, opens_in=fra)
            p = P_DICHIARATO_CHIUSO
            return Availability(p, "chiuso", f"senza personale a quell'ora, {quando}", orari_oggi,
                                opens_in=fra)

    # Da qui in poi gli orari non ci sono, o sono "non comunicati".
    if not attended_only:
        p = P_SELF_IGNOTO
        return Availability(p, level_for(p), "orari ignoti: il self c'è quasi sempre",
                            "orari non comunicati al MIMIT")
    if _NOME_24H.search(name or ""):
        tipico = typical_open_probability(when)
        p = min(P_NOME_24H, tipico + BONUS_H24_DI_GIORNO)
        return Availability(p, level_for(p), "\"24 ore\" nel nome: di notte forse solo self",
                            "orari non comunicati al MIMIT")
    p = typical_open_probability(when)
    if p >= 0.6:
        testo = "orari ignoti: a quest'ora di solito presidiato"
    elif p >= 0.2:
        testo = "orari ignoti: a quest'ora spesso senza personale"
    else:
        testo = "orari ignoti: a quest'ora quasi mai presidiato"
    return Availability(p, level_for(p), testo, "orari non comunicati al MIMIT")


def needs_attendant(fuel: str, has_self_price: bool, trust_self_lpg: bool = False) -> bool:
    """Il carburante va erogato dal personale?

    GPL: sì, salvo che l'utente decida di fidarsi del "GPL self" dichiarato da
    pochissimi impianti. Gli altri carburanti: solo se l'impianto non ha il self.
    """
    if fuel == "GPL":
        return not (trust_self_lpg and has_self_price)
    return not has_self_price
