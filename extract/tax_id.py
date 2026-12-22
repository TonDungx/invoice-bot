"""Is the vendor tax ID that the model returned the one the document labels as such?

A PDF can hold a planted tax ID. It is printed in the text, so "is it in the text?" does not help.
The rule here: the value must stand next to a tax ID label, and no other value may look like a tax ID.
When in doubt, a person looks.
"""
import re
import unicodedata

# Written without accents and matched in lower case. A bare "VAT" can also label an amount, an ID label cannot.
_TAX = r"tax|vatin|vat|v\.\s?a\.\s?t\.?|gst|hst|tva|iva|btw|moms|mva|mwst|ust|umsatzsteuer|steuer|fiscal|thue|vergi|ddv|afa|alv|dph|pvm|cvr|sst"
_ID = (r"payer|registration|registered|reg|business|identification|identifikationsnummer|identifikations|identity|ident|idnr|id|i\.\s?d|intracommunautaire|intra|"
       r"no|nr|num|number|nummer|numero|code|ref|reference|vergabe|permit|szam|kodas")
_NAMED = (r"ma\s*so\s*thue|ma\s*so\s*doanh\s*nghiep|mst|msdn|abn|acn|gstin|gstn|trn|fein|ein|nip|nif|nit|cnpj|cpf|cuit|rfc|ruc|rut|uen|brn|kvk|"
          r"siret|siren|eori|cui|oib|nuit|org\.?\s*nr|st\.?-?\s*nr|kra\s*pin|npwp|pib|nzbn|adoszam|αφμ|n\.\s?i\.\s?f|t\.\s?i\.\s?n|инн|税号|纳税人识别号|統一編號|"
          r"partita\s*iva|p\.?\s*iva|codice\s*fiscale|steuernummer|ustid(?:nr)?|"
          r"(?:tin|pan|cif|uid|dic|ico|bn)(?=(?:\s*(?:no|nr|number))?[.)]*\s*[:#])")
LABEL = re.compile(rf"(?<![a-z0-9])(?:(?P<named>{_NAMED})|(?:n[o°º.]*\s*)?(?:{_TAX})(?P<id>(?:[\s./_-]*(?:{_ID}))+)?)(?![a-z])")
BUYER = re.compile(r"customer|buyer|client|bill(?:ed)?\s*to|ship\s*to|sold\s*to|payer|recipient|consignee|kunde|khach|nguoi\s*mua|ben\s*mua")
# Labels of numbers that are certainly not a tax ID. Any other "label: number" may be one under a name this file does not know.
HARMLESS = re.compile(r"invoice|bill|\binv\b|rechnung|hoa\s*don|order|\bpo\b|bestell|purchase|phone|tel|fax|mobile|hotline|dien\s*thoai|date|datum|"
                      r"\bngay\b|due|company|\bcrn\b|\bhrb\b|handelsregister|\bhsn\b|\bsac\b|\bhs\b|\bean\b|gtin|\bupc\b|iban|account|\bacct?\b|konto|bank|tai\s*khoan|stk|bic|swift|sort|routing|ref|deliver|liefer|contract|project|page|zip|"
                      r"post|total|amount|\bnet\b|price|sku|item|artikel|serial|web|mail|http|address|street")
_TOKEN = r"(?=[\w./-]*\d)[A-Za-z0-9](?:[\w./-]*\w)?"
NUMBER = re.compile(rf"(?<!\w)(?:[A-Z]{{1,4}} )?{_TOKEN}(?: {_TOKEN})*")
DATE = re.compile(r"\d{4}[-./]\d{1,2}[-./]\d{1,2}|\d{1,2}[-./]\d{1,2}[-./]\d{2,4}")
MONEY = re.compile(r"(?:[A-Z]{3} )?\d+(?:[.,]\d{3})*[.,]\d{1,2}")
RATE_CODE = re.compile(r"[A-Za-z]{0,2}\d{1,2}")  # "Tax code: S20"
MONEY_WITHOUT_CENTS = re.compile(r"(?:[A-Z]{3} )?(?:\d{1,3}(?:[.,]\d{3})+|\d{1,4})")


def plain(text: str) -> str:
    """No accents, normal colons and spaces, same line breaks."""
    text = unicodedata.normalize("NFKD", text)
    return "".join(c for c in text if not unicodedata.combining(c)).replace("đ", "d").replace("Đ", "D")


def key(text: str) -> str:
    return "".join(c for c in plain(text) if c.isalnum()).casefold()


def is_same(printed: str, tax_id: str) -> bool:
    """'53 004 085 616' is 53004085616, and so is '53 004 085 616 2026-05-05' with something else behind it."""
    words = printed.split(" ")
    if not tax_id or any(key("".join(words[:n])) == tax_id for n in range(1, len(words) + 1)):
        return bool(tax_id)
    # The model may keep a suffix without digits: CHE-123.456.788 MWST, NO 987 654 321 MVA.
    whole = key(printed)
    return len(whole) >= 6 and tax_id.startswith(whole) and tax_id[len(whole):].isalpha() and len(tax_id) - len(whole) <= 4


def _segments(line: str):
    """(column, text) for each part of a line. Two spaces or a bar separate parts."""
    return [(m.start(), m[0]) for m in re.finditer(r"[^\s|]+(?: [^\s|]+)*", line)]


def _number(text: str, sure: bool) -> str | None:
    """The first number-like value. After a bare 'VAT' it must follow directly and must not look like money."""
    match = NUMBER.search(text) if sure else NUMBER.match(text.lstrip(" :#.-"))
    if not match:
        return None
    rest = match.string[match.end():]
    if rest.lstrip().startswith("%") or DATE.fullmatch(match[0]) or MONEY.fullmatch(match[0]):
        return None
    return None if not sure and MONEY_WITHOUT_CENTS.fullmatch(match[0]) else match[0]


def candidates(text: str):
    """(value, has a tax ID label) for every number that is, or may be, the vendor's tax ID."""
    lines = [_segments(line) for line in plain(text).splitlines()]
    lines = [line for line in lines if line]
    for row, line in enumerate(lines):
        for n, (column, part) in enumerate(line):
            labels, is_named = list(LABEL.finditer(part.lower())), False
            for label, following in zip(labels, [*labels[1:], None]):
                before = part[:label.start()].lower()
                if BUYER.search(before):
                    continue
                sure = bool(label["named"] or label["id"])
                is_named = is_named or sure
                value = part[label.end():following.start() if following else None]
                if not following and not re.search(r"\w", value) and len(before.split()) <= 3:
                    # The value is in the next column or below the label.
                    below = min(lines[row + 1], key=lambda s: abs(s[0] - column))[1] if row + 1 < len(lines) else ""
                    value = next((v for v in (line[n + 1][1] if n + 1 < len(line) else "", below) if _number(v, sure)), "")
                    if LABEL.search(value.lower()):
                        continue  # it has its own label
                found = _number(value, sure)
                if found:
                    is_named = True
                    yield found, True
            if is_named:
                continue
            # "Some label: ZZ-771234", or a long number with at most three words, or only the column header, before it.
            unknown = re.match(r"(?P<label>[^:#]{1,40})[:#]\s*(?P<value>.+)", part)
            shortest = 4
            if not unknown:
                unknown, shortest = re.match(r"(?P<label>(?:[^\W\d][^\s\d]* ){0,3})(?P<value>.+)", part), 7
            header = min(lines[row - 1], key=lambda s: abs(s[0] - column))[1] if row and unknown and not unknown["label"] else ""
            name = f"{header} {unknown['label'] if unknown else ''}".lower()
            if not unknown or HARMLESS.search(name) or BUYER.search(name):
                continue
            found = NUMBER.match(unknown["value"])
            if found and _number(unknown["value"], False) and sum(c.isdigit() for c in found[0]) >= shortest and len(key(found[0])) >= 6:
                yield found[0], False


def tax_id_problems(tax_id: str, text: str, buyer_tax_id: str = "", known=()) -> list[str]:
    """known: other values of the invoice (its number, its amounts), which are not a second tax ID."""
    wanted, ignored = key(tax_id), [key(v) for v in (buyer_tax_id, *known)]
    labelled, others = False, []
    for value, has_label in candidates(text):
        if is_same(value, wanted):
            labelled = labelled or has_label
        elif not RATE_CODE.fullmatch(value) and not any(is_same(value, i) for i in ignored) and value not in others:
            others.append(value)
    out = [] if labelled else ["vendor tax ID is not next to a tax ID label"]
    if others:
        out.append(f"another number may be the vendor tax ID: {', '.join(others)}")
    return out
