"""One-off: turn es-atlas / world-atlas TopoJSON into small SVG-path files for the radar map.

  python -I build_geo.py <es-atlas package dir> <world-atlas package dir>

Writes site/geo/europe.json, site/geo/spain.json, site/geo/r<CCAA>.json (municipalities per
autonomous community) and data/munis.json (municipality gazetteer for geocoding).
Each view file: {w, h, lon0, lat0, k, shapes: [{id, name, d, cx, cy}]}; x = (lon-lon0)*k*cos(lat0), y = (lat0-lat)*k.
"""

import json
import math
import sys
from pathlib import Path

from shapely.geometry import MultiPolygon, Polygon
from shapely.ops import unary_union

sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
HERE = Path(__file__).resolve().parent.parent / "shared"
GEO = HERE / "assets" / "geo"
# INE province code -> autonomous community code
PROV = {
    "04": "01",
    "11": "01",
    "14": "01",
    "18": "01",
    "21": "01",
    "23": "01",
    "29": "01",
    "41": "01",
    "22": "02",
    "44": "02",
    "50": "02",
    "33": "03",
    "07": "04",
    "35": "05",
    "38": "05",
    "39": "06",
    "05": "07",
    "09": "07",
    "24": "07",
    "34": "07",
    "37": "07",
    "40": "07",
    "42": "07",
    "47": "07",
    "49": "07",
    "02": "08",
    "13": "08",
    "16": "08",
    "19": "08",
    "45": "08",
    "08": "09",
    "17": "09",
    "25": "09",
    "43": "09",
    "03": "10",
    "12": "10",
    "46": "10",
    "06": "11",
    "10": "11",
    "15": "12",
    "27": "12",
    "32": "12",
    "36": "12",
    "28": "13",
    "30": "14",
    "31": "15",
    "01": "16",
    "48": "16",
    "20": "16",
    "26": "17",
    "51": "18",
    "52": "19",
}
CANARY_SHIFT = (5.5, 7.5)  # inset: move the Canaries north-east, next to the peninsula


def decode(topo, obj):
    tr = topo.get("transform")
    arcs = []
    for a in topo["arcs"]:
        x = y = 0
        pts = []
        for p in a:
            if tr:
                x += p[0]
                y += p[1]
                pts.append((x * tr["scale"][0] + tr["translate"][0], y * tr["scale"][1] + tr["translate"][1]))
            else:
                pts.append(tuple(p))
        arcs.append(pts)

    def ring(ids):
        out = []
        for i in ids:
            a = arcs[i] if i >= 0 else arcs[~i][::-1]
            out.extend(a if not out else a[1:])
        return out

    res = []
    for g in topo["objects"][obj]["geometries"]:
        polys = []
        if g["type"] == "Polygon":
            polys = [g["arcs"]]
        elif g["type"] == "MultiPolygon":
            polys = g["arcs"]
        geoms = []
        for p in polys:
            rings = [ring(r) for r in p]
            if len(rings[0]) >= 4:
                geoms.append(Polygon(rings[0], [r for r in rings[1:] if len(r) >= 4]).buffer(0))
        if geoms:
            res.append((str(g.get("id", "")), (g.get("properties") or {}).get("name", ""), unary_union(geoms)))
    return res


def view(items, w, pad=12, tol_px=0.6, shift=None):
    allg = unary_union([g for _, _, g in items])
    lon0, lat0 = allg.bounds[0], allg.bounds[3]
    c = math.cos(math.radians((allg.bounds[1] + allg.bounds[3]) / 2))
    k = (w - 2 * pad) / ((allg.bounds[2] - allg.bounds[0]) * c)
    h = round((allg.bounds[3] - allg.bounds[1]) * k + 2 * pad)

    def P(lon, lat):
        return ((lon - lon0) * k * c + pad, (lat0 - lat) * k + pad)

    shapes = []
    for i, name, g in items:
        polys = g.geoms if isinstance(g, MultiPolygon) else [g]
        d = []
        for p in polys:
            if p.is_empty:
                continue
            for r in [p.exterior, *p.interiors]:
                pts = [P(*xy) for xy in r.coords]
                rr = Polygon(pts).exterior.simplify(tol_px)
                cs = list(rr.coords)
                if len(cs) < 4:
                    continue
                d.append("M" + "L".join(f"{x:.1f},{y:.1f}" for x, y in cs[:-1]) + "Z")
        if not d:
            continue
        pt = g.representative_point()
        cx, cy = P(pt.x, pt.y)
        shapes.append({"id": i, "name": name, "d": "".join(d), "cx": round(cx, 1), "cy": round(cy, 1)})
    return {"w": w, "h": h, "lon0": lon0, "lat0": lat0, "k": k, "c": c, "pad": pad, "shapes": shapes}


def shift_canary(items):
    from shapely.affinity import translate

    out = []
    for i, n, g in items:
        polys = g.geoms if isinstance(g, MultiPolygon) else [g]
        moved = [translate(p, *CANARY_SHIFT) if p.centroid.y < 30 else p for p in polys]
        out.append((i, n, unary_union(moved)))
    return out


def main(es_dir, w_dir):
    GEO.mkdir(parents=True, exist_ok=True)
    es = json.loads((Path(es_dir) / "es" / "municipalities.json").read_text(encoding="utf-8"))
    regions = shift_canary(decode(es, "autonomous_regions"))
    sp = view(regions, 900, tol_px=0.7)
    sp["canary_shift"] = CANARY_SHIFT
    (GEO / "spain.json").write_text(json.dumps(sp, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    munis = decode(es, "municipalities")
    gaz = {}
    byreg = {}
    for i, n, g in munis:
        reg = PROV.get(i[:2])
        if not reg:
            continue
        pt = g.representative_point()
        gaz[i] = {"name": n, "lon": round(pt.x, 4), "lat": round(pt.y, 4), "region": reg}
        byreg.setdefault(reg, []).append((i, n, g))
    for reg, items in byreg.items():
        v = view(items, 900, tol_px=0.9)
        v["region"] = reg
        (GEO / f"r{reg}.json").write_text(json.dumps(v, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    (HERE / "munis.json").write_text(json.dumps(gaz, ensure_ascii=False), encoding="utf-8")
    w = json.loads((Path(w_dir) / "countries-50m.json").read_text(encoding="utf-8"))
    from shapely.geometry import box

    clip = box(-11.5, 34.5, 31, 60.5)
    eu = []
    for i, n, g in decode(w, "countries"):
        cg = g.intersection(clip)
        if not cg.is_empty and cg.area > 0.02:
            eu.append((i, n, cg))
    ev = view(eu, 900, tol_px=0.8)
    (GEO / "europe.json").write_text(json.dumps(ev, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    for f in sorted(GEO.glob("*.json")):
        print(f.name, f.stat().st_size)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
