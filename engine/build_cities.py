"""Rebuild shared/cities.tsv from GeoNames (CC BY 4.0).  python engine/build_cities.py path/to/cities15000.zip
Get the file at https://download.geonames.org/export/dump/cities15000.zip"""
import io
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from places import ALSO, SHARED, norm  # noqa: E402

rows = [l.split("\t") for l in io.TextIOWrapper(zipfile.ZipFile(sys.argv[1]).open("cities15000.txt"), encoding="utf-8")]
alias = {n: g for g in ALSO for n in g}
out, seen = [], set()
for r in sorted(rows, key=lambda r: -int(r[14] or 0)):
    names = {norm(r[1]), norm(r[2])}
    for n in list(names):
        names |= set(alias.get(n, ()))
    for n in sorted(names - {""}):
        if (n, r[8]) not in seen:  # the biggest one of that name in each country
            seen.add((n, r[8]))
            out.append(f"{n}\t{r[8]}\t{float(r[4]):.4f}\t{float(r[5]):.4f}")
head = "# Cities over 15,000 people. Data: GeoNames (https://www.geonames.org), CC BY 4.0. Built by engine/build_cities.py\n"
(SHARED / "cities.tsv").write_text(head + "\n".join(out) + "\n", encoding="utf-8")
print(len(out), "names")
