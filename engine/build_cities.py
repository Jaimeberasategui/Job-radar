"""Rebuild shared/cities.tsv and shared/countries.tsv from GeoNames (CC BY 4.0).

  python engine/build_cities.py path/to/cities15000.zip path/to/countryInfo.txt
Both files are at https://download.geonames.org/export/dump/"""

import io
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from places import ALSO, SHARED, norm  # noqa: E402

CREDIT = "Data: GeoNames (https://www.geonames.org), CC BY 4.0. Built by engine/build_cities.py\n"
rows = [l.rstrip("\n").split("\t") for l in Path(sys.argv[2]).read_text(encoding="utf-8").splitlines() if l and l[0] != "#"]
(SHARED / "countries.tsv").write_text(
    "# Countries: code, name, continent, currency. "
    + CREDIT
    + "\n".join(f"{r[0]}\t{r[4]}\t{r[8]}\t{r[10]}" for r in sorted(rows, key=lambda r: -int(r[7] or 0)))
    + "\n",
    encoding="utf-8",
)

rows = [l.split("\t") for l in io.TextIOWrapper(zipfile.ZipFile(sys.argv[1]).open("cities15000.txt"), encoding="utf-8")]
alias = {n: g for g in ALSO for n in g}
out, seen = [], set()
for r in sorted(rows, key=lambda r: -int(r[14] or 0)):
    if r[7] == "PPLX":  # a district of a bigger city
        continue
    names = {norm(r[1]), norm(r[2])}
    for n in list(names):
        names |= set(alias.get(n, ()))
    for n in sorted(names - {""}):
        if (n, r[8]) not in seen:  # the biggest one of that name in each country
            seen.add((n, r[8]))
            out.append(f"{n}\t{r[8]}\t{float(r[4]):.4f}\t{float(r[5]):.4f}\t{r[1]}")
(SHARED / "cities.tsv").write_text("# Cities over 15,000 people, biggest first. " + CREDIT + "\n".join(out) + "\n", encoding="utf-8")
print(len(out), "names")
