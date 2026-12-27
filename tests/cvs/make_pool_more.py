"""Twenty more fictional CVs: the layouts, scripts and quirks the first eight don't have.

  python tests/cvs/make_pool_more.py [name ...]   -> tests/cvs/*.pdf

Fourteen are printed with Chrome, Chromium or Edge. Six are exported by Microsoft Word (Windows only, skipped
elsewhere), because Word writes fonts, bullets and spaces into a PDF in its own way. Every person and employer is invented.
"""

import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent / "engine"))

# job: (role, employer, place, dates, [bullets]);  section: (title, [jobs] or text or ["- item", ...])
P = {}
P["it_chef"] = dict(
    via="chrome",
    layout="europass",
    font="Arial",
    size=9.5,
    accent="#0e4194",
    lang="it",
    name="Giulia Ferrante",
    contact=["Via degli Esempi 12, Bologna", "giulia.ferrante@example.it", "+39 051 000 0000"],
    summary="Cuoca con sei anni di esperienza in ristoranti di cucina regionale e banchetti fino a 180 coperti. Attenta agli sprechi e alla formazione dei nuovi assunti, cerco un ruolo di sous chef in una brigata stabile.",
    sections=[
        (
            "Esperienza professionale",
            [
                (
                    "Capo partita primi",
                    "Trattoria Le Due Querce",
                    "Bologna",
                    "03/2021 – Presente",
                    [
                        "Gestione della linea dei primi piatti per 90 coperti a servizio, con due commis in affiancamento.",
                        "Riduzione degli sprechi di cucina del 22% grazie a un nuovo piano settimanale delle preparazioni.",
                        "Sviluppo di quattro menu stagionali insieme al produttore di farine locale.",
                    ],
                ),
                (
                    "Commis di cucina",
                    "Hotel Belvedere Esempio",
                    "Rimini",
                    "05/2018 – 02/2021",
                    [
                        "Preparazione di banchetti fino a 180 coperti durante la stagione estiva.",
                        "Controllo delle temperature e registrazioni HACCP a ogni turno.",
                    ],
                ),
            ],
        ),
        ("Istruzione e formazione", [("Diploma di enogastronomia", "Istituto Alberghiero Esempio", "Rimini", "2013 – 2018", [])]),
        ("Competenze", "Pasta fresca, HACCP, Gestione ordini, Panificazione, Inglese B1"),
    ],
)
P["ch_hotel"] = dict(
    via="chrome",
    layout="photo",
    font="Verdana",
    size=8.5,
    accent="#8a1c3b",
    lang="fr",
    name="Élodie Rochat",
    contact=["Lausanne, Suisse", "elodie.rochat@example.ch", "+41 21 000 00 00", "Permis B"],
    summary="Réceptionniste d'hôtel trilingue avec quatre ans d'expérience en établissements quatre et cinq étoiles. J'apprécie le contact avec la clientèle et le travail d'équipe, et je souhaite évoluer vers un poste de chef de réception.",
    sections=[
        (
            "Expérience",
            [
                (
                    "Réceptionniste tournante",
                    "Hôtel du Lac Fictif",
                    "Lausanne",
                    "2022 – aujourd'hui",
                    [
                        "Accueil de 60 arrivées par jour en haute saison, en français, en anglais et en allemand.",
                        "Formation de cinq apprentis aux procédures de caisse et au logiciel Opera.",
                        "Note de satisfaction à l'arrivée passée de 8,4 à 9,1 en dix-huit mois.",
                    ],
                ),
                (
                    "Réceptionniste de nuit",
                    "Auberge des Trois Sapins",
                    "Montreux",
                    "2020 – 2022",
                    ["Clôture journalière de la caisse et préparation des rapports pour la direction.", "Gestion des urgences et des départs matinaux."],
                ),
            ],
        ),
        ("Formation", [("Diplôme d'hôtellerie", "École hôtelière Exemple", "Genève", "2017 – 2020", [])]),
        ("Langues et outils", "Français · Anglais C1 · Allemand B2 · Opera PMS · Excel"),
    ],
)
P["us_professor"] = dict(
    via="chrome",
    layout="academic",
    font="'Times New Roman'",
    size=11,
    accent="#000",
    lang="en",
    page="Letter",
    name="Nathan R. Whitfield, Ph.D.",
    contact=["Department of Ecology, Example State University", "n.whitfield@example.edu", "(555) 010-4417"],
    summary="Ecologist studying how freshwater wetlands store carbon under changing rainfall. My work combines long-term field plots and statistical modelling, and I teach field methods and introductory statistics to undergraduates from many majors.",
    sections=[
        (
            "Academic Appointments",
            [
                (
                    "Assistant Professor",
                    "Example State University",
                    "Madison, WI",
                    "2021 – Present",
                    [
                        "Lead a research group of two doctoral and four undergraduate students working on wetland carbon storage across 36 permanent plots in the upper Midwest.",
                        "Teach Field Methods in Ecology and Introductory Statistics, with enrolments of 24 and 110 students and average evaluations of 4.6 out of 5.",
                        "Serve on the curriculum committee that redesigned the ecology major around field and data courses.",
                    ],
                ),
                (
                    "Postdoctoral Researcher",
                    "Lakeside Research Station",
                    "Duluth, MN",
                    "2018 – 2021",
                    [
                        "Built a Bayesian model of methane release from restored wetlands using nine years of chamber measurements.",
                        "Coordinated sampling and data sharing between three field stations and the state water agency.",
                    ],
                ),
            ],
        ),
        (
            "Education",
            [
                ("Ph.D. in Ecology", "University of Example", "Minneapolis, MN", "2018", ["Dissertation: Carbon accumulation in restored prairie wetlands."]),
                ("B.S. in Biology", "Northern Example College", "Marquette, MI", "2012", ["Graduated with honors."]),
            ],
        ),
        (
            "Selected Publications",
            [
                "1. Whitfield, N. and Osei, A. (2024). Rainfall timing and carbon storage in restored wetlands. Journal of Example Ecology, 12(3), 201–219.",
                "2. Whitfield, N. (2022). Estimating methane from sparse chamber data. Example Methods in Ecology, 8(1), 44–59.",
                "3. Lindqvist, M. and Whitfield, N. (2020). Ten years of plots and what they miss. Wetland Example Letters, 5(2), 88–97.",
            ],
        ),
        (
            "Grants and Awards",
            [
                "- Early Career Award, Example Science Foundation, $410,000 over five years.",
                "- Teaching Innovation Grant, Example State University, $12,000.",
                "- Graduate fellowship for field research in northern wetlands, three years of funding.",
            ],
        ),
        (
            "Service",
            [
                "- Reviewer for eight journals in ecology and environmental statistics.",
                "- Organizer of the annual regional wetlands meeting, attended by 140 researchers and land managers.",
                "- Volunteer speaker in middle school science classes around the county.",
                "- Member of the university sustainability council and its land-use working group.",
            ],
        ),
        ("Methods and Software", "R, Stan, Python, QGIS, Gas chromatography, Plot surveying"),
    ],
)
P["uk_electrician"] = dict(
    via="chrome",
    layout="icons",
    font="'Trebuchet MS'",
    size=10,
    accent="#b45309",
    lang="en",
    name="Callum Reid",
    contact=["Glasgow", "callum.reid@example.co.uk", "07700 900123", "Full UK driving licence"],
    summary="Approved electrician with eight years on commercial and domestic sites. Comfortable running a small team and dealing directly with clients, and looking for a supervisor role with a contractor in central Scotland.",
    sections=[
        (
            "Work history",
            [
                (
                    "Approved Electrician",
                    "Clyde Example Electrical Ltd",
                    "Glasgow",
                    "2019 – now",
                    [
                        "Run first and second fix on commercial fit-outs worth up to £350k.",
                        "Supervise two apprentices and sign off their site logbooks every month.",
                        "Carry out inspection and testing to BS 7671 and issue EICR certificates.",
                    ],
                ),
                (
                    "Electrician",
                    "Northgate Example Homes",
                    "Paisley",
                    "2016 – 2019",
                    ["Wired 140 new-build homes from first fix to handover.", "Cut snagging visits by a third by testing every circuit before plastering."],
                ),
            ],
        ),
        ("Tickets and training", ["- SVQ Level 3 Electrical Installation", "- 18th Edition Wiring Regulations", "- IPAF and PASMA", "- SMSTS site safety"]),
        ("Tools", "Megger testing, Cable containment, EV chargers, Solar PV, AutoCAD LT"),
    ],
)
P["au_solicitor"] = dict(
    via="chrome",
    layout="elegant",
    font="Garamond, 'Palatino Linotype'",
    size=11,
    accent="#3b3b3b",
    lang="en",
    name="Priya Raman",
    contact=["Melbourne VIC", "priya.raman@example.com.au", "0400 000 000"],
    summary="Commercial solicitor admitted in Victoria in 2020, with a practice split between property leasing and supplier contracts. Clients value plain drafting and quick answers, and I enjoy training junior lawyers.",
    sections=[
        (
            "Experience",
            [
                (
                    "Associate, Commercial",
                    "Harcourt Example Lawyers",
                    "Melbourne",
                    "2022 – present",
                    [
                        "Draft and negotiate supply agreements for retail and logistics clients, with contract values between $200,000 and $9 million.",
                        "Manage a portfolio of 85 retail leases and reduced average turnaround from 21 to 12 days.",
                        "Supervise two graduates and present monthly training on contract drafting.",
                    ],
                ),
                (
                    "Graduate Lawyer",
                    "Example & Partners",
                    "Melbourne",
                    "2020 – 2022",
                    ["Rotated through property, disputes and corporate teams.", "Prepared briefs and chronologies for a four-week trial in the County Court."],
                ),
            ],
        ),
        ("Education", [("Juris Doctor", "University of Example", "Melbourne", "2017 – 2019", ["Dean's list in two years."])]),
        ("Practice areas", "Leasing · Supply contracts · Consumer law · Privacy · Dispute resolution"),
    ],
)
P["pl_logistics"] = dict(
    via="chrome",
    layout="rightbar",
    font="Tahoma",
    size=9,
    accent="#1f2937",
    lang="pl",
    name="Łukasz Wiśniewski",
    contact=["Gdańsk", "lukasz.wisniewski@example.pl", "+48 500 000 000", "Prawo jazdy B, C"],
    summary="Specjalista ds. logistyki z pięcioletnim doświadczeniem w transporcie morskim i drogowym. Dobrze czuję się w pracy z przewoźnikami i dokumentacją celną, szukam stanowiska kierownika zmiany.",
    sections=[
        (
            "Doświadczenie",
            [
                (
                    "Specjalista ds. logistyki",
                    "Bałtyk Przykład Sp. z o.o.",
                    "Gdańsk",
                    "06.2021 – obecnie",
                    [
                        "Planowanie 45 dostaw tygodniowo do sześciu krajów Unii Europejskiej.",
                        "Obniżenie kosztów przestojów o 17% dzięki zmianie harmonogramu załadunków.",
                        "Przygotowywanie zgłoszeń celnych i współpraca z agencją.",
                    ],
                ),
                (
                    "Magazynier",
                    "Centrum Dystrybucji Żuraw",
                    "Gdynia",
                    "09.2019 – 05.2021",
                    ["Kompletowanie zamówień i obsługa wózka widłowego.", "Szkolenie ośmiu nowych pracowników z zasad bezpieczeństwa."],
                ),
            ],
        ),
        ("Wykształcenie", [("Licencjat, logistyka", "Uczelnia Przykładowa", "Gdańsk", "2016 – 2019", [])]),
        ("Umiejętności", "SAP WM, Excel, Incoterms, Odprawy celne, Angielski B2"),
    ],
)
P["gr_architect"] = dict(
    via="chrome",
    layout="grid",
    font="Calibri",
    size=10,
    accent="#2563eb",
    lang="el",
    name="Ελένη Παπαδάκη",
    contact=["Θεσσαλονίκη", "eleni.papadaki@example.gr", "+30 2310 000000"],
    summary="Αρχιτέκτονας με πέντε χρόνια εμπειρίας σε αποκαταστάσεις κτιρίων και μικρές κατοικίες. Συνδυάζω σχεδιασμό και επίβλεψη στο εργοτάξιο, με έμφαση στα φυσικά υλικά.",
    sections=[
        (
            "Εμπειρία",
            [
                (
                    "Αρχιτέκτονας μελετών",
                    "Γραφείο Παράδειγμα",
                    "Θεσσαλονίκη",
                    "2021 – σήμερα",
                    [
                        "Μελέτη αποκατάστασης τριών διατηρητέων κτιρίων συνολικής επιφάνειας 2.400 τ.μ.",
                        "Επίβλεψη συνεργείων και έλεγχος προϋπολογισμού έως 600.000 €.",
                        "Προετοιμασία φακέλων για την πολεοδομία.",
                    ],
                ),
                (
                    "Βοηθός αρχιτέκτονα",
                    "Εργαστήριο Δείγμα",
                    "Βόλος",
                    "2019 – 2021",
                    ["Σχέδια λεπτομερειών για δώδεκα κατοικίες.", "Κατασκευή μακετών και φωτορεαλιστικών εικόνων."],
                ),
            ],
        ),
        ("Δεξιότητες", "AutoCAD, Revit, SketchUp, Photoshop, Αγγλικά C1"),
    ],
)
P["ua_analyst"] = dict(
    via="chrome",
    layout="classic",
    font="'Segoe UI'",
    size=10,
    accent="#0f766e",
    lang="uk",
    name="Оксана Коваленко",
    contact=["Львів", "oksana.kovalenko@example.ua", "+380 32 000 00 00"],
    summary="Фінансова аналітикиня з чотирирічним досвідом у роздрібній торгівлі та страхуванні. Люблю перетворювати складні дані на зрозумілі звіти і шукаю роль у міжнародній команді.",
    sections=[
        (
            "Досвід роботи",
            [
                (
                    "Фінансова аналітикиня",
                    "ТОВ Приклад Маркет",
                    "Львів",
                    "2022 – дотепер",
                    [
                        "Щомісячне прогнозування продажів для 64 магазинів мережі.",
                        "Автоматизація звітності, що зекономила 30 годин на місяць.",
                        "Підготовка бюджету разом із керівниками п'яти відділів.",
                    ],
                ),
                (
                    "Молодша аналітикиня",
                    "Страхова компанія Зразок",
                    "Київ",
                    "2020 – 2022",
                    ["Аналіз збитковості за трьома продуктами.", "Перевірка даних і підготовка презентацій."],
                ),
            ],
        ),
        ("Навички", "Excel · SQL · Power BI · Python · Англійська B2"),
    ],
)
P["jp_designer"] = dict(
    via="chrome",
    layout="formtable",
    font="'Yu Gothic', 'MS Gothic', Meiryo",
    size=9.5,
    accent="#111",
    lang="ja",
    name="佐藤 美咲",
    contact=["東京都世田谷区", "misaki.sato@example.jp", "03-0000-0000"],
    summary="製品デザイナーとして六年間、家庭用品の企画から量産までを担当してきました。使いやすさと製造コストの両立を得意とし、海外の工場との調整経験もあります。",
    sections=[
        (
            "職務経歴",
            [
                (
                    "製品デザイナー",
                    "株式会社サンプル工業",
                    "東京",
                    "2020年4月 – 現在",
                    [
                        "調理器具12点のデザインを担当し、うち3点がシリーズの主力商品となった。",
                        "試作回数を5回から3回に減らし、開発期間を短縮した。",
                        "台湾の工場と週次で仕様を調整した。",
                    ],
                ),
                (
                    "アシスタントデザイナー",
                    "例示デザイン事務所",
                    "横浜",
                    "2018年4月 – 2020年3月",
                    ["展示会用の模型を制作した。", "三次元データの作成と図面の修正を行った。"],
                ),
            ],
        ),
        ("スキル", "SolidWorks, Rhinoceros, KeyShot, Illustrator, 英語"),
    ],
)
P["ae_accountant"] = dict(
    via="chrome",
    layout="rtl",
    font="'Segoe UI', Arial",
    size=10.5,
    accent="#065f46",
    lang="ar",
    name="ليلى حداد",
    contact=["دبي", "layla.haddad@example.ae", "+971 4 000 0000"],
    summary="محاسبة بخبرة خمس سنوات في شركات التجزئة والمقاولات، أعمل على إعداد القوائم المالية والتدقيق الداخلي وأبحث عن دور محاسبة أولى في شركة متوسطة الحجم.",
    sections=[
        (
            "الخبرة",
            [
                (
                    "محاسبة",
                    "شركة المثال للتجارة",
                    "دبي",
                    "2021 – الآن",
                    ["إعداد التقارير المالية الشهرية لستة فروع.", "خفض مدة الإقفال الشهري من 9 أيام إلى 5 أيام.", "متابعة ضريبة القيمة المضافة والموردين."],
                ),
                ("محاسبة مبتدئة", "مؤسسة النموذج", "الشارقة", "2019 – 2021", ["تسجيل القيود اليومية ومطابقة الحسابات البنكية.", "أرشفة الفواتير والعقود."]),
            ],
        ),
        ("المهارات", "Excel, SAP, QuickBooks, VAT"),
    ],
)
P["nl_developer"] = dict(
    via="chrome",
    layout="cards",
    font="'Segoe UI'",
    size=9,
    accent="#7c3aed",
    lang="en",
    name="Sanne de Wit",
    contact=["Utrecht", "sanne.dewit@example.nl", "github.com/example", "+31 30 000 0000"],
    summary="Front-end developer who likes design systems and fast pages. Five years in product teams at a payments company and a news site, usually the person between design and engineering.",
    sections=[
        (
            "Experience",
            [
                (
                    "Front-end Developer",
                    "Voorbeeld Payments",
                    "Utrecht",
                    "2021 – present",
                    [
                        "**Design system:** built 40 shared components used by six product teams.",
                        "**Performance:** cut checkout load time from 4.1 to 1.8 seconds on mobile.",
                        "**Accessibility:** led the audit that brought checkout to WCAG 2.2 AA.",
                    ],
                ),
                (
                    "Junior Developer",
                    "Example Nieuws",
                    "Amsterdam",
                    "2019 – 2021",
                    [
                        "**Live blog:** rebuilt the live blog used during elections by 900,000 readers.",
                        "**Testing:** introduced visual tests and weekly release notes.",
                    ],
                ),
            ],
        ),
        ("Skills", "TypeScript, React, CSS, Playwright, Figma, Node.js"),
    ],
)
P["us_sales"] = dict(
    via="chrome",
    layout="timeline",
    font="Georgia",
    size=9.5,
    accent="#be123c",
    lang="en",
    page="Letter",
    name="Marcus Bell",
    contact=["Denver, CO", "marcus.bell@example.com", "(555) 010-9021"],
    summary="Account executive with seven years selling software to hospitals and school districts. Strong at long sales cycles and at building trust with procurement teams, now looking for a regional manager role.",
    sections=[
        (
            "Experience",
            [
                (
                    "Senior Account Executive",
                    "Summit Example Software",
                    "Denver, CO",
                    "2021 – Present",
                    [
                        "Closed $3.2M in new business in 2024, 128% of quota.",
                        "Won the largest school district contract in the region after a nine-month evaluation.",
                        "Coach four newer reps on discovery calls and territory planning.",
                    ],
                ),
                (
                    "Account Executive",
                    "Example Health Systems",
                    "Boulder, CO",
                    "2017 – 2021",
                    ["Grew a territory of 30 hospitals from $400K to $1.5M in annual revenue.", "Built the demo script that the whole sales team now uses."],
                ),
            ],
        ),
        ("Education", [("B.A. Communication", "Example Mountain University", "Fort Collins, CO", "2013 – 2017", [])]),
        ("Skills", "Salesforce, Contract negotiation, Forecasting, Public tenders, Spanish"),
    ],
)
P["ca_teacher"] = dict(
    via="chrome",
    layout="dense",
    font="'Arial Narrow', Arial",
    size=8.5,
    accent="#374151",
    lang="en",
    page="Letter",
    name="Amara Okafor",
    contact=["Toronto, ON", "amara.okafor@example.ca", "416-555-0100", "OCT certified"],
    summary="Elementary teacher with six years in multilingual classrooms. Experienced in literacy intervention and in working closely with families, and hoping to join a school with a strong arts programme.",
    sections=[
        (
            "Teaching Experience",
            [
                (
                    "Grade 3 Teacher",
                    "Maple Example Public School",
                    "Toronto, ON",
                    "Sept 2021 – Present",
                    [
                        "Teach 26 students, including 11 English language learners, across all core subjects.",
                        "Run a daily reading group that moved 9 of 12 students to grade level within a year.",
                        "Organize the spring concert and the school art show with parent volunteers.",
                        "Mentor student teachers from the local faculty of education each term.",
                    ],
                ),
                (
                    "Grade 5 Teacher",
                    "Lakeshore Example School",
                    "Mississauga, ON",
                    "Sept 2019 – June 2021",
                    [
                        "Moved the full grade online in two weeks and kept attendance above 94%.",
                        "Wrote a unit on local rivers that four other classes now use.",
                        "Coached the junior chess club and the cross-country team.",
                    ],
                ),
                (
                    "Occasional Teacher",
                    "Example District School Board",
                    "Toronto, ON",
                    "2018 – 2019",
                    ["Covered classes from kindergarten to grade 8 in 14 schools.", "Built a bank of ready-to-use lessons for unplanned absences."],
                ),
            ],
        ),
        (
            "Education",
            [
                ("Bachelor of Education", "University of Example", "Toronto, ON", "2016 – 2018", []),
                ("B.A. English", "Example College", "Hamilton, ON", "2012 – 2016", []),
            ],
        ),
        ("Skills", "Literacy intervention, Google Classroom, Differentiated instruction, French B1, First aid"),
    ],
)
P["za_miner"] = dict(
    via="chrome",
    layout="symbols",
    font="Calibri",
    size=10.5,
    accent="#92400e",
    lang="en",
    name="Thabo Nkosi",
    contact=["Rustenburg", "thabo.nkosi@example.co.za", "+27 14 000 0000"],
    summary="Mining engineer with nine years underground in platinum operations. Focused on ventilation and safety, and known for explaining technical plans clearly to crews and to management.",
    sections=[
        (
            "Experience",
            [
                (
                    "Ventilation Engineer",
                    "Example Platinum Mine",
                    "Rustenburg",
                    "2019 – present",
                    [
                        "Redesigned airflow on two levels, lowering average working temperature by 3 °C.",
                        "Lead monthly safety meetings for 220 underground workers.",
                        "Prepare ventilation plans and budgets of R14 million a year.",
                    ],
                ),
                (
                    "Junior Mining Engineer",
                    "Sample Deep Shaft",
                    "Carletonville",
                    "2016 – 2019",
                    ["Planned drilling and blasting for three production sections.", "Recorded zero lost-time injuries in the section during 2018."],
                ),
            ],
        ),
        ("Skills", "Ventsim, Deswik, Rock mechanics, Risk assessment, Setswana"),
    ],
)
# ---- exported by Microsoft Word
P["es_admin"] = dict(
    via="word",
    layout="wtable",
    font="Calibri",
    size=11,
    accent="#1f4e79",
    lang="es",
    name="Carmen Ortuño Vidal",
    contact=["Zaragoza", "carmen.ortuno@example.es", "600 000 000"],
    summary="Administrativa con diez años de experiencia en gestión documental y atención al público. Organizada y discreta, busco un puesto estable en un despacho o en la administración local.",
    sections=[
        (
            "Experiencia laboral",
            [
                (
                    "Administrativa",
                    "Gestoría Ejemplo",
                    "Zaragoza",
                    "2018 – actualidad",
                    [
                        "Tramitación de 300 expedientes al año y archivo digital de la documentación.",
                        "Atención telefónica y presencial a una media de 25 clientes al día.",
                        "Implantación de la factura electrónica en el despacho.",
                    ],
                ),
                (
                    "Auxiliar administrativa",
                    "Clínica Modelo",
                    "Huesca",
                    "2014 – 2018",
                    ["Gestión de citas y cobros.", "Control de existencias y pedidos a proveedores."],
                ),
            ],
        ),
        ("Formación", [("Técnico superior en administración y finanzas", "IES Ejemplo", "Huesca", "2012 – 2014", [])]),
        ("Informática e idiomas", "Word, Excel, A3 Asesor, Sede electrónica, Inglés B1"),
    ],
)
P["at_lawyer"] = dict(
    via="word",
    layout="wjust",
    font="Times New Roman",
    size=11.5,
    accent="#000000",
    lang="de",
    name="Mag. Katharina Moser",
    contact=["Wien", "katharina.moser@example.at", "+43 1 000 0000"],
    summary="Juristin mit Schwerpunkt Arbeitsrecht und fünf Jahren Erfahrung in der Beratung mittelständischer Unternehmen. Ich formuliere klar und verhandle ruhig und suche eine Position in einer Rechtsabteilung.",
    sections=[
        (
            "Berufserfahrung",
            [
                (
                    "Rechtsanwaltsanwärterin",
                    "Kanzlei Muster & Beispiel",
                    "Wien",
                    "2021 – heute",
                    [
                        "Beratung von 40 Unternehmen zu Dienstverträgen, Kündigungen und Betriebsvereinbarungen, schriftlich und in Gesprächen vor Ort.",
                        "Vertretung in 18 Verfahren vor dem Arbeits- und Sozialgericht.",
                        "Aufbau einer Vorlagensammlung, die die Bearbeitungszeit für Standardverträge um 35 % verkürzt hat.",
                    ],
                ),
                (
                    "Gerichtspraxis",
                    "Bezirksgericht Beispielstadt",
                    "Graz",
                    "2020 – 2021",
                    ["Vorbereitung von Entscheidungen im Zivilrecht.", "Protokollführung in Verhandlungen."],
                ),
            ],
        ),
        ("Ausbildung", [("Diplomstudium Rechtswissenschaften", "Universität Beispiel", "Graz", "2014 – 2020", [])]),
        ("Kenntnisse", "Arbeitsrecht, Datenschutz, RIS, Englisch C1, Italienisch B1"),
    ],
)
P["uk_graduate"] = dict(
    via="word",
    layout="wplain",
    font="Cambria",
    size=11,
    accent="#000000",
    lang="en",
    name="Imogen Hartley",
    contact=["Leeds", "imogen.hartley@example.co.uk", "07700 900456"],
    summary="History graduate with internships in museums and publishing. Careful researcher and confident writer, looking for an entry-level role in communications or editorial work.",
    sections=[
        (
            "Education",
            [
                (
                    "BA History, First Class",
                    "University of Example",
                    "Leeds",
                    "2021 – 2024",
                    [
                        "Dissertation on mill workers' letters between 1840 and 1860, awarded the department prize.",
                        "Course representative for 120 students in second and third year.",
                    ],
                )
            ],
        ),
        (
            "Experience",
            [
                (
                    "Editorial Intern",
                    "Example Press",
                    "York",
                    "June 2024 – Present",
                    [
                        "Proofread and fact-check two non-fiction titles a month before they go to the printer.",
                        "Write back-cover copy and catalogue entries, 30 of which have been published.",
                        "Answer author queries and keep the production schedule up to date.",
                    ],
                ),
                (
                    "Museum Assistant",
                    "Sample Industrial Museum",
                    "Leeds",
                    "Summers 2022 and 2023",
                    [
                        "Led guided tours for school groups of up to 35 children.",
                        "Catalogued 600 photographs for the new online collection.",
                        "Helped plan an exhibition on canal trade and wrote its wall texts.",
                    ],
                ),
                (
                    "Café Supervisor",
                    "Corner Example Café",
                    "Leeds",
                    "2020 – 2022",
                    ["Opened and closed the café and trained six new starters.", "Handled stock orders and daily cash reports."],
                ),
            ],
        ),
        (
            "Volunteering",
            [
                "- Reading mentor at a primary school, one afternoon a week for two years.",
                "- Newsletter editor for the university history society, sent to 450 members.",
                "- Steward at the Leeds example half marathon.",
            ],
        ),
        ("Awards", ["- Department prize for best undergraduate dissertation.", "- Travel bursary for archive research in Manchester and Bradford."]),
        ("Skills", "Proofreading, InDesign, WordPress, Archive research, French B2"),
    ],
)
P["br_pharmacist"] = dict(
    via="word",
    layout="wsidebar",
    font="Verdana",
    size=9,
    accent="#0f5132",
    lang="pt",
    name="Rafael Monteiro",
    contact=["Curitiba, PR", "rafael.monteiro@example.com.br", "(41) 0000-0000"],
    summary="Farmacêutico hospitalar com seis anos de atuação em UTI e oncologia. Gosto de trabalhar próximo às equipes médicas e de enfermagem, com foco em segurança do paciente.",
    sections=[
        (
            "Experiência",
            [
                (
                    "Farmacêutico clínico",
                    "Hospital Exemplo",
                    "Curitiba",
                    "2020 – atual",
                    [
                        "Revisão diária de 45 prescrições em terapia intensiva.",
                        "Redução de 28% nos erros de medicação em dois anos.",
                        "Treinamento de residentes e técnicos de farmácia.",
                    ],
                ),
                (
                    "Farmacêutico",
                    "Drogaria Modelo",
                    "Londrina",
                    "2018 – 2020",
                    ["Atendimento e orientação a pacientes crônicos.", "Controle de medicamentos especiais."],
                ),
            ],
        ),
        ("Formação", [("Farmácia", "Universidade Exemplo", "Londrina", "2013 – 2017", [])]),
        ("Competências", "Farmácia clínica, Oncologia, Tasy, Inglês B2, Farmacovigilância"),
    ],
)
P["us_mechanic"] = dict(
    via="word",
    layout="wnested",
    font="Arial",
    size=10.5,
    accent="#7f1d1d",
    lang="en",
    page="Letter",
    name="Dale Hutchins",
    contact=["Tulsa, OK", "dale.hutchins@example.com", "(555) 010-7788"],
    summary="Diesel mechanic and Army veteran with twelve years on trucks and heavy equipment. Used to working alone on road calls and to keeping clear service records, and looking for a lead mechanic job.",
    sections=[
        (
            "Experience",
            [
                (
                    "Diesel Mechanic",
                    "Example Freight Lines",
                    "Tulsa, OK",
                    "2017 – Present",
                    [
                        "Maintain a fleet of 62 trucks and trailers:",
                        ["Preventive service every 25,000 miles", "Brake, clutch and transmission repair", "Roadside calls within 100 miles"],
                        "Cut repeat repairs by 15% by logging every fault code.",
                        "Train new hires on lift and tire safety.",
                    ],
                ),
                (
                    "Wheeled Vehicle Mechanic",
                    "U.S. Army",
                    "Fort Example, TX",
                    "2012 – 2017",
                    ["Serviced 40 tactical vehicles and generators.", "Supervised a four-person maintenance team during two deployments."],
                ),
            ],
        ),
        ("Certifications", ["- ASE Medium/Heavy Truck (T2, T4, T6)", "- Commercial driver license, Class A", "- Forklift operator"]),
        ("Skills", "Diagnostics, Hydraulics, Welding, Cummins INSITE, Parts ordering"),
    ],
)
P["fr_engineer"] = dict(
    via="word",
    layout="wlinks",
    font="Segoe UI",
    size=10,
    accent="#1d4ed8",
    lang="fr",
    name="Mathieu Lefèvre",
    contact=["Nantes", "mathieu.lefevre@example.fr", "06 00 00 00 00"],
    summary="Ingénieur en efficacité énergétique, spécialisé dans la rénovation de bâtiments publics. Je coordonne bureaux d'études et artisans et je veille au respect des coûts et des délais.",
    sections=[
        (
            "Expérience",
            [
                (
                    "Ingénieur efficacité énergétique",
                    "Atelier Exemple",
                    "Nantes",
                    "2020 – aujourd'hui",
                    [
                        "**Écoles :** rénovation de neuf écoles, avec une baisse de 41 % des consommations ([présentation](https://example.com/ecoles)).",
                        "**Audit :** vingt audits énergétiques par an pour des communes de moins de 10 000 habitants.",
                        "**Outils :** création d'un outil de suivi partagé ([démo](https://example.com/outil)) utilisé par trois agences.",
                    ],
                ),
                (
                    "Chargé d'études",
                    "Bureau Modèle",
                    "Rennes",
                    "2017 – 2020",
                    ["**Calculs :** études thermiques réglementaires pour 35 logements.", "**Chantier :** visites et comptes rendus hebdomadaires."],
                ),
            ],
        ),
        ("Formation", [("Diplôme d'ingénieur", "École Exemple", "Nantes", "2012 – 2017", [])]),
        ("Compétences", "Pleiades, Revit, RE2020, Gestion de projet, Anglais C1"),
    ],
)

ICON = ["M12 2a7 7 0 0 0-7 7c0 5 7 13 7 13s7-8 7-13a7 7 0 0 0-7-7z", "M2 5h20v14H2z", "M6 2h12v20H6z", "M3 10h18v8H3z"]


def rich(t):
    t = t.replace("&", "&amp;").replace("<", "&lt;")
    t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
    return re.sub(r"\[(.+?)\]\((.+?)\)", r'<a href="\2">\1</a>', t)


def ul(items):
    out = ""
    for i, it in enumerate(items):
        if isinstance(it, list):
            continue
        sub = ul(items[i + 1]) if i + 1 < len(items) and isinstance(items[i + 1], list) else ""
        out += f"<li>{rich(it)}{sub}</li>"
    return f"<ul>{out}</ul>" if out else ""


def section(title, data, word):
    h = f"<h2>{rich(title)}</h2>"
    if isinstance(data, str):
        return f"<section>{h}<p class='sk'>{rich(data)}</p></section>"
    if isinstance(data[0], str):
        if data[0].startswith("- "):
            return f"<section>{h}{ul([d[2:] for d in data])}</section>"
        return f"<section>{h}" + "".join(f"<p class='pub'>{rich(d)}</p>" for d in data) + "</section>"
    out = ""
    for role, org, place, dates, bl in data:
        if word == "table":
            out += (
                f"<table width='100%'><tr><td width='24%' valign='top'><p>{dates}</p></td><td valign='top'><p><b>{rich(role)}</b><br>"
                f"{rich(org)}, {rich(place)}</p>{ul(bl)}</td></tr></table>"
            )
        elif word:
            out += f"<p><b>{rich(role)}</b>, {rich(org)}, {rich(place)} <i>({dates})</i></p>{ul(bl)}"
        else:
            out += (
                f"<div class='job'><div class='d'>{dates}</div><div class='b'><div class='r'><b>{rich(role)}</b><span class='dt'>{dates}</span></div>"
                f"<div class='o'>{rich(org)}, {rich(place)}</div>{ul(bl)}</div></div>"
            )
    return f"<section>{h}{out}</section>"


BASE = """*{box-sizing:border-box;-webkit-print-color-adjust:exact}body{margin:0;font-family:FONT,sans-serif;font-size:SIZEpt;line-height:1.38;color:#1a1a1a}
.pg{padding:15mm 17mm}h1{margin:0 0 1mm;font-size:2.2em;color:ACC}h2{font-size:1.15em;color:ACC;margin:4.5mm 0 1.5mm}
p{margin:0 0 1mm}ul{margin:.8mm 0 2.5mm;padding-left:5mm}li{margin-bottom:.5mm}.job .d{display:none}.r{display:flex;justify-content:space-between}
.o{font-style:italic}.ct span{margin-right:5mm}"""
CSS = {
    "europass": ".job{display:grid;grid-template-columns:42mm 1fr;gap:5mm}.job .d{display:block;text-align:right;color:ACC}.dt{display:none}h2{border-bottom:.5pt solid ACC;text-transform:uppercase;font-weight:400;padding-left:47mm}.sk,.sum{margin-left:47mm}h1{padding-left:47mm;font-weight:400}.ct{padding-left:47mm}",
    "photo": ".hd{display:flex;gap:8mm;align-items:center;margin-bottom:5mm}.hd svg{width:30mm;height:36mm;flex:none}h2{background:ACC;color:#fff;padding:1mm 3mm}",
    "academic": "body{text-align:justify;line-height:1.3}.pg{padding:0}h1,.ct{text-align:center}h2{font-variant:small-caps;border-bottom:1px solid #000}.pub{padding-left:6mm;text-indent:-6mm}@page{margin:24mm 25mm}",
    "icons": ".ct span{display:inline-flex;align-items:center;gap:1.5mm}.ct svg{width:3.5mm;height:3.5mm;fill:ACC}h2{border-left:3mm solid ACC;padding-left:3mm}ul{list-style:square}li::marker{color:ACC}",
    "elegant": "h1{font-weight:400;letter-spacing:.14em;text-transform:uppercase;text-align:center}.ct{text-align:center}h2{font-weight:400;letter-spacing:.2em;text-transform:uppercase;text-align:center;border-top:.5pt solid #999;padding-top:3mm}ul,.sum{text-align:justify}",
    "rightbar": ".pg{display:grid;grid-template-columns:1fr 58mm;padding:0;min-height:296mm}main{padding:14mm 9mm 14mm 14mm}aside{background:ACC;color:#fff;padding:14mm 7mm}aside h1,aside h2{color:#fff}aside p{margin-bottom:2mm}ul{list-style:'› '}",
    "grid": "section{display:grid;grid-template-columns:34mm 1fr;border-top:1.5pt solid ACC;padding-top:2mm;margin-top:4mm}h2{margin:0;grid-row:1/9}.job,.sk{grid-column:2}ul{list-style:circle}",
    "classic": "h2{border-bottom:1pt solid ACC}",
    "formtable": ".pg>*{margin:-.6pt 0 0;padding:2.5mm 3mm;border:.6pt solid #333}.job{display:grid;grid-template-columns:38mm 1fr;border:.6pt solid #333;margin-top:-.6pt}.job .d{display:block;border-right:.6pt solid #333;padding:2mm}.job .b{padding:2mm}.dt{display:none}h2{margin:0 0 2mm}ul{list-style:'・'}",
    "rtl": "body{direction:rtl}ul{padding:0 5mm 0 0}",
    "cards": "body{background:#f5f3ff}.job,.sk,.sum{background:#fff;border-radius:3mm;padding:3.5mm 4.5mm;margin-bottom:3mm;border:.5pt solid #ddd6fe}ul{list-style:none;padding:0}li{padding-left:4mm;position:relative}li::before{content:'';position:absolute;left:0;top:1.5mm;width:1.8mm;height:1.8mm;border-radius:50%;background:ACC}",
    "timeline": ".job{border-left:1.2pt solid ACC;padding:0 0 2mm 6mm;margin-left:2mm;position:relative}.job::before{content:'';position:absolute;left:-1.75mm;top:1mm;width:3.2mm;height:3.2mm;border-radius:50%;background:ACC}",
    "dense": "body{line-height:1.22}.pg{padding:10mm 12mm}h2{margin:2.5mm 0 .8mm;border-bottom:.4pt solid #777}ul{margin:.3mm 0 1.4mm}li{margin:0}",
    "symbols": "ul{list-style:'✓  '}.job:nth-of-type(2n) ul{list-style:'➤  '}li::marker{color:ACC}h2{border-bottom:2pt dotted ACC}",
}


def chrome_html(p):
    L = p["layout"]
    css = (BASE + CSS[L]).replace("FONT", p["font"]).replace("SIZE", str(p["size"])).replace("ACC", p["accent"])

    def icon(i):
        return f"<svg viewBox='0 0 24 24'><path d='{ICON[i]}'/></svg>" if L == "icons" else ""

    ct = "".join(f"<span>{icon(i)}{rich(c)}</span>" for i, c in enumerate(p["contact"]))
    secs = [section(t, d, "") for t, d in p["sections"]]
    h1, sm = f"<h1>{p['name']}</h1>", f"<p class='sum'>{rich(p['summary'])}</p>"
    if L == "rightbar":
        body = f"<main>{sm}{''.join(secs[:-1])}</main><aside>{h1}{''.join(f'<p>{c}</p>' for c in p['contact'])}{secs[-1]}</aside>"
    elif L == "photo":
        face = (
            f"<svg viewBox='0 0 30 36'><rect width='30' height='36' fill='#ddd'/><circle cx='15' cy='13' r='6' fill='{p['accent']}'/>"
            f"<path d='M3 36c0-10 5-14 12-14s12 4 12 14z' fill='{p['accent']}'/></svg>"
        )
        body = f"<div class='hd'>{face}<div>{h1}<p class='ct'>{ct}</p></div></div>{sm}{''.join(secs)}"
    else:
        body = f"{h1}<p class='ct'>{ct}</p>{sm}{''.join(secs)}"
    return (
        f"<!DOCTYPE html><html lang='{p['lang']}'><head><meta charset='utf-8'><title>CV</title><style>@page{{size:{p.get('page', 'A4')};margin:0}}"
        f"{css}</style></head><body><div class='pg'>{body}</div></body></html>"
    )


def word_html(p):
    L, acc = p["layout"], p["accent"]
    just = "text-align:justify;" if L == "wjust" else ""
    size = "21.59cm 27.94cm" if p.get("page") == "Letter" else "21cm 29.7cm"
    css = (
        f"@page S{{size:{size};margin:2cm 2cm 2cm 2cm}}div.S{{page:S}}body,td,p,li{{font-family:'{p['font']}';font-size:{p['size']}pt}}"
        f"p{{margin:0 0 4pt;{just}}}li{{margin:0 0 2pt;{just}}}h1{{font-family:'{p['font']}';font-size:22pt;color:{acc};margin:0 0 4pt}}"
        f"h2{{font-family:'{p['font']}';font-size:{p['size'] + 2}pt;color:{acc};margin:12pt 0 4pt;border-bottom:solid {acc} .75pt}}a{{color:#1d4ed8}}"
    )
    secs = [section(t, d, "table" if L == "wtable" else "p") for t, d in p["sections"]]
    h1, sm = f"<h1>{p['name']}</h1>", f"<p>{rich(p['summary'])}</p>"
    if L == "wsidebar":
        side = h1 + "".join(f"<p>{c}</p>" for c in p["contact"]) + secs[-1]
        body = (
            f"<table width='100%' cellpadding='8'><tr><td width='32%' valign='top' style='background:#d1e7dd'>{side}</td>"
            f"<td valign='top'>{sm}{''.join(secs[:-1])}</td></tr></table>"
        )
    else:
        body = f"{h1}<p>{' | '.join(p['contact'])}</p>{sm}{''.join(secs)}"
    return (
        f"<html xmlns:w='urn:schemas-microsoft-com:office:word' lang='{p['lang']}'><head><meta charset='utf-8'><title>CV</title>"
        f"<style>{css}</style></head><body><div class='S'>{body}</div></body></html>"
    )


# HTML -> .docx -> PDF. Word hangs without the BackgroundSave and ActivePrinter lines, or if it exports the HTML directly.
# RemoveDocumentInformation(99) keeps the name of whoever runs this out of the files.
WORD_PS = r"""param($dir,$out)
$w=New-Object -ComObject Word.Application; $w.Visible=$false; $w.DisplayAlerts=0
$w.Options.BackgroundSave=$false; $null=$w.ActivePrinter
try { foreach($n in (Get-ChildItem $dir -Filter *.html).BaseName){
  $d=$w.Documents.Open("$dir\$n.html",$false,$true,$false); $d.SaveAs2("$dir\$n.docx",16); $d.Close($false)
  $d=$w.Documents.Open("$dir\$n.docx",$false,$false,$false); $d.RemoveDocumentInformation(99); $d.Repaginate()
  $d.SaveAs2("$out\$n.pdf",17); $d.Close($false) } } finally { $w.Quit() }
"""


def main():
    want = set(sys.argv[1:]) or set(P)
    tmp = Path(tempfile.mkdtemp())
    from browser import find_browser

    browser = find_browser()
    if not browser:
        sys.exit("Needs Chrome, Chromium or Edge (set BROWSER_BIN).")
    for slug in [s for s in P if s in want and P[s]["via"] == "chrome"]:
        src = tmp / f"{slug}.html"
        src.write_text(chrome_html(P[slug]), encoding="utf-8")
        subprocess.run(
            [
                str(browser),
                "--headless=new",
                "--disable-gpu",
                "--no-pdf-header-footer",
                f"--user-data-dir={tmp / 'profile'}",
                f"--print-to-pdf={HERE / (slug + '.pdf')}",
                src.as_uri(),
            ],
            check=True,
            capture_output=True,
            timeout=90,
        )
        print("wrote", slug)
    word = [s for s in P if s in want and P[s]["via"] == "word"]
    if word and sys.platform != "win32":
        print("skipped (need Microsoft Word on Windows):", ", ".join(word))
    elif word:
        d = HERE.parent / "out" / "word"  # not the temp folder: Word can't see the one a Microsoft Store Python gets
        d.mkdir(parents=True, exist_ok=True)
        for old in d.glob("*.*"):
            old.unlink()
        for slug in word:
            (d / f"{slug}.html").write_text(word_html(P[slug]), encoding="utf-8-sig")
        ps = d / "export.ps1"
        ps.write_text(WORD_PS, encoding="utf-8")
        subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps), str(d), str(HERE)], check=True, timeout=180)
        print("wrote with Word:", ", ".join(word))


if __name__ == "__main__":
    main()
