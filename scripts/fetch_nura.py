#!/usr/bin/env python3
"""
Fetch detailed building footprints, PDP buildings, greenery/tree layers from gis.esaulet.kz
and OpenStreetMap (buildings + trees/woods/parks) specifically for Nura district (район Нура).
"""

import json
import time
import urllib.parse
from pathlib import Path
import requests
from shapely.geometry import shape
from shapely.strtree import STRtree
from shapely.validation import make_valid

BASE_DIR = Path(__file__).resolve().parent.parent
NURA_RAW_DIR = BASE_DIR / "data" / "nura_raw"
NURA_RAW_DIR.mkdir(parents=True, exist_ok=True)

ESULET_BASE = "https://gis.esaulet.kz/server/rest/services"
HEADERS = {"User-Agent": "AstanaGenplanDiff/1.0"}


def load_nura_polygon():
    with open(BASE_DIR / "web" / "data" / "raiony.geojson", "r", encoding="utf-8") as f:
        raiony = json.load(f)
    nura_feat = [ft for ft in raiony["features"] if ft["properties"]["name"] == "Нура"][0]
    geom = shape(nura_feat["geometry"])
    if not geom.is_valid:
        geom = make_valid(geom)
    return geom


def esri_geom_to_geojson(geom: dict) -> dict | None:
    if not geom:
        return None
    if "rings" in geom:
        rings = geom["rings"]
        if not rings:
            return None
        return {"type": "Polygon", "coordinates": rings}
    if "paths" in geom:
        paths = geom["paths"]
        if len(paths) == 1:
            return {"type": "LineString", "coordinates": paths[0]}
        return {"type": "MultiLineString", "coordinates": paths}
    if "x" in geom and "y" in geom:
        return {"type": "Point", "coordinates": [geom["x"], geom["y"]]}
    return None


def fetch_batch(query_url: str, batch_ids: list[int], out_fields: str) -> list[dict]:
    id_str = ",".join(str(x) for x in batch_ids)
    for fmt in ("geojson", "pjson"):
        for attempt in range(3):
            try:
                r = requests.post(
                    query_url,
                    data={
                        "objectIds": id_str,
                        "outFields": out_fields,
                        "outSR": "4326",
                        "f": fmt,
                    },
                    headers=HEADERS,
                    timeout=60,
                )
                r.raise_for_status()
                d = r.json()
                if "error" in d:
                    raise ValueError(d["error"])
                if fmt == "geojson":
                    return d.get("features", [])
                return [
                    {
                        "type": "Feature",
                        "properties": f.get("attributes", {}),
                        "geometry": esri_geom_to_geojson(f.get("geometry")),
                    }
                    for f in d.get("features", [])
                    if f.get("geometry")
                ]
            except Exception:
                time.sleep(1.2 * (attempt + 1))
    if len(batch_ids) > 1:
        mid = len(batch_ids) // 2
        return fetch_batch(query_url, batch_ids[:mid], out_fields) + fetch_batch(
            query_url, batch_ids[mid:], out_fields
        )
    return []


def fetch_arcgis_nura(service_path: str, out_file: Path, out_fields: str, nura_geom, page_size: int = 500):
    if out_file.exists() and out_file.stat().st_size > 100:
        print(f"[skip] {out_file.name} already exists")
        return

    query_url = f"{ESULET_BASE}/{urllib.parse.quote(service_path, safe='/')}/query"
    minx, miny, maxx, maxy = nura_geom.bounds
    bbox_str = f"{minx},{miny},{maxx},{maxy}"

    ids_resp = requests.get(
        query_url,
        params={
            "where": "1=1",
            "geometry": bbox_str,
            "geometryType": "esriGeometryEnvelope",
            "inSR": "4326",
            "spatialRel": "esriSpatialRelIntersects",
            "returnIdsOnly": "true",
            "f": "pjson",
        },
        headers=HEADERS,
        timeout=45,
    )
    ids_resp.raise_for_status()
    object_ids = sorted(ids_resp.json().get("objectIds") or [])
    total = len(object_ids)
    print(f"[fetch] {service_path} (Nura bbox) -> {total} IDs")

    kept = []
    fetched_cnt = 0
    for i in range(0, total, page_size):
        batch = object_ids[i : i + page_size]
        feats = fetch_batch(query_url, batch, out_fields)
        fetched_cnt += len(feats)
        for ft in feats:
            g = ft.get("geometry")
            if not g:
                continue
            try:
                sg = shape(g)
                if not sg.is_empty and nura_geom.intersects(sg.representative_point()):
                    kept.append(ft)
            except Exception:
                continue
        if (i // page_size) % 10 == 0 or i + page_size >= total:
            print(f"  fetched {fetched_cnt}/{total}, kept inside Nura: {len(kept)}")

    with open(out_file, "w", encoding="utf-8") as f:
        json.dump({"type": "FeatureCollection", "features": kept}, f, ensure_ascii=False)
    print(f"  saved {out_file.name}: {len(kept)} features inside Nura")


def fetch_osm_nura_greenery(out_file: Path, nura_geom):
    if out_file.exists() and out_file.stat().st_size > 100:
        print(f"[skip] {out_file.name} already exists")
        return

    minx, miny, maxx, maxy = nura_geom.bounds
    q = f"""
    [out:json][timeout:60];
    (
      node["natural"="tree"]({miny},{minx},{maxy},{maxx});
      way["natural"~"wood|scrub|tree_row"]({miny},{minx},{maxy},{maxx});
      way["landuse"~"forest|meadow|recreation_ground|orchard"]({miny},{minx},{maxy},{maxx});
      relation["landuse"~"forest|recreation_ground"]({miny},{minx},{maxy},{maxx});
      way["leisure"~"park|garden"]({miny},{minx},{maxy},{maxx});
      relation["leisure"~"park|garden"]({miny},{minx},{maxy},{maxx});
    );
    out geom;
    """
    print("[osm] fetching Nura greenery & mapped trees...")
    r = requests.get("https://overpass.openstreetmap.fr/api/interpreter", params={"data": q}, headers=HEADERS, timeout=75)
    r.raise_for_status()
    data = r.json()

    feats = []
    for el in data.get("elements", []):
        tags = el.get("tags", {})
        el_type = el.get("type")
        geom = None
        if el_type == "node":
            geom = {"type": "Point", "coordinates": [el["lon"], el["lat"]]}
        elif el_type == "way" and "geometry" in el:
            coords = [[pt["lon"], pt["lat"]] for pt in el["geometry"]]
            if len(coords) >= 4 and coords[0] == coords[-1] and tags.get("natural") != "tree_row":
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

        feats.append({
            "type": "Feature",
            "properties": {
                "osm_id": f"{el_type}/{el.get('id')}",
                "name": tags.get("name") or tags.get("name:ru") or tags.get("natural") or tags.get("landuse") or tags.get("leisure"),
                "natural": tags.get("natural"),
                "landuse": tags.get("landuse"),
                "leisure": tags.get("leisure"),
                "leaf_type": tags.get("leaf_type"),
            },
            "geometry": geom,
        })

    with open(out_file, "w", encoding="utf-8") as f:
        json.dump({"type": "FeatureCollection", "features": feats}, f, ensure_ascii=False)
    print(f"  saved {out_file.name}: {len(feats)} OSM greenery features inside Nura")


def fetch_osm_nura_buildings(out_file: Path, nura_geom):
    if out_file.exists() and out_file.stat().st_size > 100:
        print(f"[skip] {out_file.name} already exists")
        return

    minx, miny, maxx, maxy = nura_geom.bounds
    midx = (minx + maxx) / 2.0
    midy = (miny + maxy) / 2.0
    tiles = [
        (minx, miny, midx, midy),
        (midx, miny, maxx, midy),
        (minx, midy, midx, maxy),
        (midx, midy, maxx, maxy),
    ]
    seen_ids = set()
    feats = []
    for idx, (wx, wy, ex, ey) in enumerate(tiles, 1):
        q = f"""[out:json][timeout:60];(way["building"]({wy},{wx},{ey},{ex}););out geom;"""
        print(f"[osm] fetching Nura buildings tile {idx}/4...")
        for attempt in range(3):
            try:
                r = requests.get("https://overpass.openstreetmap.fr/api/interpreter", params={"data": q}, headers=HEADERS, timeout=75)
                r.raise_for_status()
                data = r.json()
                break
            except Exception as exc:
                if attempt == 2:
                    raise
                print(f"  retry {attempt+1}: {exc}")
                time.sleep(3)

        for el in data.get("elements", []):
            oid = el.get("id")
            if oid in seen_ids or "geometry" not in el:
                continue
            coords = [[pt["lon"], pt["lat"]] for pt in el["geometry"]]
            if len(coords) < 4 or coords[0] != coords[-1]:
                continue
            geom = {"type": "Polygon", "coordinates": [coords]}
            try:
                sg = shape(geom)
                if not nura_geom.intersects(sg.representative_point()):
                    continue
            except Exception:
                continue
            seen_ids.add(oid)
            tags = el.get("tags", {})
            feats.append({
                "type": "Feature",
                "properties": {
                    "osm_id": f"way/{oid}",
                    "name": tags.get("name") or tags.get("name:ru") or "",
                    "building": tags.get("building"),
                    "levels": tags.get("building:levels"),
                    "start_date": tags.get("start_date"),
                    "addr": f"{tags.get('addr:street', '')} {tags.get('addr:housenumber', '')}".strip(),
                },
                "geometry": geom,
            })
        time.sleep(1.5)

    with open(out_file, "w", encoding="utf-8") as f:
        json.dump({"type": "FeatureCollection", "features": feats}, f, ensure_ascii=False)
    print(f"  saved {out_file.name}: {len(feats)} OSM buildings inside Nura")


def main():
    nura_geom = load_nura_polygon()
    print("Loaded Nura polygon bounds:", [round(x, 4) for x in nura_geom.bounds])

    fetch_arcgis_nura(
        "Открытый_контур/MapServer/7",
        NURA_RAW_DIR / "nura_pdp_bld.geojson",
        "OBJECTID,NAME,FLOOR,SHAPE_Area",
        nura_geom,
        page_size=1000,
    )
    fetch_arcgis_nura(
        "Открытый_контур/MapServer/15",
        NURA_RAW_DIR / "nura_exist_bld.geojson",
        "OBJECTID,NAME_STREETS,NUMBER_1,FLOOR,SHAPE_Area",
        nura_geom,
        page_size=1000,
    )
    fetch_arcgis_nura(
        "Zdaniya_sooruzheniya/MapServer/0",
        NURA_RAW_DIR / "nura_zdaniya_soor.geojson",
        "OBJECTID,NAME,NAME_OBJECT,AMOUNT_APART,NUMBER_STOREYS,FUNCTIONAL,PURPOSE,ADDRESS,Shape_Area",
        nura_geom,
        page_size=1000,
    )
    fetch_arcgis_nura(
        "Открытый_контур/MapServer/26",
        NURA_RAW_DIR / "nura_green_geoportal.geojson",
        "OBJECTID,NAME,SHAPE_Area",
        nura_geom,
        page_size=1000,
    )
    fetch_osm_nura_greenery(NURA_RAW_DIR / "nura_osm_greenery.geojson", nura_geom)
    fetch_osm_nura_buildings(NURA_RAW_DIR / "nura_osm_buildings.geojson", nura_geom)
    print("All Nura raw datasets fetched.")


if __name__ == "__main__":
    main()
