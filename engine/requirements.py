"""What a job ad asks for, compared with what a CV shows. Local text rules only: no paid calls, no model.

  python engine/requirements.py --person <slug>            -> summary over data/raw.json
  python engine/requirements.py --person <slug> --job <id> -> one job, item by item

compare(job, cv) returns {"status", "met", "total", "items": [...], "unchecked": [...]}. Each item is one requirement:
  kind    skill | years | language | degree
  must    False when the ad calls it a plus / nice to have
  status  met | close (a related tool, or one year short) | missing | unclear
  ask     the ad's own line, so every verdict can be checked by eye
"met of total" counts must-haves only. Lines the rules cannot check (soft skills, unusual requirements) go to
"unchecked" and never count for or against. This is NOT a chance of being hired.
"""

import re
from collections import Counter

import skills as known

LANG_NAMES = {
    "en": "english|inglés|ingles|anglais|englisch|englischkenntnisse|inglese|inglês|engels",
    "es": "spanish|español|espanol|castellano|espagnol|spanisch|spagnolo|espanhol|spaans",
    "fr": "french|français|francais|francés|frances|französisch|francese|francês|frans",
    "de": "german|deutsch|deutschkenntnisse|alemán|aleman|allemand|tedesco|alemão|duits",
    "nl": "dutch|nederlands|neerlandés|néerlandais|holandés|niederländisch",
    "pt": "portuguese|português|portugues|portugués|portugais",
    "it": "italian|italiano|italien|italienisch",
    "pl": "polish|polski|polaco|polnisch",
    "sv": "swedish|svenska|sueco",
    "da": "danish|dansk|danés",
    "no": "norwegian|norsk|noruego",
    "fi": "finnish|suomi",
    "cs": "czech|čeština",
    "ro": "romanian|română",
    "hu": "hungarian|magyar",
    "el": "greek|ελληνικά",
    "tr": "turkish|türkçe",
    "ru": "russian|русский",
    "uk": "ukrainian",
    "ar": "arabic|árabe|arabe",
    "he": "hebrew",
    "hi": "hindi",
    "zh": "chinese|mandarin|cantonese|中文",
    "ja": "japanese|日本語",
    "ko": "korean|한국어",
    "ca": "catalan|català|catalán",
    "eu": "basque|euskera",
    "gl": "galician|galego",
}
# "Polish" is a verb and "German market" is not a language need, so a language counts only next to one of these.
LANG_CUE = (
    r"fluen|native|bilingual|proficien|language|speak|spoken|written|verbal|\b[abc][12]\b|command of|business[- ]level|"
    r"mother tongue|working knowledge|idioma|nivel|fluid|nativ|dominio|hablad|escrit|biling|langue|courant|maîtrise|"
    r"parl|écrit|sprach|fließend|kenntnisse|verhandlungssicher|muttersprach|wort und schrift|fluente|lingua|"
    r"conoscenza|taal|vloeiend|beheersing|\blevel\b"
)

# (label, family, regex). A family groups tools that stand in for each other: having one makes the others "close".
# Plain text matches in any case; labels in CASED need their capital letter (Excel the program, not "excel at").
SKILLS = [
    ("Excel", "sheets", r"(?:MS |Microsoft )?Excel(?! (?:in|at)\b)|spreadsheets?|Google Sheets|hojas de cálculo"),
    ("PowerPoint", "slides", r"power ?point|google slides|keynote"),
    (
        "Microsoft Office",
        "office",
        r"(?:ms|microsoft) ?office|office 365|microsoft 365|office suite|paquete office|ofimátic\w+|pack office|ms-office\w*|google workspace|g suite",
    ),
    ("Power BI", "bi", r"power ?bi"),
    ("Tableau", "bi", r"tableau"),
    ("Looker", "bi", r"looker(?: studio)?|data studio"),
    ("Qlik", "bi", r"qlik\w*"),
    ("Metabase", "bi", r"metabase"),
    ("BI tools", "bi", r"bi tools?|business intelligence|data visuali[sz]ation|visualización de datos|dashboard\w*|cuadros de mando"),
    ("SQL", "sql", r"(?:my|postgre|t-|pl/)?sql"),
    ("Python", "code_data", r"python"),
    ("R", "code_data", r"R(?![&'’.+-])"),
    ("dbt", "data_eng", r"dbt"),
    ("Snowflake", "warehouse", r"snowflake(?! schema)"),
    ("BigQuery", "warehouse", r"big ?query"),
    ("Databricks", "warehouse", r"databricks"),
    ("Airflow", "data_eng", r"airflow"),
    ("Spark", "data_eng", r"(?:py|apache )?spark"),
    ("ETL", "data_eng", r"etl|elt|data pipelines?"),
    (
        "Data analysis",
        "analysis",
        r"data[- ]analy\w+|analy[sz]ing data|data and business analysis|análisis de datos|analyse de données|datenanaly\w+|analisi dei dati",
    ),
    ("Statistics", "analysis", r"statistic\w*|estadístic\w*|econometrics?"),
    ("Machine learning", "ml", r"machine learning|aprendizaje automático|scikit-learn|tensorflow|pytorch"),
    (
        "Workflow automation",
        "auto",
        r"power automate|zapier|n8n|make\.com|rpa|uipath|workflow automations?|process automation|automation tools?|automatización de procesos",
    ),
    ("Salesforce", "crm", r"salesforce|sfdc"),
    ("HubSpot", "crm", r"hubspot"),
    ("Pipedrive", "crm", r"pipedrive"),
    ("Dynamics 365", "crm", r"dynamics (?:365|crm|nav)|(?:ms|microsoft) dynamics"),
    ("CRM", "crm", r"crms?(?: systems?| tools?)?"),
    ("SAP", "erp", r"sap(?: \w*hana)?"),
    ("NetSuite", "erp", r"netsuite"),
    ("Oracle", "erp", r"oracle"),
    ("ERP", "erp", r"erps?"),
    ("Jira", "pm_tool", r"jira|confluence"),
    ("Notion", "pm_tool", r"notion"),
    ("Asana", "pm_tool", r"asana|trello|monday\.com|clickup"),
    (
        "Agile / Scrum",
        "agile",
        r"agile (?:/ ?scrum|method\w*|framework\w*|teams?|development|ways|practices|environments?|working|delivery|projects?|principles)|scrum|kanban|metodolog\w+ [aá]gil\w*",
    ),
    ("Project management", "pm", r"project[- ]management|managing projects|gestión de proyectos|gestion de projets?|projektmanagement|pmp|prince2"),
    ("Lean / Six Sigma", "lean", r"six sigma|lean manufacturing|lean management|kaizen"),
    (
        "Supply chain / logistics",
        "supply",
        r"supply chain|logistics|logística|logistique|logistik|procurement|(?<!data )warehousing|warehouse (?:management|operations|experience)|inventory management",
    ),
    ("Financial modelling", "finance", r"financial model\w*|modelización financiera|valuation|dcf"),
    (
        "Accounting",
        "accounting",
        r"accounting(?! (?:system|software|tool|package)s?)|contabilidad|comptabilité|buchhaltung|contabilità|bookkeeping|ifrs|gaap|month-end clos\w+",
    ),
    ("Audit", "accounting", r"(?:external|internal|financial|statutory|senior) audit\w*|auditing|audit (?:experience|firm)|auditoría"),
    ("Tax", "accounting", r"tax(?:ation)?|fiscalidad|steuerrecht"),
    ("Budgeting / forecasting", "finance", r"budgeting|(?<!production )(?<!demand )forecasting|fp&a|presupuest\w+"),
    ("ACCA / CPA / CFA", "fin_cert", r"acca|cpa|cfa|cima"),
    (
        "Sales experience",
        "sales",
        r"(?:b2b |saas |inside |direct |consultative )?sales (?:experience|role|background|environment)|experience (?:in|with) (?:b2b |saas |direct )?(?:sales|selling)(?! (?:tools?|data|teams?|operations|ops))|cold[- ]calling|prospecting|lead generation|experiencia (?:en ventas|comercial)|vertriebserfahrung|expérience commerciale",
    ),
    ("Account management", "sales", r"account management|key accounts?|customer success|gestión de cuentas"),
    ("Customer service", "service", r"customer (?:service|support|care)|atención al cliente|service client|kundenservice|kundenbetreuung"),
    ("Consulting", "consulting", r"(?:strategy |management )?consult(?:ing|ancy|oría)|consultor[ia]?|beratung"),
    ("Digital marketing", "marketing", r"digital marketing|marketing digital|google ads|meta ads|ppc|paid (?:media|social|search)|performance marketing"),
    ("SEO", "marketing", r"seo|sem"),
    ("Google Analytics", "web_an", r"google analytics|ga4"),
    ("Social media", "marketing", r"social media|redes sociales|community management"),
    ("Content / copywriting", "content", r"copywriting|content (?:creation|marketing|writing)|redacción"),
    ("Market research", "research", r"market research|estudios? de mercado|investigación de mercados?|competitive analysis"),
    ("Figma", "design", r"figma"),
    ("Adobe Creative Suite", "design", r"photoshop|illustrator|indesign|adobe (?:creative|cc)\w*|premiere"),
    ("UX design", "ux", r"ux(?:/ui)?(?!-friendly)|user research|user experience design|wireframes?"),
    ("AutoCAD / CAD", "cad", r"auto ?cad|solidworks|catia|revit|cad"),
    ("Recruitment", "hr", r"recruit(?:ment|ing) experience|talent acquisition|selección de personal|experience in (?:recruitment|hr)"),
    ("Payroll", "hr", r"payroll|nóminas?|lohnabrechnung"),
    ("Labour law", "law", r"labou?r law|employment law|derecho laboral|arbeitsrecht"),
    ("GDPR / compliance", "law", r"gdpr|rgpd|regulatory compliance|compliance (?:experience|frameworks?|regulations?|officer)|kyc|aml"),
    ("Contract law", "law", r"contract (?:law|drafting|negotiation)|commercial law"),
    ("Git", "git", r"git(?:hub|lab)?"),
    ("JavaScript / TypeScript", "web", r"javascript|typescript|node\.?js"),
    ("React / front-end", "web", r"react(?:\.?js)?|vue(?:\.?js)?|angular|html5?|css3?"),
    ("Java", "backend", r"java"),
    ("Kotlin", "backend", r"kotlin"),
    ("C++", "sys", r"c\+\+"),
    ("C# / .NET", "backend", r"c#|\.net"),
    ("Go", "backend", r"Go(?:lang)?(?=[,/;)]| (?:or|and|programming|services)\b)|Golang"),
    ("Rust", "sys", r"Rust"),
    ("PHP", "backend", r"php|laravel"),
    ("Ruby", "backend", r"ruby(?: on rails)?"),
    ("Cloud (AWS / Azure / GCP)", "cloud", r"aws|azure|gcp|google cloud|amazon web services"),
    ("Docker / Kubernetes", "devops", r"docker|kubernetes|k8s"),
    ("Terraform", "devops", r"terraform"),
    ("CI/CD", "devops", r"ci/cd|jenkins"),
    ("Linux", "linux", r"linux|unix"),
    ("APIs", "api", r"(?:rest(?:ful)? )?apis?|graphql"),
    ("LLMs / generative AI", "llm", r"llms?|generative ai|genai|prompt engineering|chatgpt|langchain"),
    ("Driving licence", "drive", r"driv(?:ing|er['’]?s?) licen[cs]e|carn[eé]t? de conducir|permis b|führerschein|patente b|rijbewijs"),
    ("Nursing registration", "nurse", r"registered nurse|nmc (?:pin|registration)|enfermer[ií]a|pflegefachkraft"),
    ("First aid", "firstaid", r"first aid|primeros auxilios"),
    ("Food hygiene", "food", r"food (?:hygiene|safety)|haccp|manipulador de alimentos"),
    ("Teaching qualification", "teach", r"qts|pgce|teaching (?:qualification|certificate)|tefl|celta"),
]
CASED = {"Excel", "R", "Go", "Rust"}
IMPLIES = {
    "Microsoft Office": ["Excel", "PowerPoint"],
    "Power BI": ["BI tools"],
    "Tableau": ["BI tools"],
    "Looker": ["BI tools"],
    "Qlik": ["BI tools"],
    "Salesforce": ["CRM"],
    "HubSpot": ["CRM"],
    "Pipedrive": ["CRM"],
    "Dynamics 365": ["CRM"],
    "SAP": ["ERP"],
    "NetSuite": ["ERP"],
    "Oracle": ["ERP"],
    "Statistics": ["Data analysis"],
    "Excel": [],
}
SKILL_RX = [(label, fam, re.compile(r"(?<![\w&])(?:%s)(?!\w)" % rx, 0 if label in CASED else re.I)) for label, fam, rx in SKILLS]
FAMILY = {label: fam for label, fam, _ in SKILLS}

NEED_HEAD = (
    r"requir|we expect|also need|stand out|requisit|qualific|qualifik|looking for|buscamos|about you|who you are|you(?:'ll| will)? (?:need|bring|have)|you bring|"
    r"we(?:'d| would) love|must[- ]have|your (?:profile|background|skills|experience)|candidate profile|profil|perfil|prerequisit|"
    r"what it takes|to succeed|mitbring|bringst|recherch|essential|skills|imprescindible|necesitas|experience|esperamos|"
    r"is this you\b|(?:also|you) bring|\btalent(?:s|en)\b|heb je\b|beschik je|"
    r"criteria|jouw|wie ben jij|cosa cerchiamo|competenze|conocimientos|formación|education"
)
NICE = (
    r"nice[- ]to[- ]have|\bplus\b|\bbonus\b|preferred|preferabl|desirable|desired|advantage|\basset\b|ideally|beneficial|optional|"
    r"not (?:essential|required|mandatory|a must)|valorable|valorar|se valora|deseable|preferible|von vorteil|wünschenswert|idealerweise|"
    r"\bun plus\b|un atout|idéalement|apprécié|preferibil|gradit|\bpr[eé]\b|gewenst|diferencial|welcome|helpful|\bhelps\b|\bventaja\b|valorizad|highly valued|would be great"
)
OTHER_HEAD = (
    r"offer|ofrec|benefit|perk|why (?:join|you|work)|respons|what you(?:'ll| will) (?:do|be|own|get|learn)|you will do|your (?:role|mission|tasks|impact)|"
    r"\brole\b|contribute|with us|join us|about (?:us|the (?:role|company|team|job))|who we are|funciones|tareas|misión|missions?\b|aufgaben|wir bieten|bieten|"
    r"nous offrons|avantages|salary|compensation|conditions|location|how to apply|process|equal|diversity|privacy|our (?:culture|values|company)|"
    r"sobre nosotros|über uns|company|day[- ]to[- ]day|note|beneficios|what we do|apply|scope|duties|taken|aanbod|cosa offriamo|offriamo|attività"
)
NEED_LINE = (
    r"requir|must have|you have|you've|experience (?:in|with|of|as)|years?['’]? (?:of )?|proficien|knowledge of|familiar|fluen|degree|"
    r"background in|strong \w+ skills|expertise|ability to|experiencia|conocimiento|dominio|titulaci|grado en|años|erfahrung|kenntnisse|"
    r"studium|expérience|maîtrise|diplôme|esperienza|laurea|ervaring|buscamos|graduad|benötigt|sprachniveau|beheersing|achtergrond|vereist"
)
NUM = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "ten": 10,
    "dos": 2,
    "tres": 3,
    "cinco": 5,
    "zwei": 2,
    "drei": 3,
    "fünf": 5,
    "deux": 2,
    "trois": 3,
    "cinq": 5,
    "twee": 2,
    "drie": 3,
    "vijf": 5,
}
BOILERPLATE = (
    r"\brace\b|religion|equal opportunit|applicants will|without regard|convenio colectivo|have trusted|discriminat|"
    r"^whether it's .*\bour\b|kollektivvertrag|mindestentgelt|bewerber:innen-auszug|^focus on:|\bteam is responsible for\b|^mehr infos|^more info|interest in|willing\w* to learn|years? (?:as|of being) (?:a|the) (?:leader|company)"
)
# skills named in passing: "from logistics to spreadsheets", "the three of us came from sales", "here, you get to ..."
PASSING = re.compile(r"\bfrom (?:\w+ ){1,3}to \w+", re.I)
# a line that says one of these is about something else as a whole
ABOUT_OTHERS = re.compile(
    r"\b(?:of us (?:came|come)|our (?:team|founders?) (?:came|comes?)) from\b|\byou(?:'ll| will)? get (?:access )?to\b|\byou (?:don't|do not|won't) need (?!to\b)|\beven if you(?:'ve| have)? never\b",
    re.I,
)
YEARS = re.compile(
    r"(?<![\w.,])(\d{1,2}|%s)\s*(?:\+|plus)?\s*(?:(?:-|–|—|to|a|bis|tot|à|or|y)\s*(?:\d{1,2}|%s)\s*\+?\s*)?"
    r"(?:years?|yrs?|años?|ans|jahren?|anni|anos|jaar)\b" % ("|".join(NUM), "|".join(NUM)),
    re.I,
)
NOT_MY_YEARS = (
    r"\bup to \d|\bhasta \d|founded|we have|we've|our (?:company|team)|years old|years of age|over the (?:last|past)|years in business|years of history|history of|year contract|leader in|is a (?:company|leading)|with \+\d+ years|"
    r"fixed[- ]term|within \d|in the next|last \d|past \d|first \d|vesting|working permit|visa|residen|graduat\w+ (?:in|within)|años de edad|garantía|befristet|fixed term|annual leave|holidays?\b|continuous service|length of service|days (?:off|leave)|pension"
)
EXP_WORD = r"experien|erfahrung|expérience|esperienz|ervaring|track record|worked|working|background|\bin (?:a|an)\b|as an?\b|\bin\b|\bof\b|\bde\b|\ben\b"
DEGREE = [
    ("PhD", 4, r"ph\.?d\b|doctorate|doctorado|promotion in"),
    (
        "Master's degree",
        3,
        r"master['’]s|masters\b|master (?:degree|in\b|or\b)|mestrado|(?:bachelor|grado|licence)\w*(?:['’]s)?[ /,o]+(?:r )?master|\bmsc\b|\bmba\b|máster|bac ?\+ ?5|m\.sc|diplôme d['’]ingénieur|laurea magistrale",
    ),
    (
        "Bachelor's degree",
        2,
        r"bachelor\w*(?:['’]s)?|\bdegree\b|\bbsc\b|\bba/bs\b|b\.sc|undergraduate|university (?:education|graduate)|grado (?:en|universitario)|"
        r"titulaci[oó]n universitaria|licenciatura|licenciad|diplomad|graduad[oa] en|studium|hochschulabschluss|bac ?\+ ?[34]|laurea|\bhbo\b|\bwo[- ]niveau",
    ),
]
# short forms people write on a CV; too loose for an ad ("Scrum Master", "licence to operate")
CV_DEGREE = [
    ("", 3, r"\bmaster\b|\bm\.?tech\b|\bm\.?eng\b|\bm\.?a\.?(?= |,|$)|\bmagister\b|\bmestre\b|\blaurea magistrale\b|\bdipl\.-ing"),
    ("", 2, r"\bb\.?tech\b|\bb\.?eng\b|\bb\.?com\b|\bb\.?a\.?(?= |,|$)|\bllb\b|\blicence\b|\bbacharel\w*|\bgrado\b|\blicenciatura\b"),
]
RELATED = (
    r"related|similar|equivalent|relevant|any (?:field|discipline)|or other|comparable|quantitative|afin|similares|relacionad|vergleichbar|"
    r"équivalent|affini|etc"
)
FIELDS = {
    "business": r"business|\bade\b|administraci[oó]n|management|\bbwl\b|betriebswirt|wirtschaft|commerce|empresa|gestion|économi|gestionale",
    "economics": r"economic|econom[ií]a|finance|finanz|volkswirt",
    "data": r"data|statisti|mathemat|matemátic|estadístic|analytics",
    "computer science": r"computer science|informátic|informatik|informatique|software|\bstem\b",
    "engineering": r"engineer|ingenier|ingénieur|ingegner|\bstem\b",
    "law": r"\blaw\b|derecho|\bjura\b|\bdroit\b|giurisprudenza|\blegal\b",
    "politics": r"politic|international relations|public policy|social sciences",
    "marketing": r"marketing|communicat|comunicaci|journalis|periodis",
    "psychology / HR": r"psycholog|psicolog|human resources|recursos humanos|relaciones laborales",
    "health": r"nursing|medicine|pharmac|biolog|enfermer|life science|chemi",
    "design": r"\bdesign\b|architect|arquitect",
    "accounting": r"accounting|contab|buchhalt",
    "education": r"pedagog|teaching|magisterio",
}
AD_LANG = {
    "de": r"\b(und|wir|für|mit|deine|unser|erfahrung|kenntnisse|oder|bei)\b",
    "nl": r"\b(jij|wij|voor|ervaring|kennis|onze|bent|werkzaamheden|een|het)\b",
    "it": r"\b(della|sono|nella|degli|delle|siamo|esperienza|che|gli|di)\b",
    "pt": r"\b(você|não|para|uma|dos|nossa|experiência|em|são|com)\b",
    "fr": r"\b(nous|vous|les|des|une|dans|notre|votre|avec|pour)\b",
    "es": r"\b(los|las|una|para|con|nuestro|experiencia|del|por|que)\b",
}
LANG_LABEL = {c: n.split("|")[0].title() for c, n in LANG_NAMES.items()}


# a job someone has held says more than the words "experience in ..."
CV_TITLES = [
    (
        "Sales experience",
        r"\b(?:account executive|sales (?:representative|manager|executive|associate|director|consultant|development)|[sb]dr|key account manager|"
        r"comercial|vendedora?|ejecutiv[oa] de ventas|vertriebs\w*|commercial[e]? (?:btob|terrain|sédentaire)|venditore)\b",
    ),
    ("Account management", r"\b(?:key )?account manager\b|customer success manager"),
    ("Accounting", r"\b(?:accountant|contable|contadora?|buchhalter\w*|comptable|contabile|bookkeeper)\b"),
    ("Customer service", r"\b(?:customer (?:service|support) \w+|atención (?:al público|telefónica)|receptionist|recepcionista|réceptionniste)\b"),
    ("Project management", r"\bproject manager\b|jefe de proyecto|chef de projet|projektleiter\w*|project lead"),
    ("Recruitment", r"\b(?:recruiter|talent acquisition \w+)\b"),
    ("Consulting", r"\bconsultant\b|\bconsultora?\b|\bberater\w*"),
]


def cv_facts(cv, profile):
    """What the CV shows. cv is cv_base.json, profile is profile.json; only the wording of the CV is used, never contact details."""
    parts, edu = [], []

    def walk(o, into):
        if isinstance(o, dict):
            for k, v in o.items():
                if k not in ("id", "type", "right", "sub_right", "sub_style"):
                    walk(v, into)
        elif isinstance(o, list):
            for v in o:
                walk(v, into)
        elif isinstance(o, str):
            into.append(re.sub(r"<[^>]+>", "", o))

    for s in cv.get("sections", []):
        got = []
        walk(s, got)
        parts += got
        if re.search(r"educa|formaci|formation|ausbildung|studi|academic|istruzione", (s.get("id", "") + " " + s.get("title", "")).lower()):
            edu += got
    text = "\n".join(parts)
    skills = {label for label, _, rx in SKILL_RX if rx.search(text)}
    skills |= {label for label, rx in CV_TITLES if re.search(rx, text, re.I)}
    skills |= {i for s in list(skills) for i in IMPLIES.get(s, [])}
    etext = " \n".join(edu)
    level = max([n for _, n, rx in DEGREE + CV_DEGREE if re.search(rx, etext, re.I)] or [0])
    letters = re.findall(r"[^\W\d_]", text)
    latin = sum(c < "\u0250" for c in letters) > 0.7 * len(letters) if letters else False
    return {
        "readable": latin,
        "skills": skills,
        "text": text,
        "languages": set(profile.get("languages") or []),
        "years": profile.get("years_experience") or 0,
        "degree": level,
        "fields": {f for f, rx in FIELDS.items() if re.search(rx, etext, re.I)},
    }


def _states_something(line):
    low = line.lower()
    return bool(
        YEARS.search(low)
        or any(rx.search(line) for _, _, rx in SKILL_RX)
        or any(re.search(rx, low) for _, _, rx in DEGREE)
        or any(re.search(r"\b(%s)\b" % n, low) for n in LANG_NAMES.values())
    )


def clauses(line, must):
    """[(clause, must)]. "Fluent Dutch and English, German is a plus" is a must and a plus, not two pluses."""
    if not must or not re.search(NICE, line, re.I):
        return [(line, must)]
    out = []
    for inner in re.findall(r"\(([^()]*)\)", line):
        if re.search(NICE, inner, re.I) and not re.search(NICE, line.replace("(%s)" % inner, ""), re.I):
            return [(line.replace("(%s)" % inner, ""), True), (inner, False)]
    parts = re.split(r";\s*|\.\s+|,?\s+(?=(?:and |y |et |und )?(?:ideally|preferably|idealmente|preferiblemente|idéalement|idealerweise)\b)", line, flags=re.I)
    for p in parts:
        m = re.search(r",\s*(?:and |but |y |et |und )?(?=[^,]{2,60}$)", p)
        if (
            m
            and re.search(NICE, p[m.end() :], re.I)
            and not re.search(NICE, p[: m.start()], re.I)
            and re.search(r"fluen|native|prerequisite|required|must|\byears\b|\b[bc][12]\b", p[: m.start()], re.I)
        ):
            out += [(p[: m.start()], True), (p[m.end() :], False)]
        else:
            out.append((p, not re.search(NICE, p, re.I)))
    return [c for c in out if c[0].strip()]


def requirement_lines(desc):
    """[(line, must)] from the requirement sections, or from need-like sentences when the ad has no such section."""
    lines, mode, found = [], None, False
    for raw in (desc or "").replace("’", "'").split("\n"):
        s = raw.strip()
        if not s:
            continue
        bullet = bool(re.match(r"[-•*·–▪✓✔➡]", s))
        s = s.strip(" -•*·–▪✓✔➡\t")
        low = s.lower()
        head = not bullet and (
            len(s) < 60
            and not re.search(r"[.;,]$", s)
            and len(s.split()) <= (12 if re.search(r"what it takes|what we.{0,9}looking for", low) else 9)
            or s.endswith(":")
            and len(s) < 110
        )
        if head and not (mode in ("need", "nice") and not s.endswith(":") and _states_something(s)):
            if re.search(NICE, low) and not re.search(r"\d", low):
                mode = "nice"
                continue
            if re.search(OTHER_HEAD, low) and not re.search(
                r"requir|requisit|qualific|looking for|about you\b|we expect|also need|success|succeed|you(?:'ll| will)? (?:need|bring)", low
            ):
                mode = "other"
                continue
            if re.search(NEED_HEAD, low) and not YEARS.search(low):
                mode = "need"
                found = True
                continue
            if s.endswith((":", "?")) and mode != "need":
                mode = "other"
                continue
        lines.append((s, mode))
    out = []
    for s, mode in lines:
        for part in re.split(r"(?<=[.;!])\s+(?=[A-ZÁÉÍÓÚ¿])", s) if len(s) > 120 else [s]:
            low = part.lower()
            if re.search(BOILERPLATE, low):
                continue
            cue = re.search(NEED_LINE, low)
            strict = re.search(r"\b(required|requirement|must have|essential|imprescindible|mandatory|fluent|fluency)\b", low) or (
                YEARS.search(low) and re.search(r"experien", low)
            )
            if mode in ("need", "nice") or (not found and cue and mode != "other") or (found and strict and mode != "other"):
                if (
                    mode is None
                    and re.match(r"(we|our|at [A-Z]\w+|wir|unser\w*|nous|notre|somos|nuestr\w+|en [A-Z]\w+)\b", part, re.I)
                    or re.search(r"\bis an? [^.]*(company|leader|platform|firm)", low)
                ):
                    continue  # the company talking about itself
                out.append((part, mode != "nice"))
    return out


# "teams such as Sales and Account Management", "avec les équipes Customer Success": people you work with, not a skill to have
TEAMS = re.compile(r"\b(?:teams?|équipes?|equipos?|departments?|departamentos?|stakeholders|colleagues|abteilungen)\b[^.;:]{0,45}$", re.I)
TEAM_AFTER = re.compile(r"^[^.;:]{0,30}\b(?:teams?|departments?|stakeholders|colleagues)\b", re.I)
WITH = re.compile(r"\b(?:with|across|alongside|between|avec|entre|con|mit|support(?:ing)?|partner\w*)\b", re.I)
ROLE_FAMILIES = {"sales", "service", "marketing", "finance", "accounting", "supply", "hr", "law", "design", "ux"}
SUBJECTS = re.compile(
    r"\b(?:physics|mathematics|maths|econometrics|economics|computer science|engineering|statistics|quantitative finance|"
    r"mathematik|physik|informatik|matemáticas|física|informática|estadística|mathématiques|physique|statistiques)\b",
    re.I,
)


def _named_in_passing(said, start, end, fam):
    if fam in ("consulting", "marketing", "finance", "supply") and re.search(r"\b(?:student|studies|studying|studium|étudiant\w*|estudiante)\b", said, re.I):
        return True  # what you study, not what you have done
    if fam in ROLE_FAMILIES and WITH.search(said[:start]) and (TEAMS.search(said[:start]) or TEAM_AFTER.search(said[end:])):
        return True
    # a list of degree subjects: "Econometrics, Physics, Mathematics, Statistics"
    return fam == "analysis" and len({x.lower() for x in SUBJECTS.findall(said)}) >= 3


def _skill_items(line, must, facts):
    found = []
    if ABOUT_OTHERS.search(line):
        return found
    said = PASSING.sub(lambda m: " " * len(m.group()), line)  # blanked, so positions stay the same
    for label, fam, rx in SKILL_RX:
        m = rx.search(said)
        if m and not _named_in_passing(said, m.start(), m.end(), fam):
            found.append((m.start(), m.end(), label))
    found.sort()
    labels = [f[2] for f in found]
    # "CRM (Salesforce or HubSpot)", "BI tools such as Tableau": the general word is covered by the named tools
    if len(labels) > 1:
        fams = [FAMILY[x] for x in labels]
        found = [f for f in found if not (f[2] in ("CRM", "BI tools", "ERP", "Microsoft Office", "ETL") and fams.count(FAMILY[f[2]]) > 1)]
    groups = []
    for f in found:
        between = re.sub(r"and/or|y/o|e/o", "/", line[groups[-1][-1][1] : f[0]], flags=re.I) if groups else ""
        plain_or = (
            groups
            and re.fullmatch(r"[^.;:()]{0,40}", between)
            and "," in between
            and not re.search(r"\b(and|y|e|et|und|en)\b", between)
            and re.search(r"^(?:(?!\b(?:and|y|und|et)\b)[^.;:()])*\b(or|o|oder|ou|of)\b", line[f[0] :])
        )
        same = groups and FAMILY[groups[-1][-1][2]] == FAMILY[f[2]]
        either = groups and (
            plain_or
            or re.search(r"\b(or|o|oder|ou|of)\b|/", between)
            and len(between) < 40
            and not re.search(r"\b(and|y|und|et)\b", between)
            or same
            and len(between) < 25
            and re.search(r"such as|e\.g|like|como|similar|\bor\b|etc|\(|z\.b|/", line, re.I)
        )
        if either:
            groups[-1].append(f)
        else:
            groups.append([f])
    items = []
    for g in groups:
        names = list(dict.fromkeys(f[2] for f in g))
        if any(n in facts["skills"] for n in names):
            status = "met"
        elif "Microsoft Office" in names and facts["skills"] & {"Excel", "PowerPoint"}:
            status = "close"
        elif {FAMILY[n] for n in names} & {FAMILY[s] for s in facts["skills"]}:
            status = "close"
        else:
            status = "missing"
        items.append({"kind": "skill", "label": " or ".join(names), "must": must, "status": status, "ask": line})
    return items


def _line_items(line, must, facts, company=""):
    """Items in one ad line; every item keeps the whole line as its evidence. A company's own name is not a skill."""
    items = [
        i
        for part, m in clauses(line, must)
        for i in _clause_items(part, m, facts)
        if not (i["kind"] == "skill" and i["label"].lower() in company.lower().split())
    ]
    for i in items:
        i["ask"] = line
    return items


def _language_groups(langs, low):
    """[(position, code)] -> groups where one is enough. "Italian or French, and English" is [[it, fr], [en]]."""
    if re.search(r"\bone of\b|at least one|\banother\b", low):
        return [[c for _, c in langs]]
    groups = []
    for n, (pos, code) in enumerate(langs):
        between = low[langs[n - 1][0] : pos] if n else ""
        joined = re.search(r"\b(?:and|y|e|et|und|en|sowie|as well as|plus)\b|[&;.+]", between)
        rest = re.split(r"\b(?:and|y|et|und|sowie)\b", low[pos:])[0]
        comma_list = "," in between and re.search(r"\b(?:or|o|oder|ou|of)\b", rest)
        if n and not joined and (re.search(r"\b(?:or|o|oder|ou|of)\b|/", between) or comma_list):
            groups[-1].append(code)
        else:
            groups.append([code])
    return groups


def _clause_items(line, must, facts):
    low, items = line.lower(), []
    if not re.search(NOT_MY_YEARS, low):
        m = YEARS.search(low)
        if m and (re.search(EXP_WORD, low) or len(line) < 40):
            n = NUM.get(m.group(1)) or int(m.group(1))
            if 0 < n <= 15:
                have = facts["years"]
                items.append(
                    {
                        "kind": "years",
                        "label": f"{n}+ years of experience" if n > 1 else "1+ year of experience",
                        "years": n,
                        "must": must,
                        "status": "met" if n <= have else "close" if n <= have + 1 else "missing",
                        "ask": line,
                    }
                )
    langs = [(m.start(), c) for c, names in LANG_NAMES.items() for m in [re.search(r"\b(%s)\b" % names, low)] if m]
    sending_cv = re.search(r"\b(submit\w*|apply|application|cv|résumé|resume)\b", low) and not re.search(r"fluen|native|proficien", low)
    if langs and not sending_cv and (re.search(LANG_CUE, low) or len(line) < 45):
        for group in _language_groups(sorted(langs), low):
            hit = any(c in facts["languages"] for c in group)
            items.append(
                {
                    "kind": "language",
                    "label": " or ".join(LANG_LABEL[c] for c in group),
                    "codes": group,
                    "must": must,
                    "status": "met" if hit else "missing",
                    "ask": line,
                }
            )
    levels = [(label, n) for label, n, rx in DEGREE if re.search(rx, low)]
    if levels and not re.search(r"degree of|high degree", low):
        if len(levels) > 1 and not re.search(DEGREE[2][2].replace(r"\bdegree\b|", ""), low):
            levels = [x for x in levels if x[1] > 2]  # "Master's degree" is not also a bachelor's
        label, n = min(levels, key=lambda x: x[1])  # "Bachelor's or Master's": the lower one is enough
        fields = {f for f, rx in FIELDS.items() if re.search(rx, low)}
        if facts["degree"] < n:
            status = "missing"
        elif not fields or fields & facts["fields"] or re.search(RELATED, low):
            status = "met"
        else:
            status, label = "unclear", f"{label} in {' or '.join(sorted(fields))}"
        items.append({"kind": "degree", "label": label, "must": must, "status": status, "ask": line})
        return items  # the subjects in a degree line ("Statistics, Accounting") are not separate skills
    return items + _skill_items(line, must, facts)


def ad_language(desc):
    """Language the ad is written in, when it is clearly not English."""
    words = (desc or "").lower()[:2500]
    n = max(1, len(re.findall(r"\w+", words)))
    best = max(AD_LANG, key=lambda c: len(re.findall(AD_LANG[c], words)))
    return best if len(re.findall(AD_LANG[best], words)) / n > 0.08 else None


def compare(job, facts):
    """What the ad asks for and which of it the CV shows. Each ad is worked out once per CV: treat the result as read-only."""
    done, key = facts.setdefault("compared", {}), (job.get("company"), job.get("description"))
    if key not in done:
        done[key] = _compare(job, facts)
    return done[key]


def _compare(job, facts):
    desc = job.get("description") or ""
    if len(desc) < 200:
        return {"status": "no_text", "met": 0, "total": 0, "items": [], "unchecked": []}
    items, unchecked = {}, []
    for line, must in requirement_lines(desc):
        got = _line_items(line, must, facts, job.get("company") or "")
        if not got and len(line) > 12:
            unchecked.append(line)
        for it in got:
            key = (it["kind"],) if it["kind"] in ("years", "degree") and must else (it["kind"], it["label"])
            old = items.get(key)
            # keep one row per requirement: a must beats a plus, and the longest general experience asked wins
            if not old or it["must"] and not old["must"] or it["kind"] == "years" and it["must"] == old["must"] and it["years"] > old["years"]:
                items[key] = it
    written = ad_language(desc)
    if written and written not in facts["languages"] and not any(i["kind"] == "language" and i["must"] and written in i["codes"] for i in items.values()):
        items[("language", LANG_LABEL[written])] = {
            "kind": "language",
            "label": LANG_LABEL[written],
            "codes": [written],
            "must": True,
            "status": "missing",
            "ask": f"The ad is written in {LANG_LABEL[written]}",
        }
    rows = list(items.values())
    alone = {i["label"] for i in rows if i["kind"] == "skill" and i["must"] and " or " not in i["label"]}
    rows = [i for i in rows if not (i["kind"] == "skill" and " or " in i["label"] and alone & set(i["label"].split(" or ")))]
    must = [i for i in rows if i["must"] and i["status"] != "unclear"]
    return {
        "status": "ok" if len(must) >= 3 else "few",
        "met": sum(i["status"] == "met" for i in must),
        "total": len(must),
        "items": rows,
        "unchecked": unchecked,
    }


NEAR_YEARS = re.compile(r"experien|expérience|erfahrung|esperienz|ervaring|minimum|mínimo|minimo|at least|al menos|mindestens|seniorit|requir", re.I)


def years_asked(job, r):
    """The years of experience an ad asks for, or None. The requirement lines first; where they show none, the lowest number of
    years written close to a word for experience anywhere in the ad ("3 à 6 ans d'expérience")."""
    for i in (r or {}).get("items", []):
        if i["kind"] == "years" and i["must"]:
            # "1 year in data and 2-3 years in consulting" asks for the longer one; "1 year or 3 years without a degree" doesn't
            both = [] if re.search(r"\b(?:or|o|oder|ou)\b", i["ask"].lower()) else YEARS.finditer(i["ask"].lower())
            return max([i["years"], *(n for m in both if 0 < (n := NUM.get(m.group(1)) or int(m.group(1))) <= 15)])
    text, found = (job.get("description") or "").lower(), []
    for m in YEARS.finditer(text):
        n = NUM.get(m.group(1)) or int(m.group(1))
        around = text[max(0, m.start() - 45) : m.end() + 45]
        if 0 < n <= 15 and NEAR_YEARS.search(around) and not re.search(NOT_MY_YEARS, around):
            found.append(n)
    return min(found, default=None)


def out_of_reach(asked, have):
    """True when an ad asks for clearly more years than the CV shows. One year short is still close; from eight years on, two."""
    return asked is not None and asked > have + max(1, have // 4)


def rank_points(r, facts):
    """Points for the "fits your CV" score, -20 to +12, from the share of skills and degrees asked that the CV shows ("close"
    counts half). None when too little could be checked. Years and languages are scored on their own already.
    Kept small on purpose: about 1 in 15 requirements is misread."""
    must = [i for i in r["items"] if i["must"] and i["kind"] in ("skill", "degree") and i["status"] != "unclear"]
    if not facts.get("readable") or len(must) < 3:
        return None
    share = sum({"met": 1, "close": 0.5}.get(i["status"], 0) for i in must) / len(must)
    return max(-20, min(12, round((share - 0.6) * 40)))


def digest(job, size=1800):
    """What the picking step reads: the start of the ad and its requirements, which often come after the first 1,800 characters."""
    desc = re.sub(r"\s+", " ", job.get("description") or "")
    if len(desc) <= size:
        return desc
    asks = " | ".join(line for line, _ in requirement_lines(job.get("description")))[: size // 2]
    return desc[: size - len(asks) - 20].rstrip() + (" ... REQUIREMENTS: " + asks if asks else "")


def job_key(j):
    return str(j.get("job_id") or j.get("url"))


def fit_of(r):
    """How much of the ad your CV already shows: "strong", "good" or "stretch". None when too little of the ad could be checked.
    It compares two texts. It is NOT a chance of being hired: nothing here has seen who gets hired."""
    must = [i for i in r["items"] if i["must"] and i["status"] != "unclear"]
    if len(must) < 3:
        return None
    share = sum({"met": 1, "close": 0.5}.get(i["status"], 0) for i in must) / len(must)
    blocked = any(i["status"] == "missing" and i["kind"] in ("language", "years", "degree") for i in must)
    if any(i["status"] == "missing" and i["kind"] == "years" for i in must):
        return "stretch"
    if share >= 0.75 and not blocked:
        return "strong"
    return "good" if share >= 0.5 and not (blocked and share < 0.65) else "stretch"


def attach(site_jobs, raw_jobs, facts):
    """Give each job on the results page its "reqs": what the page shows, nothing more."""
    raw = {job_key(j): j for j in raw_jobs}
    for j in site_jobs:
        ad = raw.get(str(j.get("id"))) or {}
        r = compare(ad, facts)
        if ad:
            j["years"] = years_asked(ad, r)
        j["far"] = far = out_of_reach(j.get("years"), facts.get("years") or 0)
        j["reqs"] = {
            "status": r["status"],
            "met": r["met"],
            "total": r["total"],
            "fit": None if not facts.get("readable") else "stretch" if far else fit_of(r),
            "items": [
                {
                    "kind": i["kind"],
                    "label": i["label"],
                    "must": i["must"],
                    "status": i["status"],
                    "ask": i["ask"] if len(i["ask"]) <= 260 else i["ask"][:257].rstrip() + "...",
                    **({"cert": c} if i["status"] in ("missing", "close") and (c := known.certificate(i["label"], facts.get("text", ""))) else {}),
                }
                for i in r["items"]
            ],
        }


def doors(site, raw_jobs, facts, most=6, each=2):
    """The skills and languages that would open the most of these jobs, named as precisely as the ads do (engine/skills.py):
    [{label, area, kind, asked, last, jobs, say, cert}].
    Counted over site["pool"] ({id: score}: every job found that suits the person, shown or not). Sets site["doors"].
    asked: jobs that ask for it and your CV doesn't show it. last: jobs where it is the only must-have still missing.
    area: the wide skill it belongs to. say: one ad's own words. At most `each` come from the same area."""
    shown, found = {str(j["id"]) for j in site.get("jobs", [])}, {}
    pool = [{"id": i, "score": s} for i, s in (site.get("pool") or {str(j["id"]): j.get("score") for j in site.get("jobs", [])}).items()]
    raw, cv = {job_key(j): j for j in raw_jobs}, facts.get("text", "")
    attach(pool, raw_jobs, facts)
    pool = [j for j in pool if j["reqs"]["total"] >= 3]
    for j in pool:
        gaps = [i for i in j["reqs"]["items"] if i["must"] and i["status"] == "missing"]
        ad = raw.get(j["id"]) or {}
        named: dict[str, tuple] = {}
        for i in gaps:
            if i["kind"] == "language":
                named[i["label"]] = (i, "", i["ask"])
            elif i["kind"] == "skill":  # years and degrees can't be learned for the next application
                lines = [i["ask"], *(line for line, must in requirement_lines(ad.get("description")) if must)]
                for name, area, say in known.specifics(i["label"], ad.get("description"), lines, cv):
                    named.setdefault(name, (i, area, say))
        for name, (i, area, say) in named.items():
            d = found.setdefault(name, {"label": name, "area": area, "of": i["label"], "kind": i["kind"], "asked": 0, "last": 0, "jobs": [], "says": []})
            only = len(gaps) == 1 and len(named) == 1
            d["asked"] += 1
            d["last"] += only
            d["jobs"].append((not only, -(j.get("score") or 0), j["id"]))
            d["says"].append((say, ad.get("company") or ""))
    top, areas = [], Counter()
    for d in sorted((d for d in found.values() if d["asked"] >= 2), key=lambda d: (-d["last"], -d["asked"], d["label"])):
        if len(top) < most and (not d["area"] or areas[d["area"]] < each):
            areas[d["area"]] += 1
            top.append(d)
    for d in top:
        says, of = d.pop("says"), d.pop("of")
        d["jobs"] = [i for *_, i in sorted(d["jobs"]) if i in shown]
        good = sorted((s for s in says if 30 <= len(s[0]) <= 170 and s[0][0].isupper()), key=lambda s: abs(len(s[0]) - 90))
        if good:
            d["say"] = {"text": good[0][0], "company": good[0][1]}
        if cert := known.certificate(d["area"] or of, cv, d["label"]):
            d["cert"] = cert
        if d["kind"] == "language" and (level := known.language_level([s for s, _ in says])):
            d["label"] = f"{d['label']}, {level}"
    site["doors"], site["doors_of"] = top, len(pool)


def main():
    import sys

    from common import DATA, load, profile

    facts = cv_facts(load(DATA / "cv_base.json", {}), profile())
    jobs = load(DATA / "raw.json", {"jobs": []})["jobs"]
    if "--job" in sys.argv:
        wanted = sys.argv[sys.argv.index("--job") + 1]
        job = next((j for j in jobs if str(j.get("job_id")) == wanted), None)
        if not job:
            sys.exit(f"No job {wanted} in raw.json")
        r = compare(job, facts)
        print(f"{job['title']} at {job['company']}: you meet {r['met']} of {r['total']} must-haves we could check")
        for i in sorted(r["items"], key=lambda i: (not i["must"], i["status"])):
            print(f"  {i['status']:<8}{'' if i['must'] else '(plus) '}{i['label']}  <- {i['ask'][:110]}")
        print(f"  {len(r['unchecked'])} more lines not checked")
        return
    res = [compare(j, facts) for j in jobs]
    print("jobs:", len(jobs), dict(Counter(r["status"] for r in res)))
    gaps = Counter(i["label"] for r in res for i in r["items"] if i["must"] and i["status"] == "missing")
    print("most common gaps:", gaps.most_common(12))


if __name__ == "__main__":
    main()
