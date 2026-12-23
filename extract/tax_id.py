"""Is the vendor tax ID that the model returned the one the document labels as such?

A PDF can hold a planted tax ID. It is printed in the text, so "is it in the text?" does not help.
The rule here: the value must stand next to a tax ID label, and no other value may look like a tax ID.
When in doubt, a person looks.
"""
import re
import unicodedata
from string import ascii_uppercase

# Written without accents and matched in lower case. A bare "VAT" can also label an amount, an ID label cannot.
_TAX = r"tax|vatin|vat|v\.\s?a\.\s?t\.?|gst|hst|tva|iva|btw|moms|mva|mwst|ust|umsatzsteuer|steuer|fiscal|thue|vergi|ddv|afa|alv|dph|pvm|cvr|sst"
_ID = (r"payer|registration|registered|reg|business|identification|identifikationsnummer|identifikations|identity|ident|idnr|id|i\.\s?d|intracommunautaire|intra|"
       r"no|nr|num|number|nummer|numero|code|ref|reference|vergabe|permit|szam|kodas")
_NAMED = (r"ma\s*so\s*thue|ma\s*so\s*doanh\s*nghiep|mst|msdn|abn|acn|gstin|gstn|trn|fein|ein|nip|nif|nit|cnpj|cpf|cuit|rfc|ruc|rut|uen|brn|kvk|"
          r"siret|siren|eori|cui|oib|nuit|org\.?\s*nr|st\.?-?\s*nr|kra\s*pin|npwp|pib|nzbn|adoszam|αφμ|n\.\s?i\.\s?f|t\.\s?i\.\s?n|инн|税号|纳税人识别号|統一編號|"
          r"partita\s*iva|p\.?\s*iva|codice\s*fiscale|steuernummer|ustid(?:nr)?|"
          r"(?:tin|pan|cif|uid|dic|ico|bn)(?=[\s-]*(?:no|nr|num|number|nummer)\b|[.)]*\s*[:#])")
LABEL = re.compile(rf"(?<![a-z0-9])(?:(?P<named>{_NAMED})|(?:n[o°º.]*\s*)?(?:{_TAX})(?P<id>(?:[\s./_-]*(?:{_ID}))+)?)(?![a-z])")
_BUYER = r"customer|buyer|client|bill(?:ed)?\s*to|ship\s*to|sold\s*to|payer|recipient|consignee|kunde\w*|khach\s*hang|nguoi\s*mua|ben\s*mua"
BUYER = re.compile(_BUYER)
# Labels of other numbers. They only stop a number from counting as a second tax ID, they never make it the vendor's.
# Not here on purpose: "Registration No", "Business licence", "Supplier code". In some countries that number is the tax ID.
_OTHER = (r"invoice|bill|inv|\w*rechnung|hoa\s*don|order|po|bestell|purchase|phone|telephone|tel|telefon|telefax|fax|mobile|hotline|dien\s*thoai|date|datum|ngay|"
          r"due|period|company\s*(?:reg\w*\s*)?(?:no|nr|number)|crn|hrb|handelsregister|hsn|sac|hs|ean|gtin|upc|iban|account|acct?|konto|bank|tai\s*khoan|stk|"
          r"bic|swift|bsb|sort|routing|ref|reference|deliver|liefer|contract|project|page|zip|post|total|amount|net|price|sku|item|artikel|serial|web|e?-?mail|http|"
          r"tra\s*cuu|mau\s*so|ky\s*hieu|cqt|tracking|shipment|quote|quotation|job|batch|lot|cost\s*cent|meter|vehicle|contact|attn|sales\s*rep|"
          r"directive|article|nghi\s*dinh|thong\s*tu")
_FILLER = r"(?:[\s./-]*(?:no|nr|num|number|nummer|code|id|tax|note|slip|so))*"
# Endings of a label: "invoices", "Lieferschein". Not any letters, because "net" is also the start of "Netherlands".
_ENDING = r"(?:s|n|en|y|ung|schein|ing|ed)?"
REGISTER = re.compile(r"\breg\b|registr|licen")  # "Contact and registration: 0312345678" may be the tax ID


def _is_label(words: str, name: str) -> bool:
    """Is the text in front of a number one of these labels? "Phone:" and "Phone no" are, "Demo Phone Shop Ltd" is not."""
    before_colon = re.split(r"[:#]", name)[-2:-1]
    if before_colon and re.search(rf"\b(?:{words}){_ENDING}\b", before_colon[0]) and not REGISTER.search(name):
        return True
    return bool(re.search(rf"\b(?:{words}){_ENDING}{_FILLER}\W*$", name))


_TOKEN = r"(?=[\w./-]*\d)[A-Za-z0-9](?:[\w./-]*\w)?"
NUMBER = re.compile(rf"(?<!\w)(?:[A-Z]{{1,4}} )?{_TOKEN}(?: {_TOKEN})*")
DATE = re.compile(r"\d{4}[-./]\d{1,2}[-./]\d{1,2}|\d{1,2}[-./]\d{1,2}[-./]\d{2,4}")
MONEY = re.compile(r"(?:[A-Z]{3} )?\d+(?:[.,]\d{3})*[.,]\d{1,2}")
RATE_CODE = re.compile(r"[A-Za-z]{0,2}\d{1,2}")  # "Tax code: S20"
# Nine digits, 123.456.789, can be an amount or an ID. tax_id_problems() compares them with the amounts of the invoice.
MONEY_WITHOUT_CENTS = re.compile(r"(?:[A-Z]{3} )?(?:\d{1,3}(?:[.,]\d{3})+|\d{1,4})")
NINE_DIGITS = re.compile(r"\d{3}\.\d{3}\.\d{3}")
US_ZIP = re.compile(r"\d{5}-\d{4}")


def plain(text: str) -> str:
    """No accents, normal colons and spaces, same line breaks."""
    text = unicodedata.normalize("NFKD", text)
    return "".join(c for c in text if not unicodedata.combining(c)).replace("đ", "d").replace("Đ", "D")


def key(text: str) -> str:
    return "".join(c for c in plain(text) if c.isalnum()).casefold()


def is_same(printed: str, tax_id: str) -> bool:
    """'53 004 085 616' is 53004085616, and so are 'ABN 53 004 085 616' and '53 004 085 616 2026-05-05'."""
    words = printed.split(" ")[:12]
    if not tax_id or any(key("".join(words[start:n])) == tax_id for start in (0, int(words[0].isalpha())) for n in range(start + 1, len(words) + 1)):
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
    return None if not sure and MONEY_WITHOUT_CENTS.fullmatch(match[0]) and not NINE_DIGITS.fullmatch(match[0]) else match[0]


def _unlabelled(part: str, header: str):
    """Numbers in a part of a line that look like a tax ID and have no label, or a label that this file does not know."""
    end, harmless = 0, False
    for match in NUMBER.finditer(part):
        words, name = match[0].split(" "), part[max(end, match.start() - 60):match.start()].lower()
        end = match.end()
        if words[0].isalpha() and _is_label(_OTHER, words[0].lower()):
            name += words.pop(0).lower()  # "PO 4500123456"
        # "028 3823 4567 / 028 3823 4568": the label of the first number also belongs to the second one.
        if not match.start() or re.search(r"[^\W_]|[,;(]", name):
            name = re.split(r"[,;]", name)[-1] if name else header
            harmless = _is_label(_OTHER, name) or _is_label(_BUYER, name)
        colon = re.search(r"[:#]\s*$", name)
        words = [w for w in words if not (DATE.fullmatch(w) or MONEY.fullmatch(w) or US_ZIP.fullmatch(w) and not colon)]
        value = " ".join(words)
        digits, letters = sum(c.isdigit() for c in value), sum(c.isalpha() for w in words if colon or not w.isalpha() for c in w)
        long = digits >= 4 and digits + letters >= 6 if colon else digits >= 7 or digits >= 6 and digits + letters >= 8
        amount = MONEY_WITHOUT_CENTS.fullmatch(value) and not (colon and NINE_DIGITS.fullmatch(value))
        if long and not harmless and not amount and part[match.start() - 1:match.start()] != "+":
            yield value


def candidates(text: str):
    """(value, has a tax ID label) for every number that is, or may be, the vendor's tax ID."""
    lines = [_segments(line) for line in plain(text).splitlines()]
    lines = [line for line in lines if line]
    for row, line in enumerate(lines):
        is_item = sum(bool(MONEY.fullmatch(text.strip("$€£ " + ascii_uppercase))) for _, text in line) >= 2  # a row of the item table
        for n, (column, part) in enumerate(line):
            labels, rest = list(LABEL.finditer(part.lower())), part
            for label, following in zip(labels, [*labels[1:], None]):
                before = part[:label.start()].lower()
                if BUYER.search(before):
                    continue
                sure = bool(label["named"] or label["id"])
                value = part[label.end():following.start() if following else None]
                if not following and not re.search(r"\w", value) and len(before.split()) <= 3:
                    # The value is in the next column or below the label.
                    below = min(lines[row + 1], key=lambda s: abs(s[0] - column))[1] if row + 1 < len(lines) else ""
                    value = next((v for v in (line[n + 1][1] if n + 1 < len(line) else "", below) if _number(v, sure)), "")
                    if LABEL.search(value.lower()):
                        continue  # it has its own label
                found = _number(value, sure)
                if found:
                    rest = rest.replace(found, ";")
                    yield found, True
            if is_item and not NUMBER.fullmatch(part) and not re.search(r"[:#]", part):
                continue
            header = min(lines[row - 1], key=lambda s: abs(s[0] - column))[1][-60:].lower() if row else ""
            for found in _unlabelled(rest, header):
                yield found, False


def tax_id_problems(tax_id: str, text: str, buyer_tax_id: str = "", known=()) -> list[str]:
    """known: other values of the invoice (its number, its amounts), which are not a second tax ID."""
    wanted, ignored = key(tax_id), [key(v) for v in (buyer_tax_id, *known)]
    labelled, others = False, []
    for value, has_label in candidates(text):
        if is_same(value, wanted):
            labelled = labelled or has_label and wanted not in ignored
        elif not RATE_CODE.fullmatch(value) and not any(is_same(value, i) for i in ignored) and value not in others:
            others.append(value)
    out = [] if labelled else ["vendor tax ID is not next to a tax ID label"]
    if others:
        out.append(f"another number may be the vendor tax ID: {', '.join(others)}")
    return out
