"""Names a missing skill as precisely as the ads do, and finds a free certificate for it.

"Sales" is too wide to act on. The ads that ask for it say what they mean: cold calling, running demos, closing deals.
SPECIFIC lists those for each wide label of requirements.py, as rules looked for in the ad's own text.
Local text rules only: no paid calls, no model.
"""

import json
import re
from functools import lru_cache
from pathlib import Path

CERTIFICATES = Path(__file__).resolve().parent.parent / "shared" / "certificates.json"

SPECIFIC = {
    "Sales experience": [
        ("Cold calling and outbound prospecting", r"cold[- ]?call\w*|outbound|prospecting|prospección|prospection|kaltakquise|cold (?:outreach|email\w*)"),
        (
            "Qualifying leads and booking meetings",
            r"qualif\w+ (?:\w+ ){0,3}(?:leads?|prospects?|opportunit\w+)|lead qualification|book(?:ing)? (?:\w+ ){0,2}(?:meetings?|demos?|appointments?)|bant|meddicc?",
        ),
        (
            "Negotiating and closing deals",
            r"clos(?:e|ing) (?:\w+ ){0,3}(?:deals?|sales|business|contracts?)|negotiat\w+|full[- ]?(?:sales )?cycle|cierre de ventas|négociation|verhandl\w+",
        ),
        ("Running product demos and discovery calls", r"(?:product |sales )?demos?\b|demonstrations?|discovery calls?|pitch(?:ing|es)?\b"),
        (
            "Managing a sales pipeline and forecast",
            r"(?:sales |your |own )?pipeline (?:management|generation)|manag\w+ (?:\w+ ){0,3}pipeline|sales forecast\w*",
        ),
        ("Selling software to companies (B2B SaaS)", r"\bsaas\b|software sales|selling software"),
        ("Working to a sales quota", r"quotas?\b|sales targets?|objetivos de venta|objectifs de vente"),
    ],
    "Account management": [
        ("Renewals and upselling existing clients", r"renewals?|up-?sell\w*|cross-?sell\w*|retention|churn"),
        ("Onboarding new clients", r"(?:customer|client|user) onboarding|onboard\w* (?:\w+ ){0,3}(?:customers?|clients?)"),
        ("Quarterly business reviews with clients", r"\bqbrs?\b|business reviews?"),
        ("Managing key accounts", r"key accounts?|strategic accounts?|enterprise accounts?|cuentas clave|grands comptes"),
    ],
    "Customer service": [
        ("Helpdesk tools such as Zendesk or Intercom", r"zendesk|intercom|freshdesk|help ?desk|ticketing"),
        ("Handling complaints and escalations", r"complaints?|escalations?|reclamaciones|quejas|réclamations|beschwerde\w*"),
        ("Phone and chat support", r"(?:phone|telephone|chat|email) support|inbound calls?|call cent(?:er|re)|atención telefónica"),
    ],
    "Consulting": [
        (
            "Turning client needs into written requirements",
            r"requirements? (?:gathering|analysis|elicitation|engineering|definition)|gather\w* (?:\w+ ){0,3}requirements|toma de requisitos|recueil des besoins|anforderung\w+",
        ),
        ("Running client workshops", r"workshops?|talleres con|ateliers"),
        (
            "Mapping and improving business processes",
            r"process (?:mapping|improvement|optimi[sz]ation|redesign|re-?engineering|mining|modell?ing)|bpmn|mejora de procesos",
        ),
        (
            "Implementing software for clients",
            r"(?:software|erp|crm|system|platform|solution|saas) (?:implementation|deployment|roll-?out|integration)s?|implement\w* (?:\w+ ){0,3}(?:software|solutions?|systems?|platform)",
        ),
        ("Business cases and financial analysis for clients", r"business cases?|cost[- ]benefit|due diligence|market sizing"),
        (
            "Presenting recommendations to executives",
            r"(?:c-level|executive|board|senior) (?:\w+ ){0,2}(?:presentations?|stakeholders?|audiences?)|present\w* (?:\w+ ){0,4}(?:recommendations|findings|executives|leadership)|slide decks?",
        ),
        ("Writing proposals and tenders", r"proposals?\b|\brfps?\b|tenders?\b|licitaciones|appels? d'offres|bid (?:writing|management)"),
        ("Change management", r"change management|gestión del cambio|conduite du changement"),
    ],
    "Project management": [
        ("Project plans, budgets and deadlines", r"project (?:plans?|planning|budgets?|schedul\w+|timelines?)|gantt|ms project|milestones?"),
        ("Coordinating teams and stakeholders on a project", r"stakeholder management|manag\w* (?:\w+ ){0,3}stakeholders|cross-functional"),
        ("Tracking project risks", r"risk (?:logs?|registers?|management|mitigation)|raid logs?"),
        ("A project certificate (PMP or PRINCE2)", r"\bpmp\b|prince ?2|\bcapm\b|ipma"),
        ("PMO reporting", r"\bpmo\b"),
    ],
    "Agile / Scrum": [
        ("Running sprints and backlogs (Scrum)", r"sprints?|backlogs?|scrum master|user stories"),
        ("Kanban boards", r"kanban"),
    ],
    "Data analysis": [
        ("A/B testing and experiments", r"a/b[- ]?test\w*|experimentation|experiment design|hypothesis test\w*"),
        ("Product and funnel analysis", r"funnels?|product analytics|cohort\w*|amplitude|mixpanel|retention analysis"),
        ("Data cleaning and quality checks", r"data (?:cleaning|cleansing|quality|validation|wrangling)"),
        ("Defining and reporting KPIs", r"\bkpis?\b|reporting"),
        ("Data modelling", r"data model\w*|modelización de datos"),
    ],
    "Statistics": [
        ("Regression and forecasting models", r"regressions?|forecast\w*|time series|predictive model\w*"),
        ("Hypothesis tests and A/B tests", r"hypothesis|a/b[- ]?test\w*|causal"),
    ],
    "BI tools": [
        ("Building dashboards in Tableau or Power BI", r"tableau|power ?bi"),
        ("Building dashboards in Looker", r"looker"),
        ("Building dashboards that teams use", r"dashboards?|cuadros de mando"),
    ],
    "Machine learning": [
        ("Training models with scikit-learn", r"scikit-learn|sklearn|xgboost|predictive model\w*"),
        ("Deep learning with PyTorch or TensorFlow", r"pytorch|tensorflow|deep learning"),
        ("Putting models into production (MLOps)", r"mlops|model deployment|deploy\w* (?:\w+ ){0,3}models?"),
    ],
    "LLMs / generative AI": [
        ("Writing and testing prompts", r"prompt\w*"),
        ("Building with LLM APIs, agents and retrieval", r"\brag\b|langchain|agents?\b|agentic|llm apis?|retrieval"),
        ("Using AI tools in daily work", r"ai tools?|chatgpt|copilot|claude"),
    ],
    "Workflow automation": [
        ("Automations in Zapier, Make or n8n", r"zapier|n8n|make\.com"),
        ("Automations in Power Automate", r"power automate|power platform"),
        ("Software robots (RPA, UiPath)", r"\brpa\b|uipath|blue prism"),
    ],
    "ETL": [("Building data pipelines", r"pipelines?|\betl\b|\belt\b")],
    "CRM": [
        (
            "Keeping deals and contacts up to date in a CRM",
            r"(?:update|maintain|manage|log|accurate)\w* (?:\w+ ){0,5}crm|crm (?:hygiene|data|records|management)",
        ),
        ("Salesforce or HubSpot", r"salesforce|hubspot"),
    ],
    "ERP": [("SAP", r"\bsap\b"), ("Oracle or NetSuite", r"oracle|netsuite"), ("Microsoft Dynamics or Odoo", r"dynamics|odoo|navision")],
    "Cloud (AWS / Azure / GCP)": [
        ("AWS basics", r"\baws\b|amazon web services"),
        ("Microsoft Azure basics", r"azure"),
        ("Google Cloud basics", r"\bgcp\b|google cloud"),
    ],
    "Supply chain / logistics": [
        (
            "Demand and inventory planning",
            r"(?:demand|supply|inventory|stock) (?:planning|forecast\w*|management|control)|s&op|gestión de (?:stocks?|inventarios?)",
        ),
        ("Buying and supplier negotiation", r"procurement|purchasing|sourcing|suppliers?|vendors?|compras|proveedores|achats|einkauf"),
        ("Transport, freight and customs", r"freight|transport\w*|customs|incoterms|carriers?|shipping|aduanas"),
        ("Warehouse operations", r"warehous\w*|almac[eé]n\w*|wms\b|fulfil?ment|lager\w*"),
        ("Last-mile delivery operations", r"last[- ]mile|deliver(?:y|ies) (?:operations|network)|couriers?"),
    ],
    "Lean / Six Sigma": [("Process improvement with Lean or Six Sigma", r"lean|six sigma|kaizen")],
    "Accounting": [
        ("Month-end close", r"month[- ]end|closing (?:process|entries)|cierre mensual|clôture"),
        ("Invoices and payments (accounts payable and receivable)", r"accounts (?:payable|receivable)|invoic\w+|facturación|facturation"),
        ("IFRS or local accounting standards", r"\bifrs\b|gaap|\bpgc\b|\bhgb\b"),
        ("Bank and ledger reconciliations", r"reconciliations?|conciliaci\w+|rapprochement"),
    ],
    "Audit": [("Audit testing and controls", r"controls?|testing|\bsox\b"), ("Statutory audits", r"statutory|external audit\w*|financial statements?")],
    "Tax": [("VAT returns", r"\bvat\b|\biva\b|\btva\b|umsatzsteuer"), ("Corporate tax returns", r"corporate tax|corporation tax|impuesto de sociedades")],
    "Budgeting / forecasting": [
        ("Budget against actual analysis", r"varianc\w+|actuals?|budget vs"),
        ("Building budgets and forecasts", r"budget\w*|forecast\w*|fp&a|presupuest\w*"),
    ],
    "Financial modelling": [
        ("Company valuation (DCF, multiples)", r"valuation|\bdcf\b|multiples"),
        ("Three-statement models in Excel", r"three[- ]statement|3[- ]statement|financial models?|p&l"),
    ],
    "Digital marketing": [
        ("Running Google Ads campaigns", r"google ads|\bsem\b|\bppc\b|paid search|adwords"),
        ("Running Meta, TikTok or LinkedIn ads", r"meta ads|facebook ads|paid social|tiktok|linkedin ads"),
        ("Email campaigns and automation", r"email marketing|mailchimp|klaviyo|marketing automation|newsletters?"),
        ("Measuring campaigns (ROAS, CAC, conversion)", r"\broas\b|\bcac\b|conversion rate|attribution|campaign (?:performance|reporting)"),
    ],
    "Social media": [
        ("Planning and publishing a content calendar", r"content calendar|editorial calendar|publish\w*|calendario editorial"),
        ("Short video for TikTok and Instagram", r"tiktok|reels|short[- ]form|video"),
        ("Managing an online community", r"community"),
    ],
    "Content / copywriting": [
        ("Writing articles and landing pages", r"blog\w*|articles?|landing pages?|long[- ]form"),
        ("Writing for search (SEO copy)", r"\bseo\b"),
        ("Writing emails and ads", r"email|ad copy|ads\b"),
    ],
    "Market research": [
        ("Competitor analysis", r"competit\w+"),
        ("Surveys and customer interviews", r"surveys?|interviews?|focus groups?"),
        ("Market sizing", r"market siz\w+|\btam\b"),
    ],
    "UX design": [
        ("User interviews and usability tests", r"user (?:research|interviews?|testing)|usability"),
        ("Wireframes and prototypes", r"wireframes?|prototyp\w+|mock-?ups?"),
    ],
    "Recruitment": [
        ("Sourcing candidates", r"sourcing|boolean|linkedin recruiter|headhunt\w*"),
        ("Interviewing and screening", r"interview\w*|screening"),
        ("Applicant tracking systems", r"\bats\b|applicant tracking|greenhouse|workday"),
    ],
    "GDPR / compliance": [
        ("Know-your-customer and anti-money-laundering checks", r"\bkyc\b|\baml\b|money laundering|blanqueo"),
        ("GDPR and data protection", r"gdpr|rgpd|data protection|dsgvo"),
        ("Regulatory reporting", r"regulatory report\w*|regulators?"),
    ],
    "Contract law": [("Drafting contracts", r"draft\w*"), ("Negotiating contracts", r"negotiat\w*")],
    "APIs": [("Connecting tools through REST APIs", r"rest|integrations?|apis?")],
}
RULES = {k: [(name, re.compile(r"(?<!\w)(?:%s)" % rx, re.I)) for name, rx in v] for k, v in SPECIFIC.items()}
LEVELS = [
    ("C1 or C2", r"\bc[12]\b"),
    ("B2", r"\bb2\b"),
    ("native", r"native|mother tongue|muttersprach\w*|nativ[oea]?\b|langue maternelle"),
    ("fluent", r"fluen\w*|fließend|courant|flu[ií]do|bilingual|proficien\w*|verhandlungssicher|business[- ]level|professional"),
    ("B1", r"\bb1\b"),
]


def specifics(label, ad, lines, cv=""):
    """[(name, wide label, the ad's line or "")] for one missing skill. Looks first at the ad's requirements, then at the rest of
    it. A skill that is precise already ("Tableau") comes back as it is; a wide one the ad never explains comes back empty."""
    parts = label.split(" or ")
    if any(p not in RULES for p in parts):
        return [(label, "", next((x for x in lines), ""))]
    for where in (lines, [x.strip(" -•*·") for x in (ad or "").split("\n")]):
        found = {}
        for p in parts:
            for name, rx in RULES[p]:
                if name not in found and not rx.search(cv) and (hit := next((x for x in where if rx.search(x)), None)):
                    found[name] = (name, p, hit)
        if found:
            return list(found.values())
    return []


def language_level(asks):
    """The level most ads ask for: "C1 or C2", "fluent"... "" when they don't say."""
    count: dict[str, int] = {}
    for a in asks:
        if name := next((n for n, rx in LEVELS if re.search(rx, a, re.I)), None):
            count[name] = count.get(name, 0) + 1
    return max(count, key=lambda n: count[n]) if count else ""


@lru_cache(maxsize=1)
def _certificates():
    if not CERTIFICATES.exists():
        return []
    return json.loads(CERTIFICATES.read_text(encoding="utf-8"))["certificates"]


def certificate(label, cv="", name=""):
    """A free certificate or badge for this skill that the CV doesn't already show: {name, by, gives, url, note}, or None.
    name: the precise skill, when it is known: an AWS badge doesn't help with Google Cloud."""
    for part in label.split(" or "):
        for c in _certificates():
            if part in c["skills"] and not (name and name not in c.get("only", [name])) and not re.search(c["has"], cv, re.I):
                return {k: c[k] for k in ("name", "by", "gives", "url", "note") if k in c}
    return None
