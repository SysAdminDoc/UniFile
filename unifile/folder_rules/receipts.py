"""UniFile -- folder rules: read the date, the total and the vendor off a receipt or an invoice.

Every value is known, missing or uncertain. A guess would file a receipt in the wrong
month without anybody noticing, so anything that could be read two ways is uncertain.
"""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from functools import cached_property
from typing import Any


@dataclass(frozen=True)
class Found:
    """A value, or why it's uncertain. Neither means the document doesn't have one."""
    value: Any = None
    problem: str = ""


@dataclass(frozen=True)
class Receipt:
    date: Found = Found()
    amount: Found = Found()
    vendor: Found = Found()


# Words in English, German, French, Spanish, Italian, Dutch and Portuguese, in lowercase
# and without accents, because that's how the text is compared.
_MONTH_NAMES = (
    "january januar janner janvier enero gennaio januari janeiro jan janv ene gen",
    "february februar fevrier febrero febbraio februari fevereiro feb fevr fev",
    "march marz maerz mars marzo maart marco mar mrz mrt",
    "april avril abril aprile apr avr abr",
    "may mai mayo maggio mei maio mag",
    "june juni juin junio giugno junho jun giu",
    "july juli juillet julio luglio julho jul juil lug",
    "august aout agosto augustus aug ago",
    "september septembre septiembre setiembre settembre setembro sep sept set",
    "october oktober octobre octubre ottobre outubro oct okt ott out",
    "november novembre noviembre novembro nov",
    "december dezember decembre diciembre dicembre dezembro dec dez dic",
)
_MONTHS = {name: number for number, names in enumerate(_MONTH_NAMES, 1) for name in names.split()}
_MONTH = "(" + "|".join(sorted(_MONTHS, key=len, reverse=True)) + ")(?![a-z])"
_END = r"(?!\w|[-/.,:]\d)"
_YMD = re.compile(r"(?<![\w/.-])((?:19|20)\d\d)([-/.])(\d{1,2})\2(\d{1,2})(?:(?=t\d)|" + _END + ")")
_NUMERIC = re.compile(r"(?<![\w/.-])(\d{1,2})([-/.])\s?(\d{1,2})\2\s?((?:19|20)\d\d|\d\d)" + _END)
_DAY_MONTH = re.compile(r"(?<![\w/.,-])(\d{1,2})(?:st|nd|rd|th|er|o|\.)?[\s/.-]*(?:de |of )?" + _MONTH
                        + r"[\s/.,'-]*(?:de |del )?((?:19|20)\d\d|\d\d(?!,? \d{4}))" + _END)
_MONTH_DAY = re.compile(r"(?<![a-z])" + _MONTH + r"\.?[\s-]*(\d{1,2})(?:st|nd|rd|th)?[\s,.-]+((?:19|20)\d\d|'\d\d)" + _END)

_ISSUED = re.compile(
    r"\b(?:(?:invoice|receipt|bill|billing|issue|transaction|purchase|sale|statement|document) date"
    r"|date (?:of )?(?:invoice|receipt|issue|issued|purchase|sale|transaction)|issued|invoiced on|purchased|tax point"
    r"|(?:rechnungs|beleg|ausstellungs|kauf)datum|rechnung vom"
    r"|date (?:de )?(?:la )?(?:facture|facturation|vente)|date d'(?:emission|achat)|facture du|emise? le"
    r"|fecha (?:de )?(?:la )?(?:factura|emision|expedicion|compra)"
    r"|data (?:della )?(?:fattura|documento)|data (?:di )?emissione|(?:factuur|aankoop)datum"
    r"|data (?:da |de )?(?:fatura|emissao|compra))\b")
_OTHER_DATE = re.compile(
    r"\b(?:due|payable|pay by|valid|until|before|period|next|since|birth|dob|exp|sort code|service|version|updated"
    r"|effective|event|copyright|(?:deliver|ship|dispatch|arriv|expir|return|renew|depart|travel|appointment)\w*"
    r"|check-? ?(?:in|out)|(?:fallig|liefer|leistung|gultig)\w*|zahlbar|\w*zeitraum"
    r"|echeance|livraison|valable|periode|vencimiento|vence|entrega|periodo|scadenza|consegna"
    r"|(?:verval|lever)\w*|vencimento|validade)\b")
_ORDERED = re.compile(r"\b(?:order\w*|paid|payment|booking|reservation|bestell\w*|bezahlt|zahlung\w*|commande|paye"
                      r"|pedido|pagado|pago|ordine|pagato|besteld\w*|betaald|encomenda)\b")
# Only by itself: an "AutoPay date" or a "print date" is some other date.
_DATED = re.compile(r"(?:^|[^a-z\s]\s*)(?:dated?|datum|fecha|data)\b\W*(?:(?:and |y |et |und |e |en )?"
                    r"(?:time|hora|heure|uhrzeit|ora|tijd)\b)?\W*$")
_ANY_DATE = re.compile(r"\b(?:dated?|datum|fecha|data)\b")
# "1 set 24 pcs" and "qty 3 may 24" aren't dates.
_MONTHS_OR_WORDS = {"may", "mars", "mar", "set", "out", "ago", "gen", "mag"}
_COUNTED = re.compile(r"\b(?:qty|quantity|menge|anzahl|cant|qte|x)\W*$")
_COUNTS = re.compile(r"\s*(?:(?:g|gr|kg|mg|ml|cl|l|oz|lbs?|pcs?|pieces|ct|pk|packs?|stk|st|x|inch|in|cm|mm)\b"
                     r"|[$€£]?\s?\d+[.,]\d\d\b)")
_UNTIL = r"\s*(?:-|to|through|until|bis|au|al|a|ate|tot|t/m)\s*"
_RANGE = re.compile(_UNTIL)
_FROM = re.compile(rf"(?:{_MONTH}\.?\s*\d{{1,2}}|\d{{1,2}}\.?\s*{_MONTH}\.?){_UNTIL}$")  # "Apr 22 - May 22, 2026"

_DAY_FIRST = re.compile(r"[€£]|\br\$|\b(?:eur|gbp|chf|sek|nok|dkk|pln|czk|brl|vat|mwst|ust|tva|iva|btw|moms)\b"
                        r"|rechnung|quittung|facture|factura|fattura|factuur|fatura")
_MONTH_FIRST = re.compile(r"\bsales tax\b")
_US_ADDRESS = re.compile(
    r"\b(?:A[KLRZ]|C[AOT]|D[CE]|FL|GA|HI|I[ADLN]|K[SY]|LA|M[ADEINOST]|N[CDEHJMVY]|O[HKR]|PA|RI|S[CD]|T[NX]|UT|V[AT]"
    r"|W[AIVY])\.?,? +\d{5}(?:-\d{4})?\b")
_DOLLARS = re.compile(r"(?<![a-z])\$")
_OTHER_DOLLARS = re.compile(
    r"\b(?:gst|hst|pst|qst|abn|cad|aud|nzd|sgd|hkd|mxn|fecha|recibo|boleta|efectivo|gracias|hora|folio|rfc|cuit|rut)\b"
    r"|\b(?:ca|a|nz|s|hk|mx)\$|\b[a-z]\d[a-z] ?\d[a-z]\d\b|\b(?:nsw|vic|qld|tas) \d{4}\b")

_CODES = r"(?<![a-z])(?:usd|euro?|gbp|chf|cad|aud|nzd|jpy|sek|nok|dkk|pln|czk|huf|inr|sgd|hkd|mxn|brl|zar|kr|kc(?!\d)|zł)(?![a-z])\.?"
_CURRENCY = r"(?:(?:\b(?:us|ca|a|nz|hk|r|s|mx))?\$|[€£¥₹]|" + _CODES + ")"
_MONEY = re.compile(
    r"(?<![\w.,'/#-])(-?)(" + _CURRENCY + r"?)\s{0,2}(-?)"
    r"(\d{1,3}(?:[.,']\d{3})+(?:[.,]\d\d)?|\d{1,3}(?: \d{3})+(?:,\d\d|(?=\s?" + _CURRENCY + r"))|\d+(?:[.,]\d{1,2})?)"
    r"(?:[.,]-{1,2})?(?![.,']?\d)\s?(" + _CURRENCY + r"?)(?!\s?%|\w\w)")

_CENTS = re.compile(r"[.,]\d\d$")
# What comes after a number that's only the start of an amount: "$45 .99", "$4S.99", "45€99",
# then "$45*99", "$1 ,234" and "$45.9 9".
_MORE_CENTS = re.compile(r"[oilsbz]?(?:\s?[.,][\doilsbz]{2}|[.,]\s\d\d|€\d\d)(?!\w|[-/.,:]\s?\d)")
_MORE = re.compile(_MORE_CENTS.pattern + r"|[a-z]|[^\w\s]?\d|\s?[.,]?\s?\d{3}(?!\d)| \d\d\s*$|(?<=[.,]\d) \d(?!\w)|,$")

_GRAND_TOTAL = re.compile(
    r"\b(?:grand total|(?:invoice|order|purchase|bill) total|total (?:amount|price|cost|charged?|ttc|general|(?:de )?factura"
    r"|da fatura)|montant (?:total|ttc)|gesamt(?:betrag|summe|preis)|end(?:betrag|summe)|rechnungsbetrag"
    r"|brutto(?:betrag|summe)?|importe total|importo totale|totale (?:complessivo|fattura|documento|generale)"
    r"|totaalbedrag|valor total)\b")
_TOTAL = re.compile(r"\b(?:totale?|totaal|summe|gesamt)\b")
_TO_PAY = re.compile(
    r"\b(?:(?:amount|total|balance) (?:now )?(?:due|paid|payable|to pay)|amount charged|balance|paid|zu zahlen|zahlbetrag"
    r"|solde(?: (?:du|a payer))?|saldo"
    r"|bezahlt|(?:total|net) a payer|(?:total )?a pagar|(?:totale )?da pagare|te betalen)\b")
_NOT_TOTAL = re.compile(
    r"\bsub-? ?total\w*|\bsubtotaal|\bsous-? ?total|\bzwischensumme|\b(?:item|line|unit|page|running) total"
    r"|\bht\b|\bhors tax|\be[xk][ck]l\w*|\bbefore\b|\bnett?o?\b(?! a payer)|\bimponibile|\bbase\b|\bohne\b|\bsav(?:ed|ings?)\b"
    r"|\bdiscounts?\b|\brabatt|\bremise|\bdescuento|\bsconto|\bkorting|\bdesconto|\bshipping|\bpostage|\bversand|\bchange\b"
    r"|\bcash\b|\btendered|\bdeposit|\bprevious|\bpoints\b|\bhours\b|\brefund|\blate (?:fee|charge|payment)")
_CHANGE = re.compile(r"\b(?:change|ruckgeld|rendu|monnaie|cambio|resto|wisselgeld|troco)\b")
# The words that can stand next to "total" without making it the total of something else.
_PLAIN = frozenset("""
    the of for in to and by your this is now today new current outstanding remaining final order sale sales purchase invoice receipt bill transaction fuel
    amount amt price value sum gross charged charge payment pay due paid payable card credit debit visa mastercard amex
    paypal via euros dollars der die das den zu zum zur von und betrag rechnung bestellung de la le les du des et montant
    facture commande achat ticket carte el los y importe factura compra venta pedido tarjeta il lo di del della e importo
    fattura ordine carta van het te en bedrag factuur bestelling do da valor fatura final finale general generale global
""".split())
_ITEMS = re.compile(r"\b\d+ (?:items?|articles?|artikel|art|articulos?|articoli|itens|pcs|stk)\b")
_TIP = re.compile(r"\b(?:tip|gratuity|trinkgeld|pourboire|propina|mancia|fooi|gorjeta)\b")
_TAX = re.compile(r"\b(?:\w*tax(?:es)?|vat|mwst|ust|tva|iva|btw|gst|hst|pst|qst|moms)\b|" + _TIP.pattern)
_INCLUDED = re.compile(r"\b(?:inc|in[ck]l\w*|ttc|compri[st]\w*|compres\w*|after|with|mit)\b")
_BLOCK = 12  # the most lines a column of labels or values can have

_COMPANY = re.compile(
    r"^(.*?\b(?:Inc|INC|LLC|LLP|Ltd|LTD|Limited|LIMITED|Corp|CORP|PLC|plc|(?:GmbH|GMBH)(?: & Co\.? KG)?|AG|KG|UG|e\. ?K"
    r"|SARL|SAS|SA|S\.A\.S|S\.A|SLU?|S\.L(?:\.U)?|SRL|S\.[rR]\.[lL]|S\.[pP]\.A|SpA|BV|B\.V|(?<!, )NV|N\.V|Lda|LDA)\b\.?)"
    r"(?=\s*(?:$|[,;|·•(\d]|[-–]\s))")
_NAMED = re.compile(
    r"^\W*(?:(?:sold|fulfilled) by|(?:receipt|invoice|bill|order) from|(?:seller|vendor|merchant|supplier|from|verk[aä]ufer|lieferant|vendeur|fournisseur|vendedor"
    r"|proveedor|venditore|fornitore|verkoper|leverancier|fornecedor)\s*:"
    r"|thank(?:s| you) for (?:visiting|choosing|(?:shopping|dining|staying|booking) (?:with|at))"
    r"|thank(?:s| you) for your (?:order|purchase|visit|business) (?:at|from|to|with))\s*:?\s+(?!us\b|our\b)([^!]+)", re.IGNORECASE)
_CUSTOMER = re.compile(
    r"\b(?:(?:bill|billed|sold|ship|shipped|deliver|invoice|invoiced) to|attn|rechnung an|rechnungsempfanger|facture a"
    r"|adresse de (?:facturation|livraison)|facturar a|factuur aan)\b"
    r"|\b(?:customer|client|customer name|kunde|kundin|cliente|destinatario|klant)\s*(?::|$)")
_TITLE = re.compile(
    r"\W*(?:welcome to|(?:(?:sales|cash|customer|your|tax|vat|store|original|merchant|e-?|order|payment|copy of|duplicate|paid)\s*)*"
    r"(?:invoice|receipt|bill|copy|order|summary|statement|confirmation|original|duplicate|paid)"
    r"|rechnung|quittung|kassenbon|beleg|facture|ticket(?: de caisse)?|recu|factura(?: simplificada)?|recibo|fattura|ricevuta"
    r"|scontrino|documento commerciale|factuur|bon|kassabon|fatura|page)"
    r"(?:\W*(?:no|nr|number|num|id|nummer|numero|n)?)?\W*(?:[\w-]*\d[\w-]*)?\W*")
_RECEIPT = re.compile(r"\b(?:invoice|receipt|bill|rechnung|quittung|beleg|facture|ticket|recu|factura|recibo|fattura"
                      r"|ricevuta|scontrino|factuur|bon|kassabon|fatura)\b")
_NOT_THE_SHOP = re.compile(r"\b(?:powered|processed|operated|issued) by\b")
_CONTACT = re.compile(r"@|www\.|https?:|\b(?:tel|phone|fon|fax|vat|abn|ein|siret|nif|cif|p\.? ?iva|btw|kvk|ust-?id\w*|steuer\w*)\b"
                      r"|\b(?!(?:19|20)\d\d\b)\d{4,5}(?:-\d{4})?\b|\(?\d{3}\)?[ .-]\d{3}[ .-]\d{4}|\b[a-z]{1,2}\d[a-z\d]? \d[a-z]{2}\b|^\W*\d+[a-z]? \w")
_BRANCH = re.compile(r"[\s,-]*(?:(?:store|shop|branch|location|filiale|magasin|tienda|negozio|filiaal|loja)\s*(?:no\.?|nr\.?|#)?\s*\d+"
                     r"|#\s*\d+)\s*$", re.IGNORECASE)
_WORD = re.compile(r"[^\W\d_]{2,}")


_SMALL = re.compile("[⁰¹²³⁴-⁹]+")
_SMALL_CENTS = re.compile(r"(?<=\d)(?<![.,]\d\d)(?<![.,]\d)([⁰¹²³⁴-⁹]{2})(?![⁰¹²³⁴-⁹])")


def _fold(text: str) -> str:
    """Put text in the plain form the patterns expect."""
    # "$45⁹⁹" is a price with small cents. Any other small number is a footnote.
    text = _SMALL_CENTS.sub(lambda match: "." + unicodedata.normalize("NFKD", match[1]), text)
    text = _SMALL.sub(" ", text)
    text = "".join(char for char in unicodedata.normalize("NFKD", text) if not unicodedata.combining(char))
    text = re.sub(r"[‘’ʼ`´]", "'", re.sub(r"[‐-―−]", "-", text.casefold()))
    return re.sub(r"[.]{2,}|_{2,}", "  ", text)


@dataclass
class _Day:
    """A date in the text. It has two readings when the day and the month could be swapped."""
    line: int
    start: int
    end: int
    text: str
    readings: list[date]
    day_first: bool | None = None  # known when only one of the two numbers can be a month
    torn: bool = False
    rank: int = 0


@dataclass
class _Line:
    text: str
    days: list[_Day] = field(default_factory=list)
    money: list[tuple[int, int, Decimal, bool]] = field(default_factory=list)  # start, end, value, has a currency

    @cached_property
    def only_value(self) -> bool:
        """Return whether the line is just a value, so its label must be somewhere else."""
        text = self.text
        for day in reversed(self.days):
            text = text[:day.start] + "0" + text[day.end:]
        rest = re.sub(r"\S*\d\S*|" + _CURRENCY, " ", text)
        return text != rest and not re.search(r"[^\W\d_]", rest)

    @cached_property
    def only_words(self) -> bool:
        return bool(_WORD.search(self.text)) and not self.days and not self.money


def read_receipt(text: str, *, cut_off: bool = False) -> Receipt:
    """Read a document. *cut_off* means *text* isn't all of it."""
    originals = [line.strip() for line in text.splitlines()]
    lines = [_Line(_fold(line)) for line in originals if line]
    if not lines and not cut_off:
        return Receipt()
    for number, line in enumerate(lines):
        line.days = _find_days(line.text, number)
        line.money = _find_money(line.text)
    amount, day = _amount(lines), _date(lines, text)
    if cut_off:
        amount = Found(problem="The document is too long to read to the end, so its total isn't certain.")
        if day == Found():
            day = Found(problem="The document is too long to read to the end, so its date isn't certain.")
    return Receipt(day, amount, _vendor(originals, amount.value is not None))


def _label_above(lines: list[_Line], number: int, known: Callable[[str], Any], has: Callable[[_Line], bool]) -> str | None:
    """Return the label of a line that is only a value.

    Text from a PDF often has a column of labels and then a column of values, so they're
    paired by position. The pairing only counts when it puts a known label next to every
    value of its kind and nowhere else.
    """
    top = bottom = number
    while top and lines[top - 1].only_value and number - top < _BLOCK:
        top -= 1
    while bottom + 1 < len(lines) and lines[bottom + 1].only_value and bottom - number < _BLOCK:
        bottom += 1
    first = top
    while first and lines[first - 1].only_words and top - first < _BLOCK:
        first -= 1
    count = bottom - top + 1
    labels = [line.text for line in lines[first:top]]
    if count == 1 or len(labels) < count:
        return labels[-1] if labels and count == 1 else None
    extra, labels = labels[:-count], labels[-count:]
    if any(map(known, extra)) or any(bool(known(label)) != has(line)
                                     for label, line in zip(labels, lines[top:bottom + 1], strict=True)):
        return None
    return labels[number - top]


# Date -------------------------------------------------------------------------
def _torn(text: str, match: re.Match, second: int = 1) -> bool:
    """Return whether a date may be part of a longer one, as in "1 4 May 2026", "1 1/05/2026" and "05/14/20 26"."""
    more = re.search(r"(?<![\w.,/:-])[1-3]\W$", text[:match.start()])
    if more and len(match[1]) == 1:
        first = int(more[0][0] + match[1])
        if first <= 31 and min(first, second) <= 12:
            return True
    return match[match.lastindex] in ("19", "20") and re.match(r"\W\d\d" + _END, text[match.end():]) is not None


def _find_days(text: str, line: int) -> list[_Day]:
    found: list[_Day] = []

    def add(match: re.Match, *readings: tuple[str, int, int], day_first: bool | None = None, torn: bool = False) -> None:
        days = []
        for year, month, day in readings:
            try:
                value = date(int(year) if len(year) == 4 else 2000 + int(year), month, day)
            except ValueError:
                continue
            # Two digits can also be a day or a month, so the year they make has to be a likely one.
            if len(year) == 4 or -15 <= value.year - date.today().year <= 1:
                days.append(value)
        days = list(dict.fromkeys(days))
        if days and not any(match.start() < other.end and other.start < match.end() for other in found):
            found.append(_Day(line, match.start(), match.end(), match.group().strip(" .,"), days, day_first, torn))

    for match in _YMD.finditer(text):
        add(match, (match[1], int(match[3]), int(match[4])),
            torn=match[4] in ("1", "2", "3") and re.match(r"\W\d" + _END, text[match.end():]) is not None)
    for match in _DAY_MONTH.finditer(text):
        if len(match[3]) == 2 and match[2] in _MONTHS_OR_WORDS and (
                _COUNTED.search(text, 0, match.start()) or _COUNTS.match(text, match.end())):
            continue
        add(match, (match[3], _MONTHS[match[2]], int(match[1])), torn=_torn(text, match))
    for match in _MONTH_DAY.finditer(text):
        add(match, (match[3].strip("'"), _MONTHS[match[1]], int(match[2])))
    for match in _NUMERIC.finditer(text):
        first, second, year = int(match[1]), int(match[3]), match[4]
        readings = [(year, second, first), (year, first, second)]  # the day first, then the month first
        shown = first > 12 if match[2] != "." and (first > 12) != (second > 12) else None
        this_year = date.today().year % 100
        if len(year) == 2 and this_year - 3 <= first <= this_year:
            readings.append((f"20{first}", second, int(year)))  # 26/03/17 can start with the year
            shown = None
        add(match, *readings, day_first=shown, torn=_torn(text, match, second))
    return sorted(found, key=lambda day: day.start)


def _day_first(days: list[_Day], text: str) -> bool | None:
    """Return how this document writes 03/04/2026, or None when nothing tells."""
    shown = {day.day_first for day in days if day.day_first is not None}
    if shown:
        return shown.pop() if len(shown) == 1 else None
    folded = _fold(text)
    day_first = _DAY_FIRST.search(folded) is not None
    month_first = (_MONTH_FIRST.search(folded) is not None or _US_ADDRESS.search(text) is not None
                   or _DOLLARS.search(folded) is not None and not _OTHER_DOLLARS.search(folded))
    return day_first if day_first != month_first else None


def _date_label(phrase: str) -> int:
    """Rank what a phrase says about the date after it. Low is good, 0 says nothing, and -1 is another date.

    4 is a label that doesn't settle it, so that date counts no more than one without a label.
    """
    issued = list(_ISSUED.finditer(phrase))
    other = list(_OTHER_DATE.finditer(phrase))
    if issued and (not other or issued[-1].end() > other[-1].end()):
        return 1
    if other:
        return -1
    if _DATED.search(phrase):
        return 2
    return 4 if _ORDERED.search(phrase) or _ANY_DATE.search(phrase) else 0


def _columns(text: str) -> list[str]:
    return [part for part in re.split(r"\s{2,}|\t|\|", text) if _WORD.search(part)]


def _rank_days(lines: list[_Line], number: int) -> None:
    """Find out what every date on a line stands for."""
    line, end = lines[number], 0
    columns = _columns(lines[number - 1].text) if number and lines[number - 1].only_words else []
    headings = [rank for rank in map(_date_label, columns) if rank]
    for index, day in enumerate(line.days):
        before = line.text[end:day.start]
        if index and _RANGE.fullmatch(before):
            line.days[index - 1].rank = day.rank = -1  # a period, such as the month a bill is for
        elif _FROM.search(before):
            day.rank = -1
        elif _WORD.search(before):
            day.rank = _date_label(_columns(before)[-1])
        elif headings and (len(columns) > 1 or len(line.days) > 1 or not line.only_value):
            day.rank = headings[index] if len(headings) == len(line.days) else -2
        elif line.only_value:
            label = _label_above(lines, number, _date_label, lambda other: bool(other.days))
            # -2 when there are labels, but it isn't clear which one is whose.
            day.rank = _date_label(label) if label else -2 if headings else 0
        end = day.end


def _say_date(value: date) -> str:
    return f"{value:%B} {value.day}, {value.year}"


def _date(lines: list[_Line], text: str) -> Found:
    days = [day for line in lines for day in line.days]
    for number, line in enumerate(lines):
        if line.days:
            _rank_days(lines, number)
    day_first = _day_first(days, text)
    for day in days:
        if day_first or day_first is None and "." in day.text:
            if day.readings[0].year == day.readings[-1].year:  # otherwise it can also start with the year
                day.readings = day.readings[:1]
        elif day_first is False and "." not in day.text:  # Americans who write dots could mean either
            day.readings = day.readings[-1:]
    usable = [day for day in days if day.rank != -1]
    if not usable:
        return Found()
    best = min((day.rank or 4) if day.rank >= 0 else 5 for day in usable)
    # A date nobody can place counts next to the ones without a label.
    chosen = [day for day in usable if (day.rank or 4) == best or best >= 4 and day.rank == -2]
    if any(day.rank == -2 for day in chosen):
        return Found(problem="The document has more than one kind of date, and it isn't clear which is which.")
    torn = next((day.text for day in chosen if day.torn), None)
    if torn:
        return Found(problem=f"The date {torn} may be part of a longer one.")
    known = {day.readings[0] for day in chosen if len(day.readings) == 1}
    if not known:
        first = chosen[0]
        choices = " or ".join(_say_date(value) for value in first.readings)
        return Found(problem=f"The date {first.text} could be {choices}.")
    if len(known) > 1 or any(not known.intersection(day.readings) for day in chosen):
        values = sorted(known | {day.readings[0] for day in chosen})
        return Found(problem="The document has more than one date: " + _listed(map(_say_date, values)) + ".")
    return Found(known.pop())


def _listed(values: Iterable[str]) -> str:
    """Join the first few values the way people write them."""
    items = list(values)
    return ", ".join(items[:-1][:3]) + " and " + items[-1]


# Amount -----------------------------------------------------------------------
def _number(text: str) -> Decimal:
    """Read a number written as 1,234.56, 1.234,56, 1 234,56 or 1'234.56."""
    text = text.replace(" ", "").replace("'", "")
    mark = max(text.rfind("."), text.rfind(","))
    if mark >= 0 and len(text) - mark - 1 != 3:
        return Decimal(re.sub(r"[.,]", "", text[:mark]) + "." + text[mark + 1:])
    return Decimal(re.sub(r"[.,]", "", text))


def _split_number(text: str, match: re.Match) -> bool:
    """Return whether an amount may be part of a longer one, as in "1 234.56", "1, 234.56" and "45 99"."""
    more_before = re.search(r"(?<![\d.,/:-])\d{1,3}[.,']? $", text[:match.start(4)])
    more_behind = not _CENTS.search(match[4]) and _MORE.match(text, match.end(5) if match[5] else match.end(4))
    return bool(more_before or more_behind)


def _find_money(text: str) -> list[tuple[int, int, Decimal, bool]]:
    # What's in brackets explains the amount: "Total (incl. 19.00 VAT) 119.00".
    text = re.sub(r"\([^()]*[^\W\d_]{2}[^()]*\)", lambda match: " " * len(match.group()), text)
    found = []
    for match in _MONEY.finditer(text):
        minus, before, minus_too, digits, after = match.groups()
        marked = bool(before or after)
        if not marked and not _CENTS.search(digits) and not _MORE_CENTS.match(text, match.end(4)) \
                or re.match(r"0[.,]\d{3}", digits):
            continue
        value = _number(digits)
        behind = text[match.end():]
        if minus or minus_too or text[:match.start()].endswith("(") and behind.startswith(")") \
                or re.match(r"-(?!\d)", behind) and not re.match(r"\s- *\w", text[match.end() - 1:]):  # "$45 - paid"
            value = -value
        if _split_number(text, match):
            found.append((match.start(), match.start(), value + 1000, marked))  # two readings, so it's never certain
        found.append((match.start(), match.end(), value, marked))
    return found


def _is_plain(phrase: str) -> bool:
    """Return whether nothing but usual words stands next to "total", unlike in "total weight" or "last bill total"."""
    phrase = (_columns(phrase) or [phrase])[-1]
    near = re.split(r"\d\S*", phrase)[-1]  # "03/04/2026 total" is about the total
    if any(pattern.search(near) for pattern in (_GRAND_TOTAL, _TOTAL, _TO_PAY)):
        phrase = near
    for pattern in (_ITEMS, _GRAND_TOTAL, _TO_PAY, _TOTAL, _INCLUDED, _TAX, re.compile(_CODES)):
        phrase = pattern.sub(" ", phrase)
    return _PLAIN.issuperset(_WORD.findall(phrase))


def _amount_label(phrase: str) -> str:
    """Return what the amount after a phrase is.

    That's a grand total, a total, something to pay, another amount, "unsure" for a total
    of something else, or nothing when the phrase doesn't say.
    """
    totals = [match.start() for pattern in (_GRAND_TOTAL, _TOTAL, _TO_PAY) if (match := pattern.search(phrase))]
    tax = _TAX.search(phrase)
    included = _INCLUDED.search(phrase) is not None
    if _NOT_TOTAL.search(phrase) or tax and (not totals or tax.start() < min(totals) or not included):
        return "other"
    if not totals:
        return ""
    if not _is_plain(phrase):
        return "unsure"
    if _TO_PAY.search(phrase) and not _GRAND_TOTAL.search(phrase):
        return "pay"
    return "grand" if _GRAND_TOTAL.search(phrase) or included else "total"


def _amount(lines: list[_Line]) -> Found:
    by_label: dict[str, list[Decimal]] = {}
    unclear = False
    alone = set()
    change = set()
    tip = False
    for number, line in enumerate(lines):
        end, groups = 0, []  # amounts with no words between them share the label in front
        for start, stop, value, marked in line.money:
            before = line.text[end:start]
            if groups and not _WORD.search(before):
                groups[-1][1].append(value)
            else:
                groups.append((before, [value]))
            if marked:
                alone.add(value)
            end = stop
        for before, values in groups:
            if not _WORD.search(before) and line.only_value:
                before = _label_above(lines, number, _amount_label, lambda other: bool(other.money)) or ""
            label = _amount_label(before)
            tip = tip or _TIP.search(before) is not None and any(values)
            if _CHANGE.search(before):
                change.update(map(abs, values))
            values = list(dict.fromkeys(values))
            if len(values) > 1 and label in ("grand", "total", "pay"):
                largest = max(values)  # net, tax and gross next to each other
                unclear = unclear or largest * 2 != sum(values)
                values = [largest]
            by_label.setdefault(label, []).extend(values)
    if by_label.get("pay"):  # "Balance due 0.00" is on every receipt that's been paid
        by_label["pay"] = [value for value in by_label["pay"] if value] or by_label["pay"]
    label = next((label for label in ("grand", "total", "pay") if label in by_label), None)
    if label == "grand":  # an "order total" can come before the tax
        largest = max(map(abs, by_label["grand"]))
        by_label["grand"] += [value for value in by_label.get("total", []) if abs(value) > largest]
    unsure = set(by_label.get("unsure", []))
    if label is None and not alone:
        return Found()
    if label is None and not unsure and len(alone) == 1 and alone.issuperset(by_label.get("", [])) \
            and not alone.intersection(by_label.get("other", [])):
        return Found(alone.pop())
    chosen = set(by_label.get(label, []))
    if label is None or label == "pay" and not any(chosen) and any(unsure):
        return Found(problem="The document has no amount that's marked as the total.")
    if tip:  # the total before the tip isn't what was paid
        chosen |= set(by_label.get("pay", []))
    if len(chosen) == 1 and label != "pay":
        [total] = chosen
        others = {abs(value) for values in by_label.values() for value in values}
        paid = {value for value in by_label.get("pay", []) if value and abs(value) != abs(total)}
        if sum(paid) != total:  # paid in parts, or less what was paid before, or with change
            chosen |= {value for value in paid if (total - value not in others if value < total else value - total not in change)}
    if len(chosen) > 1:
        return Found(problem="The document has more than one total: " + _listed(f"{value:.2f}" for value in sorted(chosen)) + ".")
    if unclear:
        return Found(problem="The line with the total has more than one amount.")
    return Found(chosen.pop())


# Vendor -----------------------------------------------------------------------
def _clean_name(text: str) -> str:
    name = _BRANCH.sub("", text.strip(" \t*=-_#~|:;,!"))
    name = re.sub(r"\s+", " ", name).strip(" *=-_#~|:;,!")
    return name if _COMPANY.match(name) else name.rstrip(".")


def _is_name(text: str) -> bool:
    folded = _fold(text)
    return (len(_WORD.findall(text)) > 0 and len(text) <= 60 and not _TITLE.fullmatch(folded) and ":" not in text
            and not _find_days(folded, 0) and not _find_money(folded) and not _CONTACT.search(folded)
            and not _date_label(folded) and not _amount_label(folded) and not _CUSTOMER.search(folded)
            and not _NOT_THE_SHOP.search(folded))


def _vendor(originals: list[str], has_total: bool) -> Found:
    lines = _without_customer(originals)
    names = _distinct(name for line in lines if (match := _NAMED.match(line)) and _is_name(name := _clean_name(match[1])))
    if not names:
        top = lines[:_BLOCK]
        # Any text has a first line, so it only counts on something that looks like a receipt.
        looks_right = has_total or (any(_CONTACT.search(_fold(line)) for line in top)
                                    and any(_RECEIPT.search(_fold(line)) for line in originals))
        heading = next((name for line in top for name in _names_in(line)), "") if looks_right else ""
        names = _distinct([heading, *(name for line in lines for name in _names_in(line, companies=True))])
    if len(names) > 1:
        return Found(problem="The document names more than one business: " + _listed(names) + ".")
    return Found(names[0]) if names else Found()


def _names_in(line: str, *, companies: bool = False) -> list[str]:
    """Return what could be a business on this line, or only names such as Harbor Books LLC."""
    found = []
    for part in re.split(r"\s{2,}|\t|\|", re.sub(r"^\W*welcome to\s+", "", line, flags=re.IGNORECASE)):
        match = _COMPANY.match(part)
        name = _clean_name(match[1] if match else "" if companies else part)
        if _is_name(name) and not _US_ADDRESS.search(part):
            found.append(name)
    return found


def _distinct(names: Iterable[str]) -> list[str]:
    """Drop repeats, and a short form of a name when the full one is there too."""
    kept: dict[str, str] = {}
    for name in names:
        key = " ".join(re.findall(r"\w+", _fold(name)))
        if not key or any(f" {key} " in f" {other} " for other in kept):
            continue
        for other in [other for other in kept if f" {other} " in f" {key} "]:
            del kept[other]
        kept[key] = name
    return list(kept.values())


def _without_customer(originals: list[str]) -> list[str]:
    """Drop the blocks that say who the receipt is for."""
    kept: list[str] = []
    skipping = 0
    for index, line in enumerate(originals):
        if not line:
            if skipping and originals[index - 1] and not _CUSTOMER.search(_fold(originals[index - 1])):
                skipping = 0
            continue
        if _CUSTOMER.search(_fold(line)):
            skipping = 5
        elif skipping:
            skipping -= 1
        else:
            kept.append(line)
    return kept
