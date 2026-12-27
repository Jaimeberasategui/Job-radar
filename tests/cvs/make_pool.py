"""Build a pool of fictional CVs in very different layouts, languages, industries and countries, to test the radar on.

  python tests/cvs/make_pool.py      -> tests/cvs/*.pdf  (needs Chrome, Chromium or Edge)

Everyone here is invented. Layouts: classic one-column, coloured sidebar, dates in a left column, header banner,
Europass-style labels. Each uses a different font, page size and bullet style, because real CVs do.
"""

import subprocess
import sys
import tempfile
from html import escape
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent / "engine"))

PEOPLE = {
    "us_nurse": dict(
        layout="classic",
        font="Arial, Helvetica, sans-serif",
        page="Letter",
        size=10,
        bullet="disc",
        accent="#1d4e89",
        name="Maria T. Lopez, RN",
        contact=["maria.lopez@example.com", "(555) 010-2233", "Austin, TX", "linkedin.com/in/example"],
        summary="Registered Nurse with 4 years of acute care experience in medical-surgical and telemetry units. Known for calm patient education, accurate charting in Epic and mentoring new graduate nurses. Seeking a charge nurse or care coordination role in a teaching hospital.",
        sections=[
            (
                "Experience",
                [
                    (
                        "St. David's Medical Center",
                        "Austin, TX",
                        "Registered Nurse, Telemetry Unit",
                        "Mar 2022 – Present",
                        [
                            "Provide care for 5–6 cardiac telemetry patients per shift, monitoring rhythms and escalating changes to the rapid response team.",
                            "Precepted 7 new graduate nurses through a 12-week orientation, with all 7 retained after one year.",
                            "Led a unit project on discharge teaching that reduced 30-day readmissions for heart failure patients by 11%.",
                        ],
                    ),
                    (
                        "Baylor Scott & White",
                        "Round Rock, TX",
                        "Registered Nurse, Medical-Surgical",
                        "Jun 2020 – Feb 2022",
                        [
                            "Cared for up to 6 post-operative patients per shift, including wound care, IV therapy and pain management.",
                            "Served on the falls-prevention committee and audited bed-alarm compliance monthly.",
                        ],
                    ),
                ],
            ),
            (
                "Education",
                [("The University of Texas at Austin", "Austin, TX", "Bachelor of Science in Nursing (BSN)", "2020", ["Sigma Theta Tau Honor Society"])],
            ),
            ("Licenses & Certifications", "Texas RN License · BLS and ACLS (American Heart Association) · Progressive Care Certified Nurse (PCCN)"),
            ("Skills", "Epic EHR · Telemetry monitoring · Patient education · IV therapy · Bilingual English/Spanish"),
        ],
    ),
    "de_engineer": dict(
        layout="sidebar",
        font="'Segoe UI', Calibri, sans-serif",
        page="A4",
        size=9.5,
        bullet="square",
        accent="#0b6e4f",
        name="Jonas Becker",
        contact=["jonas.becker@example.de", "+49 151 0000000", "Stuttgart", "Deutsch (Muttersprache), Englisch (C1)"],
        summary="Maschinenbauingenieur mit drei Jahren Erfahrung in der Konstruktion von Antriebskomponenten für die Automobilindustrie. Schwerpunkt auf Leichtbau, FEM-Simulation und der Zusammenarbeit mit Lieferanten.",
        sections=[
            (
                "Berufserfahrung",
                [
                    (
                        "Bosch GmbH",
                        "Stuttgart",
                        "Konstruktionsingenieur Elektroantriebe",
                        "04/2022 – heute",
                        [
                            "Konstruktion eines Getriebegehäuses aus Aluminiumdruckguss mit 14 % weniger Gewicht.",
                            "FEM-Analysen in ANSYS für Festigkeit und Eigenfrequenzen von sechs Baugruppen.",
                            "Abstimmung mit drei Lieferanten bis zur Serienfreigabe im Zeitplan.",
                        ],
                    ),
                    (
                        "ZF Friedrichshafen AG",
                        "Friedrichshafen",
                        "Werkstudent Versuch",
                        "10/2020 – 03/2022",
                        ["Aufbau und Auswertung von Prüfständen für Lagerlebensdauer."],
                    ),
                ],
            ),
            (
                "Ausbildung",
                [
                    (
                        "Universität Stuttgart",
                        "Stuttgart",
                        "M.Sc. Maschinenbau",
                        "2019 – 2022",
                        ["Masterarbeit: Topologieoptimierung eines Radträgers (Note 1,3)"],
                    )
                ],
            ),
            ("Kenntnisse", "CATIA V5 · ANSYS · MATLAB · GD&T · Lean Six Sigma Green Belt"),
        ],
    ),
    "fr_marketing": dict(
        layout="banner",
        font="Calibri, 'Segoe UI', sans-serif",
        page="A4",
        size=10,
        bullet="'–  '",
        accent="#c2185b",
        name="Camille Durand",
        contact=["camille.durand@example.fr", "+33 6 00 00 00 00", "Lyon", "Français, anglais (C1), espagnol (B2)"],
        summary="Chargée de marketing digital, cinq ans d'expérience en B2C. J'aime piloter des campagnes de bout en bout, de la stratégie aux tableaux de bord, avec un goût particulier pour le contenu et le SEO.",
        sections=[
            (
                "Expérience professionnelle",
                [
                    (
                        "Decathlon",
                        "Lille",
                        "Chargée de marketing digital",
                        "2021 – aujourd'hui",
                        [
                            "Pilotage des campagnes d'acquisition payante (Google Ads, Meta) avec un budget annuel de 1,2 M€.",
                            "Refonte de la stratégie SEO de la catégorie randonnée : trafic organique +38 % en un an.",
                            "Animation d'un comité mensuel avec les équipes produit et e-commerce.",
                        ],
                    ),
                    (
                        "Agence Pixel",
                        "Lyon",
                        "Assistante chef de projet",
                        "2019 – 2021",
                        ["Coordination de 12 campagnes pour des clients du secteur alimentaire.", "Rédaction des bilans de campagne et des recommandations."],
                    ),
                ],
            ),
            ("Formation", [("IAE Lyon", "Lyon", "Master Marketing et Communication", "2019", [])]),
            ("Compétences", "Google Analytics 4 · SEO · Google Ads · Meta Ads · HubSpot · Canva · Looker Studio"),
        ],
    ),
    "uk_lawyer": dict(
        layout="classic",
        font="Garamond, 'Times New Roman', serif",
        page="A4",
        size=11,
        bullet="none",
        accent="#000000",
        justify=True,
        name="Oliver Grant",
        contact=["oliver.grant@example.co.uk", "07700 900000", "London"],
        summary="Newly qualified solicitor in commercial litigation with experience of High Court disputes, arbitration and regulatory investigations. Strong drafting, a calm manner with clients and a commercial approach to resolving disputes early.",
        sections=[
            (
                "Legal Experience",
                [
                    (
                        "Hargreaves & Cole LLP",
                        "London",
                        "Trainee Solicitor",
                        "Sep 2022 – Sep 2024",
                        [
                            "Commercial litigation seat: drafted witness statements and disclosure reviews in a £40m shareholder dispute before the Commercial Court, and attended two interlocutory hearings.",
                            "Regulatory seat: assisted with an FCA enforcement investigation, preparing chronologies and reviewing over 3,000 documents in Relativity.",
                            "Corporate seat: prepared ancillary documents and verification notes for two private M&A transactions.",
                        ],
                    )
                ],
            ),
            (
                "Education",
                [
                    ("BPP University Law School", "London", "Legal Practice Course (Distinction)", "2022", []),
                    ("University of Bristol", "Bristol", "LLB Law, First Class Honours", "2021", []),
                ],
            ),
            ("Interests", "Pro bono volunteer at the Islington Law Centre; competitive rowing."),
        ],
    ),
    "mx_accountant": dict(
        layout="datescol",
        font="Cambria, Georgia, serif",
        page="Letter",
        size=10,
        bullet="disc",
        accent="#7a4b00",
        name="Daniela Herrera Ruiz",
        contact=["daniela.herrera@example.mx", "+52 55 0000 0000", "Ciudad de México"],
        summary="Contadora pública con seis años de experiencia en auditoría externa y contabilidad corporativa. Cierres mensuales, NIF e IFRS, y coordinación con auditores. Busco un puesto de gerente de contabilidad en una empresa en crecimiento.",
        sections=[
            (
                "Experiencia",
                [
                    (
                        "Grupo Bimbo",
                        "Ciudad de México",
                        "Contadora Sr. de Consolidación",
                        "2021 – actual",
                        [
                            "Consolidación mensual de 14 entidades en IFRS, reduciendo el cierre de 9 a 6 días hábiles.",
                            "Coordinación con auditores externos y preparación de 120 papeles de trabajo al año.",
                            "Automatización de conciliaciones intercompañía en SAP y Excel.",
                        ],
                    ),
                    (
                        "Deloitte México",
                        "Ciudad de México",
                        "Auditora Semi Senior",
                        "2018 – 2021",
                        ["Auditoría de estados financieros de clientes de consumo y manufactura.", "Supervisión de un equipo de 3 auditores junior."],
                    ),
                ],
            ),
            ("Educación", [("UNAM", "Ciudad de México", "Licenciatura en Contaduría", "2014 – 2018", ["Cédula profesional 0000000"])]),
            ("Habilidades", "SAP FI/CO · Excel avanzado · Power BI · NIF · IFRS · Inglés avanzado (C1)"),
        ],
    ),
    "br_developer": dict(
        layout="sidebar",
        font="Verdana, Tahoma, sans-serif",
        page="A4",
        size=8.5,
        bullet="'▪  '",
        accent="#283593",
        name="Lucas Almeida",
        contact=["lucas.almeida@example.com.br", "+55 11 90000-0000", "São Paulo", "github.com/example"],
        summary="Desenvolvedor back-end com quatro anos de experiência em Python e Go, APIs de alto volume e infraestrutura em nuvem. Gosto de produtos com impacto direto no cliente.",
        sections=[
            (
                "Experiência",
                [
                    (
                        "Nubank",
                        "São Paulo",
                        "Engenheiro de Software",
                        "2022 – atual",
                        [
                            "Desenvolvimento de microsserviços em Clojure e Go para o produto de cartão de crédito.",
                            "Redução de 35% na latência do serviço de autorização com cache e filas.",
                            "Mentoria de dois engenheiros recém-contratados.",
                        ],
                    ),
                    ("Stone Pagamentos", "Rio de Janeiro", "Desenvolvedor Python", "2020 – 2022", ["APIs em Django e FastAPI para conciliação de pagamentos."]),
                ],
            ),
            ("Formação", [("Universidade de São Paulo (USP)", "São Paulo", "Bacharelado em Ciência da Computação", "2016 – 2020", [])]),
            ("Competências", "Python · Go · PostgreSQL · Kafka · AWS · Docker · Kubernetes"),
        ],
    ),
    "in_datasci": dict(
        layout="classic",
        font="'Times New Roman', Times, serif",
        page="A4",
        size=10.5,
        bullet="disc",
        accent="#000000",
        name="Ananya Iyer",
        contact=["ananya.iyer@example.in", "+91 98000 00000", "Bengaluru", "github.com/example"],
        summary="Data scientist with 3 years of experience building demand forecasting and recommendation models for e-commerce. Comfortable from SQL to deployed models, and with explaining results to business teams.",
        sections=[
            (
                "Work Experience",
                [
                    (
                        "Flipkart",
                        "Bengaluru",
                        "Data Scientist II",
                        "Jul 2022 – Present",
                        [
                            "Built a gradient-boosted demand forecasting model for 40,000 SKUs, cutting forecast error (MAPE) from 31% to 22%.",
                            "Designed A/B tests for a homepage recommendation widget that raised click-through by 6.5%.",
                            "Wrote the team's feature store guidelines adopted by 4 squads.",
                        ],
                    ),
                    ("Mu Sigma", "Bengaluru", "Decision Scientist", "Jun 2021 – Jun 2022", ["Churn models and customer segmentation for a US retail client."]),
                ],
            ),
            ("Projects", [("Open-source", "", "Contributor, scikit-learn documentation", "2023", ["Improved examples for time-series cross-validation."])]),
            ("Education", [("Indian Institute of Technology Madras", "Chennai", "B.Tech, Engineering Physics (CGPA 8.7/10)", "2017 – 2021", [])]),
            ("Technical Skills", "Python, SQL, PySpark, scikit-learn, XGBoost, PyTorch, Airflow, Tableau"),
        ],
    ),
    "es_teacher": dict(
        layout="europass",
        font="Georgia, 'Book Antiqua', serif",
        page="A4",
        size=9.5,
        bullet="disc",
        accent="#004494",
        name="Lucía Martín Gómez",
        contact=["lucia.martin@example.es", "+34 600 000 000", "Sevilla"],
        summary="Profesora de Educación Primaria con cinco años de experiencia en colegios bilingües. Me interesa la innovación educativa, el aprendizaje cooperativo y la atención a la diversidad.",
        sections=[
            (
                "Experiencia laboral",
                [
                    (
                        "Colegio Internacional Sevilla",
                        "Sevilla",
                        "Maestra de Primaria (programa bilingüe)",
                        "2021 – actualidad",
                        [
                            "Tutora de 4.º de Primaria con 25 alumnos; docencia de Science y Arts en inglés.",
                            "Coordinación del proyecto de lectura del centro, con 300 alumnos participantes.",
                            "Formación al claustro en aprendizaje cooperativo y uso de Google Classroom.",
                        ],
                    ),
                    ("CEIP Andalucía", "Málaga", "Maestra interina", "2019 – 2021", ["Apoyo a alumnado con necesidades educativas especiales."]),
                ],
            ),
            ("Educación y formación", [("Universidad de Sevilla", "Sevilla", "Grado en Educación Primaria, mención en Lengua Extranjera", "2015 – 2019", [])]),
            ("Competencias", "Inglés C1 (Cambridge CAE) · Google Classroom · Aprendizaje cooperativo · Atención a la diversidad"),
        ],
    ),
}


def css(p):
    bullet = {"disc": "disc", "square": "square", "none": "none"}.get(p["bullet"], p["bullet"])
    custom = bullet not in ("disc", "square", "none")
    return f"""
@page{{size:{p["page"]};margin:0}}
*{{box-sizing:border-box}}
body{{margin:0;font-family:{p["font"]};font-size:{p["size"]}pt;line-height:1.3;color:#1a1a1a}}
.page{{padding:14mm 14mm 10mm}}
h1{{font-size:{p["size"] * 2.1:.1f}pt;margin:0;color:{p["accent"]}}}
h2{{font-size:{p["size"] * 1.15:.1f}pt;text-transform:uppercase;letter-spacing:.04em;color:{p["accent"]};border-bottom:1px solid {p["accent"]};margin:12pt 0 5pt;padding-bottom:2pt}}
.contact{{margin:3pt 0 0;color:#444}}
.summary{{margin:8pt 0 0;{"text-align:justify" if p.get("justify") else ""}}}
.e{{margin:0 0 7pt}}
.row{{display:flex;justify-content:space-between;gap:12pt}}
.org{{font-weight:bold}}.role{{font-style:italic}}
ul{{margin:2pt 0 0;padding-left:{0 if bullet == "none" else 14}pt;{"list-style:none" if custom else f"list-style:{bullet}"}}}
li{{margin:1pt 0;{"text-align:justify" if p.get("justify") else ""}}}
{"li::before{content:" + bullet + "}" if custom else ""}
.side{{display:grid;grid-template-columns:62mm 1fr;min-height:100vh}}
.side aside{{background:{p["accent"]};color:#fff;padding:14mm 8mm}}
.side aside h1{{color:#fff;font-size:{p["size"] * 1.9:.1f}pt}}
.side aside p{{margin:4pt 0}}
.side aside h2{{color:#fff;border-color:#fff}}
.side main{{padding:12mm 10mm}}
.banner header{{background:{p["accent"]};color:#fff;padding:12mm 14mm 8mm}}
.banner header h1{{color:#fff}}.banner .contact{{color:#fff}}
.dc .e{{display:grid;grid-template-columns:30mm 1fr;gap:10pt}}
.dc .when{{color:#555;font-size:.95em}}
.ep .sec{{display:grid;grid-template-columns:42mm 1fr;gap:12pt;margin-top:10pt}}
.ep .sec h2{{border:0;text-align:right;font-size:{p["size"] * 1.05:.1f}pt;margin:0}}
"""


def entries_html(items, layout):
    out = []
    for org, place, role, when, bullets in items:
        ul = "<ul>" + "".join(f"<li>{escape(b)}</li>" for b in bullets) + "</ul>" if bullets else ""
        if layout == "datescol":
            out.append(
                f'<div class="e"><div class="when">{escape(when)}</div><div><div class="org">{escape(org)}'
                f'{", " + escape(place) if place else ""}</div><div class="role">{escape(role)}</div>{ul}</div></div>'
            )
        else:
            out.append(
                f'<div class="e"><div class="row"><span class="org">{escape(org)}</span><span>{escape(place)}</span></div>'
                f'<div class="row"><span class="role">{escape(role)}</span><span>{escape(when)}</span></div>{ul}</div>'
            )
    return "".join(out)


def body_html(p):
    L = p["layout"]
    secs = []
    for title, content in p["sections"]:
        inner = entries_html(content, L) if isinstance(content, list) else f"<p style='margin:0'>{escape(content)}</p>"
        if L == "europass":
            secs.append(f'<div class="sec"><h2>{escape(title)}</h2><div>{inner}</div></div>')
        else:
            secs.append(f"<h2>{escape(title)}</h2>{inner}")
    summary = f'<p class="summary">{escape(p["summary"])}</p>'
    contact = " | ".join(escape(c) for c in p["contact"])
    if L == "sidebar":
        side = "".join(f"<p>{escape(c)}</p>" for c in p["contact"])
        return f'<div class="side"><aside><h1>{escape(p["name"])}</h1>{side}</aside><main>{summary}{"".join(secs)}</main></div>'
    if L == "banner":
        return (
            f'<div class="banner"><header><h1>{escape(p["name"])}</h1><p class="contact">{contact}</p></header>'
            f'<div class="page" style="padding-top:6mm">{summary}{"".join(secs)}</div></div>'
        )
    cls = {"datescol": "dc", "europass": "ep"}.get(L, "")
    return f'<div class="page {cls}"><h1>{escape(p["name"])}</h1><p class="contact">{contact}</p>{summary}{"".join(secs)}</div>'


def main():
    from browser import find_browser

    browser = find_browser()
    if not browser:
        sys.exit("Needs Chrome, Chromium or Edge (set BROWSER_BIN).")
    tmp = Path(tempfile.mkdtemp())
    for slug, p in PEOPLE.items():
        html = f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>CV</title><style>{css(p)}</style></head><body>{body_html(p)}</body></html>"
        src = tmp / f"{slug}.html"
        src.write_text(html, encoding="utf-8")
        out = HERE / f"{slug}.pdf"
        subprocess.run(
            [
                str(browser),
                "--headless=new",
                "--disable-gpu",
                "--no-pdf-header-footer",
                f"--user-data-dir={tmp / 'profile'}",
                f"--print-to-pdf={out}",
                src.as_uri(),
            ],
            check=True,
            capture_output=True,
            timeout=90,
        )
        print("wrote", out.name)


if __name__ == "__main__":
    main()
