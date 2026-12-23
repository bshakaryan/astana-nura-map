#!/usr/bin/env python3
"""
Download Astana Master Plan (Genplan) layers from gis.esaulet.kz
and current construction sites from OpenStreetMap (Overpass API).
"""

import json
import math
import os
import time
import urllib.parse
from pathlib import Path
import requests

BASE_DIR = Path(__file__).resolve().parent.parent
RAW_DIR = BASE_DIR / "data" / "raw"
RASTER_DIR = BASE_DIR / "web" / "data" / "rasters"
RAW_DIR.mkdir(parents=True, exist_ok=True)
RASTER_DIR.mkdir(parents=True, exist_ok=True)

ESULET_BASE = "https://gis.esaulet.kz/server/rest/services"
HEADERS = {"User-Agent": "AstanaGenplanDiff/1.0"}

# Astana bounding box in WGS84
ASTANA_BBOX = (71.18, 50.98, 71.72, 51.32)  # (west, south, east, north)


def mercator_to_latlon(x: float, y: float) -> tuple[float, float]:
    r = 6378137.0
    lon = math.degrees(x / r)
    lat = math.degrees(2.0 * math.atan(math.exp(y / r)) - math.pi / 2.0)
    return lat, lon


def esri_geom_to_geojson(geom: dict) -> dict | None:
    if not geom:
        return None
    if "rings" in geom:
        rings = geom["rings"]
        if not rings:
            return None
        if len(rings) == 1:
            return {"type": "Polygon", "coordinates": rings}
        return {"type": "Polygon", "coordinates": rings}
    if "paths" in geom:
        paths = geom["paths"]
        if len(paths) == 1:
            return {"type": "LineString", "coordinates": paths[0]}
        return {"type": "MultiLineString", "coordinates": paths}
    if "x" in geom and "y" in geom:
        return {"type": "Point", "coordinates": [geom["x"], geom["y"]]}
    return None


def fetch_arcgis_geojson(service_path: str, out_file: Path, out_fields: str = "*", page_size: int = 500) -> dict:
    if out_file.exists() and out_file.stat().st_size > 100:
        print(f"[skip] {out_file.name} already exists ({out_file.stat().st_size // 1024} KB)")
        with open(out_file, "r", encoding="utf-8") as f:
            return json.load(f)

    query_url = f"{ESULET_BASE}/{urllib.parse.quote(service_path, safe='/')}/query"

    ids_resp = requests.get(
        query_url,
        params={"where": "1=1", "returnIdsOnly": "true", "f": "pjson"},
        headers=HEADERS,
        timeout=30,
    )
    ids_resp.raise_for_status()
    object_ids = sorted(ids_resp.json().get("objectIds") or [])
    total = len(object_ids)
    print(f"[fetch] {service_path} -> {total} features")

    all_features = []
    for i in range(0, total, page_size):
        batch_ids = object_ids[i : i + page_size]
        id_str = ",".join(str(x) for x in batch_ids)
        feats = []
        for fmt in ("geojson", "pjson"):
            payload = {
                "objectIds": id_str,
                "outFields": out_fields,
                "outSR": "4326",
                "f": fmt,
            }
            ok = False
            for attempt in range(3):
                try:
                    resp = requests.post(query_url, data=payload, headers=HEADERS, timeout=60)
                    resp.raise_for_status()
                    data = resp.json()
                    if "error" in data:
                        raise ValueError(data["error"])
                    if fmt == "geojson":
                        feats = data.get("features", [])
                    else:
                        feats = [
                            {
                                "type": "Feature",
                                "properties": f.get("attributes", {}),
                                "geometry": esri_geom_to_geojson(f.get("geometry")),
                            }
                            for f in data.get("features", [])
                            if f.get("geometry")
                        ]
                    ok = True
                    break
                except Exception as exc:
                    if attempt == 2:
                        print(f"  {fmt} failed for batch {i}..{i+len(batch_ids)}: {exc}")
                    else:
                        time.sleep(1.5 * (attempt + 1))
            if ok:
                break

        all_features.extend(feats)
        print(f"  {len(all_features)}/{total}")

    geojson = {"type": "FeatureCollection", "features": all_features}
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(geojson, f, ensure_ascii=False)
    print(f"  saved {out_file.name} ({len(all_features)} features)")
    return geojson


def fetch_osm_construction(out_file: Path) -> dict:
    if out_file.exists() and out_file.stat().st_size > 100:
        print(f"[skip] {out_file.name} already exists")
        with open(out_file, "r", encoding="utf-8") as f:
            return json.load(f)

    w, s, e, n = ASTANA_BBOX
    query = f"""
    [out:json][timeout:60];
    (
      way["building"="construction"]({s},{w},{n},{e});
      relation["building"="construction"]({s},{w},{n},{e});
      way["landuse"="construction"]({s},{w},{n},{e});
      relation["landuse"="construction"]({s},{w},{n},{e});
      way["highway"="construction"]({s},{w},{n},{e});
      way["building"]["start_date"~"^202[4-6]"]({s},{w},{n},{e});
    );
    out geom;
    """
    mirrors = [
        "https://overpass.openstreetmap.fr/api/interpreter",
        "https://overpass.private.coffee/api/interpreter",
    ]
    data = None
    for mirror in mirrors:
        try:
            print(f"[osm] querying {mirror} ...")
            resp = requests.get(mirror, params={"data": query}, headers=HEADERS, timeout=75)
            resp.raise_for_status()
            data = resp.json()
            break
        except Exception as exc:
            print(f"  mirror failed ({mirror}): {exc}")

    if data is None:
        raise RuntimeError("All Overpass mirrors failed")

    features = []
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

        if geom is None:
            continue

        category = "construction"
        if tags.get("highway") == "construction":
            category = "road_construction"
        elif tags.get("start_date", "").startswith(("2024", "2025", "2026")) and tags.get("building") != "construction":
            category = "recent_built"

        features.append({
            "type": "Feature",
            "properties": {
                "osm_id": f"{el_type}/{el.get('id')}",
                "name": tags.get("name") or tags.get("name:ru") or tags.get("name:kk") or tags.get("construction") or "Строительный объект",
                "category": category,
                "building": tags.get("building"),
                "landuse": tags.get("landuse"),
                "highway": tags.get("highway"),
                "construction": tags.get("construction"),
                "operator": tags.get("operator") or tags.get("developer"),
                "start_date": tags.get("start_date"),
                "opening_date": tags.get("opening_date") or tags.get("check_date"),
                "levels": tags.get("building:levels"),
                "addr": f"{tags.get('addr:street', '')} {tags.get('addr:housenumber', '')}".strip(),
            },
            "geometry": geom,
        })

    geojson = {"type": "FeatureCollection", "features": features}
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(geojson, f, ensure_ascii=False)
    print(f"  saved {out_file.name} ({len(features)} OSM features)")
    return geojson


def fetch_raster_overlay(service_name: str, out_png: Path, meta_dict: dict, key: str, size: str = "2400,1800"):
    if out_png.exists() and key in meta_dict:
        print(f"[skip] raster {out_png.name} already exists")
        return

    w, s, e, n = ASTANA_BBOX
    export_url = f"{ESULET_BASE}/{urllib.parse.quote(service_name, safe='/')}/MapServer/export"
    params = {
        "bbox": f"{w},{s},{e},{n}",
        "bboxSR": "4326",
        "imageSR": "3857",
        "size": size,
        "format": "png32",
        "transparent": "true",
        "f": "pjson",
    }
    print(f"[raster] exporting {service_name} ...")
    resp = requests.get(export_url, params=params, headers=HEADERS, timeout=60)
    resp.raise_for_status()
    info = resp.json()
    href = info.get("href")
    ext = info.get("extent")
    if not href or not ext:
        print(f"  warning: failed to export {service_name}: {info}")
        return

    img_resp = requests.get(href, headers=HEADERS, timeout=60)
    img_resp.raise_for_status()
    with open(out_png, "wb") as f:
        f.write(img_resp.content)

    south, west = mercator_to_latlon(ext["xmin"], ext["ymin"])
    north, east = mercator_to_latlon(ext["xmax"], ext["ymax"])
    meta_dict[key] = {
        "file": f"data/rasters/{out_png.name}",
        "bounds": [[south, west], [north, east]],
        "width": info.get("width"),
        "height": info.get("height"),
    }
    print(f"  saved {out_png.name} ({len(img_resp.content) // 1024} KB)")


def main():
    # 1. Vector layers from gis.esaulet.kz
    arcgis_layers = [
        ("Hosted/raiony_2026/FeatureServer/0", RAW_DIR / "raiony_2026.geojson", "objectid,name,name_object,name_object_kaz,region", 50),
        ("Генеральный_план_2026_11/MapServer/0", RAW_DIR / "gp_2026_11_zones.geojson", "OBJECTID,func_zone_status_id1,zone_type_id1,gp_func_zone_code_id1,zone_index,note,estimated_time,area,SHAPE_Area,creation_doc_id", 1000),
        ("Генплан_Астаны/MapServer/65", RAW_DIR / "gp_old_etazh_65.geojson", "OBJECTID,implementation,functional,name_usl,microdistrict,note_,SHAPE_Area", 1000),
        ("Генплан_Астаны/MapServer/54", RAW_DIR / "gp_old_transport_54.geojson", "OBJECTID,implementation,functional,name_usl,SHAPE_Area", 1000),
        ("Генплан_Астаны/MapServer/60", RAW_DIR / "gp_old_green_60.geojson", "OBJECTID,implementation,functional,name_usl,SHAPE_Area", 1000),
        ("Генплан_Астаны/MapServer/62", RAW_DIR / "gp_old_industrial_62.geojson", "OBJECTID,implementation,functional,name_usl,SHAPE_Area", 1000),
        ("Генплан_Астаны/MapServer/63", RAW_DIR / "gp_old_institutions_63.geojson", "OBJECTID,implementation,functional,name_usl,SHAPE_Area", 1000),
        ("Открытый_контур/MapServer/18", RAW_DIR / "zem_otvody.geojson", "OBJECTID,NAME,ADDRESS,REAL_OTVOD_POL_AREA,RAYON,OWNER,SHAPE_Area", 1000),
        ("Hosted/shkoly_fakticheskie/FeatureServer/0", RAW_DIR / "shkoly_fakt.geojson", "objectid,name,name_object,number_storeys,address,street,number", 500),
        ("Hosted/shkoly_po_pdp/FeatureServer/0", RAW_DIR / "shkoly_pdp.geojson", "objectid,name,floor,status,approved,data_approv,note_,function", 500),
    ]

    for srv, path, fields, psize in arcgis_layers:
        fetch_arcgis_geojson(srv, path, out_fields=fields, page_size=psize)

    # 2. OSM construction sites & 2024-2026 buildings
    fetch_osm_construction(RAW_DIR / "osm_construction.geojson")

    # 3. Historical Genplan rasters for swipe comparison
    meta_path = RASTER_DIR / "rasters_meta.json"
    raster_meta = {}
    if meta_path.exists():
        with open(meta_path, "r", encoding="utf-8") as f:
            raster_meta = json.load(f)

    fetch_raster_overlay("GenPlan_NurSultan_2030", RASTER_DIR / "genplan_2030.png", raster_meta, "genplan_2030")
    fetch_raster_overlay("GenPlanAstana_2020_2024", RASTER_DIR / "genplan_2020_2024.png", raster_meta, "genplan_2020_2024")
    fetch_raster_overlay("Генеральный_план_jpeg_откр_конт", RASTER_DIR / "genplan_2026_jpeg.png", raster_meta, "genplan_2026_jpeg")

    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(raster_meta, f, ensure_ascii=False, indent=2)
    print("All raw data fetched successfully.")


if __name__ == "__main__":
    main()
