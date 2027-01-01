"""Roles, as rules that recognise job titles. Used both to find jobs and to tell which of the person's roles a job is.

A family is [name, regex, strength]: the regex is matched against the title in lowercase without accents, and only uses what both
Python and DuckDB understand (no lookaheads). strength 1 means a title that matches is exactly the role asked for; a broad
family such as "Sales" is less.
"""

import re
import unicodedata
from functools import lru_cache
from itertools import permutations
from pathlib import Path

SHARED = Path(__file__).resolve().parent.parent / "shared"

# The seven offered to everyone first, whatever the CV says. In the main languages employers write titles in.
CLASSIC = [
    (
        "Sales",
        r"\b(sales|account (executive|manager)|business development|vendedor|vendedora|ventas|comercial|commercial|vente|vendeur|"
        r"vendeuse|vertrieb|vertriebs\w*|verkauf\w*|verkaufer\w*|venditore|vendite|commerciale|vendas|verkoop\w*|verkoper)\b",
    ),
    (
        "Marketing",
        r"\b(marketing|\w*marketing|brand|content|seo|sem|social media|growth (marketing|manager|hacker|lead|strategist)|copywriter|community manager|mercadotecnia|"
        r"communications?|comunicacion|comunicazione|kommunikation)\b",
    ),
    (
        "Customer service",
        r"\b(customer (service|support|success|care|experience)|client (service|services|support|success|advisor)|support agent|"
        r"call cent(er|re)|atencion al cliente|servicio al cliente|service client|conseiller client\w*|kundenservice|"
        r"kundenbetreu\w*|kundenberat\w*|assistenza clienti|servizio clienti|apoio ao cliente|klantenservice)\b",
    ),
    (
        "Finance and accounting",
        r"\b(account(ant|ing|s payable|s receivable)|financ\w*|controller|controlling|audit\w*|bookkeep\w*|payroll|"
        r"treasury|tax|contab\w*|tesorer\w*|comptab\w*|buchhalt\w*|\w*buchhalter\w*|steuer\w*|boekhoud\w*|auditor\w*)\b",
    ),
    (
        "Software development",
        r"\b(software|developer|full.?stack|front.?end|back.?end|devops|programmer|web development|desarrollador\w*|"
        r"programador\w*|developpeu\w*|\w*entwickler\w*|sviluppator\w*|ontwikkelaar|(cloud|platform|mobile|ios|android|"
        r"python|java) engineer)\b",
    ),
    (
        "Healthcare",
        r"\b(nurs\w*|registered nurse|rn|healthcare|care (assistant|worker)|caregiver|clinical|physician|doctor|therapist|"
        r"physiotherap\w*|pharmac\w*|enfermer\w*|medic[oa]s?|auxiliar de geriatria|sanitari\w*|infirmi\w*|aide.soignant\w*|"
        r"pflege\w*|\w*pfleger\w*|arzt|arztin|infermier\w*|fisioterap\w*|enfermeir\w*|verpleegkundig\w*)\b",
    ),
    (
        "Operations and logistics",
        r"\b(operations?|logisti\w*|warehouse|supply chain|procurement|purchasing|buyer|driver|fulfil?ment|"
        r"operaciones|almacen|compras|mozo|conductor\w*|exploitation|entrepot|magasinier\w*|chauffeur\w*|lager\w*|"
        r"einkauf\w*|fahrer\w*|magazzin\w*|operazioni|armazem|operacoes|inkoop\w*)\b",
    ),
]
EXACT, FROM_CV, BROAD = 1, 0.8, 0.7  # how closely a rule describes the role
SMALL = {
    "the",
    "and",
    "of",
    "to",
    "in",
    "for",
    "de",
    "del",
    "la",
    "el",
    "en",
    "y",
    "et",
    "und",
    "du",
    "des",
    "le",
    "e",
    "di",
    "da",
    "do",
    "a",
    "or",
    "role",
    "roles",
    "job",
    "jobs",
}


def plain(s):
    return "".join(c for c in unicodedata.normalize("NFD", (s or "").lower()) if not unicodedata.combining(c))


def stem(w):
    """The word and its forms by number and gender: camarero/a, nurses, Ingenieurin. Not a neighbour: "enfermera" is a nurse,
    "enfermería" is often an assistant."""
    if len(w) >= 6:
        w = re.sub(r"(?:[aoe]s?|s)$", "", w)
    return re.escape(w) + (r"(?:[aoe]s?|e?s|in|innen|ing)?" if len(w) >= 4 else "")


def phrase_regex(phrase):
    """'data analyst' also finds 'Analyst, Data'. None when there is nothing to look for."""
    words = [w for w in re.findall(r"[^\W_]+(?:[+#]+)?", plain(phrase)) if w not in SMALL][:4]
    if not words:
        return None
    orders = permutations(words) if len(words) <= 3 else [words]
    end = lambda w: "" if w[-1] in "+#" else r"\b"  # noqa: E731  no word boundary after C++ or C#
    return "|".join(".*".join(r"\b" + (re.escape(w) if w[-1] in "+#" else stem(w)) + end(w) for w in o) for o in orders)


def usable(rx):
    """Can both engines read it, and does it say something? Regexes from a CV are written by a model."""
    try:
        return bool(rx) and not re.search(r"\(\?[=!<P]|\\[1-9]", rx) and not re.search(rx, "")
    except re.error:
        return False


def family(role, from_cv=(), terms=()):
    """The rule for one role the person asked for. from_cv: the CV's own families; terms: other names of the role."""
    key = plain(role).strip()
    if hit := next((f for f in from_cv if plain(f[0]).strip() == key), None):
        return [role, plain_regex(hit[1]), FROM_CV]
    if hit := next((c for c in CLASSIC if plain(c[0]) == key), None):
        return [role, hit[1], BROAD]
    rules = [r for r in map(phrase_regex, [role, *terms]) if r]
    return [role, "|".join(dict.fromkeys(rules)), EXACT] if rules else None


def same_job(role, names):
    """The other names of a role, without those that belong to another field ("Operations Manager" for a production manager).
    A field counts as the role's own when its name says so, or when most of the names do: "chofer" isn't in the rules, "driver" is."""
    fields = lambda s: {n for n, rx in CLASSIC if re.search(rx, plain(s))}  # noqa: E731
    found = [(n, fields(n)) for n in names]
    own = fields(role) | {f for f in {f for _, fs in found for f in fs} if 2 * sum(f in fs for _, fs in found) > len(found)}
    return [n for n, fs in found if fs <= own]


def plain_regex(rx):
    """Titles are compared without accents, so the rule must not have any either. Its case stays: \\W is not \\w."""
    out = "".join(c for c in unicodedata.normalize("NFD", rx) if not unicodedata.combining(c))
    return out if usable(out) else rx


# words that many different jobs share: on their own they don't say which job a title is
SHARED_WORDS = {
    *("consu", "assoc", "asoci", "advis", "advic", "repre", "execu", "manag", "geren", "agent", "speci", "espec", "offic", "repon"),
    *("conse", "berat", "leade", "assis", "asist", "coord", "exper", "profe", "busin", "progr", "respo", "direc", "membe", "teaml"),
}
SELLING = CLASSIC[0][1]
# "Sales data analyst" and "Commercial operations" are about sales, but the job is another one
ABOUT_SALES = r"\b(analy\w*|anali\w*|data|datos|daten\w*|donnees|intelligence|operations?|operaciones|finance|controller|controlling|recruit\w*|accounting)\b"


def stems(s):
    return {w[:5] for w in re.findall(r"[^\W_]+", plain(s)) if w not in SMALL}


def belongs(title, fam):
    """Whether a role's rule really recognises this title. The rules written from a CV are wide ("consult|associate"): a shared
    word such as "associate" is not enough unless it is part of the role's own name."""
    name, rx, strength = fam[0], fam[1], fam[2] if len(fam) > 2 else 0
    said = [m.group() for m in re.finditer(rx, plain(title))]
    if strength != FROM_CV:
        return bool(said)
    return any(stems(s) - SHARED_WORDS or stems(s) & stems(name) or not stems(s) for s in said)


def unasked(title, families):
    """True for a sales job when the person chose no sales role. Sales titles borrow the words of other fields ("Sales
    consultant", "Business development associate"), so they get into searches that never asked for them."""
    t = plain(title)
    if not families or not re.search(SELLING, t) or re.search(ABOUT_SALES, t):
        return False
    for f in families:
        name, rx, strength = f[0], f[1], f[2] if len(f) > 2 else 0
        if re.search(SELLING, plain(name)):
            return False
        named = stems(name)
        if strength == FROM_CV:
            if named - SHARED_WORDS and named <= stems(t):
                return False
        elif any(stems(m.group()) - SHARED_WORDS for m in re.finditer(rx, t)):
            return False
    return True


@lru_cache(maxsize=1)
def titles():
    path = SHARED / "roles.tsv"
    names = [l for l in path.read_text(encoding="utf-8").splitlines() if l and l[0] != "#"] if path.exists() else []
    return [(plain(n), n) for n in names]


def search(q, most=8):
    """Titles employers use now that contain every word typed; those that start with it first."""
    q = plain(q).strip()
    if len(q) < 2:
        return []
    words = q.split()
    hits = [(k, n) for k, n in titles() if all(re.search(r"\b" + re.escape(w), k) for w in words)]
    return [n for _, n in sorted(hits[:200], key=lambda h: not h[0].startswith(q))][:most]  # sorted() keeps the most used first
