#!/usr/bin/env python3
"""
Fetch year-tagged datasets for Nura district:
1. OSM construction objects with `out meta` (to get exact 2024/2025/2026 mapping/update years).
2. Hosted/Жилые_здания_ПДП (residential PDP footprints with apartments, population, floor, approval date).
"""

import json
import time
from pathlib import Path
import requests
from shapely.geometry import shape
from scripts.fetch_nura import load_nura_polygon, fetch_arcgis_nura, HEADERS

BASE_DIR = Path(__file__).resolve().parent.parent
NURA_RAW_DIR = BASE_DIR / "data" / "nura_raw"
NURA_RAW_DIR.mkdir(parents=True, exist_ok=True)


def fetch_osm_nura_construction_meta(out_file: Path, nura_geom):
    minx, miny, maxx, maxy = nura_geom.bounds
    q = f"""
    [out:json][timeout:60];
    (
      way["building"="construction"]({miny},{minx},{maxy},{maxx});
      relation["building"="construction"]({miny},{minx},{maxy},{maxx});
      way["landuse"="construction"]({miny},{minx},{maxy},{maxx});
      relation["landuse"="construction"]({miny},{minx},{maxy},{maxx});
      way["highway"="construction"]({miny},{minx},{maxy},{maxx});
    );
    out meta geom;
    """
    print("[osm] fetching Nura construction with meta timestamps...")
    r = requests.get("https://overpass.openstreetmap.fr/api/interpreter", params={"data": q}, headers=HEADERS, timeout=75)
    r.raise_for_status()
    data = r.json()

    feats = []
    for el in data.get("elements", []):
        tags = el.get("tags", {})
        el_type = el.get("type")
        geom = None
        if el_type == "way" and "geometry" in el:
            coords = [[pt["lon"], pt["lat"]] for pt in el["geometry"]]
            if len(coords) >= 4 and coords[0] == coords[-1] and not tags.get("highway"):
                geom = {"type": "Polygon", "coordinates": [coords]}
            elif len(coords) >= 2:
                geom = {"type": "LineString", "coordinates": coords}
        elif el_type == "relation" and "members" in el:
            outers = []
            for m in el["members"]:
                if m.get("role") == "outer" and "geometry" in m:
                    ring = [[pt["lon"], pt["lat"]] for pt in m["geometry"]]
                    if len(ring) >= 4:
                        if ring[0] != ring[-1]:
                            ring.append(ring[0])
                        outers.append([ring])
            if len(outers) == 1:
                geom = {"type": "Polygon", "coordinates": outers[0]}
            elif len(outers) > 1:
                geom = {"type": "MultiPolygon", "coordinates": outers}

        if not geom:
            continue
        try:
            sg = shape(geom)
            if not nura_geom.intersects(sg.representative_point()):
                continue
        except Exception:
            continue

        ts = el.get("timestamp", "")
        year_tag = None
        for y in ("2026", "2025", "2024", "2023"):
            if str(tags.get("start_date", "")).startswith(y) or str(tags.get("opening_date", "")).startswith(y):
                year_tag = int(y)
                break
        if year_tag is None and len(ts) >= 4 and ts[:4].isdigit():
            yr = int(ts[:4])
            year_tag = 2026 if yr >= 2026 else (2025 if yr == 2025 else 2024)

        feats.append({
            "type": "Feature",
            "properties": {
                "osm_id": f"{el_type}/{el.get('id')}",
                "name": tags.get("name") or tags.get("name:ru") or tags.get("construction") or "Строительный объект",
                "building": tags.get("building"),
                "landuse": tags.get("landuse"),
                "highway": tags.get("highway"),
                "levels": tags.get("building:levels"),
                "operator": tags.get("operator") or tags.get("developer"),
                "start_date": tags.get("start_date"),
                "opening_date": tags.get("opening_date"),
                "timestamp": ts,
                "osm_year": year_tag or 2025,
                "addr": f"{tags.get('addr:street', '')} {tags.get('addr:housenumber', '')}".strip(),
            },
            "geometry": geom,
        })

    with open(out_file, "w", encoding="utf-8") as f:
        json.dump({"type": "FeatureCollection", "features": feats}, f, ensure_ascii=False)
    print(f"  saved {out_file.name}: {len(feats)} meta-tagged construction features in Nura")


def main():
    nura_geom = load_nura_polygon()
    fetch_osm_nura_construction_meta(NURA_RAW_DIR / "nura_osm_construction_meta.geojson", nura_geom)
    fetch_arcgis_nura(
        "Hosted/Жилые_здания_ПДП/FeatureServer/0",
        NURA_RAW_DIR / "nura_zhil_pdp.geojson",
        "objectid,name,floor,etazhi,number_apart,population,data_approv,data_in,note_,SHAPE__Area",
        nura_geom,
        page_size=1000,
    )


if __name__ == "__main__":
    main()
