#!/usr/bin/env python3
"""
Download exact Nura district layers from the gis.esaulet.kz Experience Builder portal (page_15):
- ПДП (Здания ПДП): Sloi_geoportala_otkrytiy_kontur_0702/MapServer/7 (FUNCTIONAL, FLOOR, SHAPE_Area)
- Красные линии: Sloi_geoportala_otkrytiy_kontur_0702/MapServer/5 (сущ.) and 4 (проект.)
- Здания и сооружения: Zdaniya_sooruzheniya/MapServer/0 (FUNCTIONAL, PURPOSE, NUMBER_STOREYS, NAME_OBJECT, ADDRESS, AMOUNT_APART, Shape_Area)

Builds clean, compact GeoJSON files in web/data/ strictly for Nura district.
"""

import json
import math
import re
import time
import urllib.parse
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
import requests
from shapely import transform as shp_transform
from shapely.geometry import Point, shape, mapping, GeometryCollection
from shapely.ops import unary_union
from shapely.strtree import STRtree
from shapely.validation import make_valid

BASE_DIR = Path(__file__).resolve().parent.parent
NURA_RAW_DIR = BASE_DIR / "data" / "nura_raw"
WEB_DATA_DIR = BASE_DIR / "web" / "data"
NURA_RAW_DIR.mkdir(parents=True, exist_ok=True)
WEB_DATA_DIR.mkdir(parents=True, exist_ok=True)

ESULET_BASE = "https://gis.esaulet.kz/server/rest/services"
HEADERS = {"User-Agent": "AstanaNuraPortalMap/1.0"}

LON0 = 71.421425
LAT0 = 51.169710
M_PER_DEG_LAT = 111194.9266
M_PER_DEG_LON = 111319.4908 * math.cos(math.radians(LAT0))


def to_meters(geom):
    return shp_transform(
        geom,
        lambda coords: (
            (coords - [LON0, LAT0]) * [M_PER_DEG_LON, M_PER_DEG_LAT]
            if coords.shape[1] == 2
            else coords
        ),
    )


def safe_geom(geom_dict):
    if not geom_dict:
        return None
    g = shape(geom_dict)
    if g.is_empty:
        return None
    if not g.is_valid:
        try:
            g = make_valid(g)
        except Exception:
            try:
                g = g.buffer(0)
            except Exception:
                return None
    if isinstance(g, GeometryCollection):
        parts = [s for s in g.geoms if s.geom_type in ("Polygon", "MultiPolygon", "LineString", "MultiLineString") and not s.is_empty]
        if not parts:
            return None
        g = unary_union(parts)
    return None if g.is_empty else g


def round_coords(obj, decimals=5):
    if isinstance(obj, float):
        return round(obj, decimals)
    if isinstance(obj, (list, tuple)):
        return [round_coords(x, decimals) for x in obj]
    return obj


def _round_gj_geom(gj: dict, decimals: int) -> dict:
    if "coordinates" in gj:
        gj["coordinates"] = round_coords(gj["coordinates"], decimals)
    elif "geometries" in gj:
        gj["geometries"] = [_round_gj_geom(s, decimals) for s in gj["geometries"]]
    return gj


def geom_to_compact(geom, simplify_tol=0.000015, decimals=5):
    if simplify_tol and simplify_tol > 0:
        geom = geom.simplify(simplify_tol, preserve_topology=True)
    return _round_gj_geom(mapping(geom), decimals)


def esri_geom_to_geojson(geom: dict) -> dict | None:
    if not geom:
        return None
    if "rings" in geom:
        rings = geom["rings"]
        return {"type": "Polygon", "coordinates": rings} if rings else None
    if "paths" in geom:
        paths = geom["paths"]
        if not paths:
            return None
        return {"type": "LineString", "coordinates": paths[0]} if len(paths) == 1 else {"type": "MultiLineString", "coordinates": paths}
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
                    data={"objectIds": id_str, "outFields": out_fields, "outSR": "4326", "f": fmt},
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
                    {"type": "Feature", "properties": f.get("attributes", {}), "geometry": esri_geom_to_geojson(f.get("geometry"))}
                    for f in d.get("features", [])
                    if f.get("geometry")
                ]
            except Exception:
                time.sleep(1.2 * (attempt + 1))
    if len(batch_ids) > 1:
        mid = len(batch_ids) // 2
        return fetch_batch(query_url, batch_ids[:mid], out_fields) + fetch_batch(query_url, batch_ids[mid:], out_fields)
    return []


def fetch_nura_layer(service_path: str, out_file: Path, out_fields: str, nura_geom, clip_lines: bool = False, page_size: int = 1000):
    if out_file.exists() and out_file.stat().st_size > 100:
        print(f"[skip] {out_file.name} already exists")
        with open(out_file, "r", encoding="utf-8") as f:
            return json.load(f)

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
    fetched = 0
    for i in range(0, total, page_size):
        batch = object_ids[i : i + page_size]
        feats = fetch_batch(query_url, batch, out_fields)
        fetched += len(feats)
        for ft in feats:
            g = safe_geom(ft.get("geometry"))
            if not g:
                continue
            if clip_lines:
                inter = g.intersection(nura_geom)
                if inter.is_empty:
                    continue
                ft["geometry"] = mapping(inter)
                kept.append(ft)
            else:
                if nura_geom.intersects(g.representative_point()):
                    kept.append(ft)
        if (i // page_size) % 8 == 0 or i + page_size >= total:
            print(f"  fetched {fetched}/{total}, inside Nura: {len(kept)}")

    gj = {"type": "FeatureCollection", "features": kept}
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(gj, f, ensure_ascii=False)
    print(f"  saved {out_file.name}: {len(kept)} features")
    return gj


def parse_floors(val) -> int | None:
    if val is None:
        return None
    s = str(val).strip()
    if not s or s.lower() in ("none", "null", "-", "н", "н/д"):
        return None
    nums = [int(x) for x in re.findall(r"\d+", s) if 1 <= int(x) <= 70]
    if not nums:
        return None
    return round(sum(nums) / len(nums))


def fmt_epoch_ms(val) -> str | None:
    if val is None:
        return None
    try:
        ts = float(val) / 1000.0
        # Sanity bounds: 1990-01-01 to 2045-01-01
        if ts < 631152000 or ts > 2366841600:
            return None
        return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%d.%m.%Y")
    except Exception:
        return None


def fmt_osm_date(val) -> str | None:
    if not val:
        return None
    s = str(val).strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        y, m, d = s.split("-")
        return f"{d}.{m}.{y}"
    if re.fullmatch(r"\d{4}-\d{2}", s):
        y, m = s.split("-")
        return f"{m}.{y}"
    if re.fullmatch(r"\d{4}", s):
        return f"{s} г."
    return s


def parse_text_date(text: str | None) -> str | None:
    if not text:
        return None
    dates = re.findall(r"\b(\d{2}\.\d{2}\.\d{4})\b", text)
    if not dates:
        return None
    # Take the latest valid DD.MM.YYYY in string
    best_dt = None
    best_str = None
    for ds in dates:
        try:
            dt = datetime.strptime(ds, "%d.%m.%Y")
            if 1990 <= dt.year <= 2045 and (best_dt is None or dt > best_dt):
                best_dt = dt
                best_str = ds
        except ValueError:
            pass
    return best_str


def extract_parcel_dates(p: dict) -> dict:
    """Extract construction and parcel dates with priority/source info from Zemelnye_otvody_GU."""
    b_start = p.get("doc_build_data")
    b_end = p.get("doc_build_data_end")
    t_start = p.get("doc_tek_data")
    t_end = p.get("doc_tek_end")
    d_start = p.get("doc_data")
    d_end = p.get("doc_data_end")
    apz_ts = p.get("date_apz")
    stadia = (p.get("stadia") or "").lower()
    sdan = (p.get("sdan") or "").strip() or None
    sdan_date = parse_text_date(sdan)
    eksp = (p.get("ekspertiza") or "").strip()
    eksp_date = parse_text_date(eksp)
    apz = (p.get("apz") or "").strip()
    doc_ref = f"Эксп. {eksp}" if eksp else (f"АПЗ {apz}" if apz else None)

    is_build_stage = bool(b_start or b_end or any(k in stadia for k in ("жгс-2", "жгс-3", "смр")))

    c_start = c_start_src = None
    c_start_prio = 0
    if b_start is not None:
        c_start = fmt_epoch_ms(b_start)
        if c_start:
            c_start_src = "пост. на стр."
            c_start_prio = 3
    if not c_start and (t_start is not None or d_start is not None):
        c_start = fmt_epoch_ms(t_start if t_start is not None else d_start)
        if c_start:
            c_start_src = "пост. на стр." if is_build_stage else "пост. отвода"
            c_start_prio = 3 if is_build_stage else 2
    if not c_start and apz_ts is not None:
        c_start = fmt_epoch_ms(apz_ts)
        if c_start:
            c_start_src = "дата АПЗ"
            c_start_prio = 2
    if not c_start and eksp_date:
        c_start = eksp_date
        c_start_src = "экспертиза"
        c_start_prio = 2

    c_end = c_end_src = None
    c_end_prio = 0
    if sdan_date:
        c_end = sdan_date
        c_end_src = "сдан"
        c_end_prio = 4
    else:
        c_end_ts = None
        if b_end is not None and t_end is not None:
            c_end_ts = max(float(b_end), float(t_end))
        elif b_end is not None:
            c_end_ts = b_end
        elif t_end is not None:
            c_end_ts = t_end
        elif d_end is not None:
            c_end_ts = d_end
        if c_end_ts is not None:
            c_end = fmt_epoch_ms(c_end_ts)
            if c_end:
                c_end_src = "пост. на стр." if (b_end is not None or is_build_stage) else "срок отвода"
                c_end_prio = 3 if (b_end is not None or is_build_stage) else 2

    return {
        "c_start": c_start,
        "c_start_src": c_start_src,
        "c_start_prio": c_start_prio,
        "c_end": c_end,
        "c_end_src": c_end_src,
        "c_end_prio": c_end_prio,
        "sdan": sdan,
        "doc_ref": doc_ref,
    }


def _load_poly_index(path: Path, extractor):
    geoms, meta = [], []
    if not path.exists():
        return None, geoms, meta
    with open(path, "r", encoding="utf-8") as f:
        gj = json.load(f)
    for ft in gj.get("features", []):
        val = extractor(ft.get("properties") or {})
        if val is None:
            continue
        g = safe_geom(ft.get("geometry"))
        if not g:
            continue
        mg = to_meters(g).buffer(0)
        if not mg.is_empty:
            geoms.append(mg)
            meta.append(val)
    return (STRtree(geoms) if geoms else None), geoms, meta


def build_construction_matcher(built_geoms: list):
    """Build 3-tier date matcher: exact dates (Esaulet/Kazreestr/OSM) -> month/quarter (Krisha) -> year (PDP/Models/GP)."""
    # 1. Esaulet Zemelnye_otvody_GU
    z_geoms, z_meta = [], []
    zp = NURA_RAW_DIR / "nura_zem_otvody_gu.geojson"
    if zp.exists():
        with open(zp, "r", encoding="utf-8") as f:
            zgj = json.load(f)
        for ft in zgj.get("features", []):
            g = safe_geom(ft.get("geometry"))
            if not g:
                continue
            mg = to_meters(g).buffer(0)
            if mg.is_empty:
                continue
            info = extract_parcel_dates(ft.get("properties") or {})
            if info["c_start"] or info["c_end"] or info["sdan"] or info["doc_ref"]:
                z_geoms.append(mg)
                z_meta.append(info)
    z_tree = STRtree(z_geoms) if z_geoms else None

    # 2. Developers.kz (Kazreestr/MIO exact DD.MM.YYYY) & Krisha.kz (quarter/year)
    dev_pts, dev_meta = [], []
    dp = NURA_RAW_DIR / "nura_developers_kz.json"
    if dp.exists():
        for item in json.loads(dp.read_text(encoding="utf-8")):
            if item.get("lat") and item.get("lon"):
                dev_pts.append(to_meters(Point(item["lon"], item["lat"])))
                dev_meta.append((item.get("start_date"), item.get("end_date")))
    dev_tree = STRtree(dev_pts) if dev_pts else None

    kr_pts, kr_meta = [], []
    kp = NURA_RAW_DIR / "nura_krisha_kz.json"
    if kp.exists():
        for item in json.loads(kp.read_text(encoding="utf-8")):
            if item.get("lat") and item.get("lon") and item.get("end_date"):
                kr_pts.append(to_meters(Point(item["lon"], item["lat"])))
                kr_meta.append(item["end_date"])
    kr_tree = STRtree(kr_pts) if kr_pts else None

    # 3. OSM construction & buildings start_date
    o_geoms, o_meta = [], []
    for fn, sk, ek in [
        ("nura_osm_construction_meta.geojson", "start_date", "opening_date"),
        ("nura_osm_buildings.geojson", "start_date", None),
    ]:
        op = NURA_RAW_DIR / fn
        if not op.exists():
            continue
        with open(op, "r", encoding="utf-8") as f:
            ogj = json.load(f)
        for ft in ogj.get("features", []):
            p = ft.get("properties") or {}
            cs = fmt_osm_date(p.get(sk)) if sk else None
            ce = fmt_osm_date(p.get(ek)) if ek else None
            if not (cs or ce):
                continue
            g = safe_geom(ft.get("geometry"))
            if not g:
                continue
            mg = to_meters(g).buffer(0)
            if not mg.is_empty:
                o_geoms.append(mg)
                o_meta.append((cs, ce))
    o_tree = STRtree(o_geoms) if o_geoms else None

    # 4. ПДП approval dates (zhil_pdp & shkoly_pdp)
    zp_tree, zp_geoms, zp_vals = _load_poly_index(
        NURA_RAW_DIR / "nura_zhil_pdp.geojson",
        lambda p: fmt_epoch_ms(p.get("data_approv")),
    )
    sp_tree, sp_geoms, sp_vals = _load_poly_index(
        BASE_DIR / "data" / "raw" / "shkoly_pdp.geojson",
        lambda p: fmt_epoch_ms(p.get("data_approv")),
    )

    # 5. Historical 2020 layers & GP 2026-2035 horizon
    m20_tree, m20_geoms, m20_vals = _load_poly_index(
        NURA_RAW_DIR / "nura_esaulet_models2020.geojson",
        lambda p: p.get("god") if (p.get("status") == "Готово") else None,
    )
    gpold_tree, gpold_geoms, gpold_vals = _load_poly_index(
        BASE_DIR / "data" / "raw" / "gp_old_etazh_65.geojson",
        lambda p: "2020" if p.get("implementation") == "Существующие" else None,
    )
    gp26_tree, gp26_geoms, gp26_vals = _load_poly_index(
        BASE_DIR / "data" / "raw" / "gp_2026_11_zones.geojson",
        lambda p: (p.get("func_zone_status_id1"), p.get("estimated_time")) if p.get("estimated_time") is not None else None,
    )
    built_tree = STRtree(built_geoms) if built_geoms else None

    print(
        f"Loaded timeline indexes: {len(z_geoms)} Esaulet parcels, {len(dev_pts)} Developers.kz, "
        f"{len(kr_pts)} Krisha.kz, {len(zp_geoms)} zhil_pdp, {len(gp26_geoms)} GP zones."
    )

    def match(mg, kind: str, cat: str, func_text: str):
        m_clean = mg.buffer(0)
        if m_clean.is_empty:
            return None, None, None, None, None, None

        c_start = c_start_src = None
        c_end = c_end_src = None
        sdan = doc_ref = None
        s_prio = e_prio = 0
        matched_parcel_idx = None

        # 1. Zemelnye_otvody_GU parcel
        if z_tree is not None:
            best_score = (-1, -1, 0.0)
            for hi in z_tree.query(m_clean, predicate="intersects"):
                ia = m_clean.intersection(z_geoms[hi]).area
                if ia < m_clean.area * 0.2:
                    continue
                info = z_meta[hi]
                score = (max(info["c_start_prio"], info["c_end_prio"]), 1 if info["doc_ref"] else 0, ia)
                if score > best_score:
                    best_score = score
                    matched_parcel_idx = hi
                    c_start, c_start_src, s_prio = info["c_start"], info["c_start_src"], info["c_start_prio"]
                    c_end, c_end_src, e_prio = info["c_end"], info["c_end_src"], info["c_end_prio"]
                    sdan, doc_ref = info["sdan"], info["doc_ref"]

        # 2. Developers.kz (prio 3 for construction DDU start/end) & Krisha.kz (prio 2.5) for residential/under-const
        is_res_or_const = (
            cat in ("Жильё многоквартирное", "Жильё индивидуальное / малоэтажное")
            or "строящ" in (func_text or "").lower()
        )
        if is_res_or_const:
            search_buf = m_clean.buffer(90)
            if dev_tree is not None and (s_prio < 3 or e_prio < 3):
                best_d = 1e9
                best_dm = None
                for di in dev_tree.query(search_buf, predicate="intersects"):
                    pt = dev_pts[di]
                    in_same_parcel = matched_parcel_idx is not None and z_geoms[matched_parcel_idx].contains(pt)
                    d = 0.0 if in_same_parcel else m_clean.distance(pt)
                    if d < best_d and (in_same_parcel or d <= 90.0):
                        best_d = d
                        best_dm = dev_meta[di]
                if best_dm:
                    ds, de = best_dm
                    if ds and s_prio < 3:
                        c_start, c_start_src, s_prio = ds, "реестр КЖК", 3
                    if de and e_prio < 3:
                        c_end, c_end_src, e_prio = de, "реестр КЖК", 3

            if kr_tree is not None and e_prio < 3:
                best_d = 1e9
                best_ke = None
                for ki in kr_tree.query(search_buf, predicate="intersects"):
                    pt = kr_pts[ki]
                    in_same_parcel = matched_parcel_idx is not None and z_geoms[matched_parcel_idx].contains(pt)
                    d = 0.0 if in_same_parcel else m_clean.distance(pt)
                    if d < best_d and (in_same_parcel or d <= 90.0):
                        best_d = d
                        best_ke = kr_meta[ki]
                if best_ke and (not c_end or e_prio < 2):
                    c_end, c_end_src, e_prio = best_ke, "Krisha.kz", 2

        # 3. OSM construction & building start_date
        if (not c_start or not c_end) and o_tree is not None:
            for hi in o_tree.query(m_clean, predicate="intersects"):
                if m_clean.intersection(o_geoms[hi]).area >= m_clean.area * 0.2:
                    ocs, oce = o_meta[hi]
                    if ocs and not c_start:
                        c_start, c_start_src, s_prio = ocs, "OSM", 2
                    if oce and not c_end:
                        c_end, c_end_src, e_prio = oce, "OSM", 2
                    break

        pt = m_clean.representative_point()

        # 4. PDP approval date fallback for start (when no permit/registry start exists)
        if not c_start:
            if zp_tree is not None:
                for hi in zp_tree.query(pt, predicate="intersects"):
                    c_start, c_start_src, s_prio = zp_vals[hi], "утв. ПДП", 1
                    break
            if not c_start and sp_tree is not None:
                for hi in sp_tree.query(pt, predicate="intersects"):
                    c_start, c_start_src, s_prio = sp_vals[hi], "утв. ПДП", 1
                    break

        # 5. Year / Horizon fallback via 2020 models & GP 2026-2035 so 100% of buildings have timeline
        is_built = (kind == "buildings")
        if not is_built and built_tree is not None:
            for bi in built_tree.query(m_clean, predicate="intersects"):
                if m_clean.intersection(built_geoms[bi]).area >= m_clean.area * 0.3:
                    is_built = True
                    break

        if not c_end or not c_start:
            in_2020 = False
            if is_built:
                if m20_tree is not None and len(m20_tree.query(pt, predicate="intersects")) > 0:
                    in_2020 = True
                elif gpold_tree is not None and len(gpold_tree.query(pt, predicate="intersects")) > 0:
                    in_2020 = True

            gp_status = gp_year = None
            if gp26_tree is not None:
                for gi in gp26_tree.query(pt, predicate="intersects"):
                    gp_status, gp_year = gp26_vals[gi]
                    break

            if not c_end:
                if is_built:
                    if in_2020:
                        c_end, c_end_src = "до 2020 г.", "Есаулет/ГП"
                    else:
                        c_end, c_end_src = "до 2025 г.", "Генплан 2025"
                elif gp_year:
                    if gp_status == "Существующие" or int(gp_year) <= 2025:
                        c_end, c_end_src = "до 2025 г.", "Генплан"
                    else:
                        c_end, c_end_src = f"{int(gp_year)} г.", "Генплан"
                else:
                    c_end, c_end_src = "до 2035 г.", "Генплан"

            if not c_start:
                if is_built:
                    c_start = "до 2020 г." if in_2020 else "2020–2025 гг."
                    c_start_src = "Есаулет/ГП" if in_2020 else "Генплан"
                elif gp_year and int(gp_year) == 2030:
                    c_start, c_start_src = "2026 г.", "этап ГП"
                elif gp_year and int(gp_year) == 2035:
                    c_start, c_start_src = "2031 г.", "этап ГП"
                elif gp_year and int(gp_year) >= 2050:
                    c_start, c_start_src = "2036 г.", "этап ГП"
                else:
                    c_start, c_start_src = "до 2025 г.", "Генплан"

        return c_start, c_start_src, c_end, c_end_src, sdan, doc_ref

    return match


def classify_functional(text: str | None) -> str:
    t = (text or "").lower()
    if any(k in t for k in ["индивидуал", "усадеб", "коттедж", "частн", "блокирован", "таунхаус", "малоэтаж"]):
        return "Жильё индивидуальное / малоэтажное"
    if any(k in t for k in ["многокварт", "многоэтаж", "жилой", "жилые", "общежити", "жк"]):
        return "Жильё многоквартирное"
    if any(k in t for k in ["школ", "детск", "сад", "ясли", "больниц", "поликлиник", "медиц", "здравоохр", "университ", "лицей", "гимназ", "колледж", "спорт", "культур", "театр", "музей", "вуз", "образоват", "олимпийск"]):
        return "Соцобъекты (образование, медицина, спорт)"
    if any(k in t for k in ["коммерч", "торгов", "бизнес", "офис", "гостиниц", "ресторан", "кафе", "магазин", "рынок", "трк", "тц", "административ", "государствен", "фронт-офис", "многофункц", "автосалон", "малого бизнеса"]):
        return "Общественно-деловые и коммерция"
    if re.search(r"\b(сто|тп|ктп|уктп|рп|ггрп|кос|азс|кпп)\b", t) or any(k in t for k in ["паркинг", "гараж", "автомо", "транспорт", "лрт", "вокзал", "подстанц", "котельн", "насос", "склад", "производств", "промышл", "цех", "проходн", "хозяйствен"]):
        return "Инженерия, паркинги, транспорт, пром"
    return "Прочее / не уточнено"


def calc_normative_height(func_text: str, cat: str, fl: int | None, fp_m2: float) -> tuple[float | None, str | None]:
    """Calculate constructive building height (m) per Kazakhstan SP RK building codes."""
    if fl is None:
        return None, None
    t = (func_text or "").lower()

    if cat == "Жильё индивидуальное / малоэтажное":
        return round(fl * 3.0 + 1.0, 1), "СП РК 3.02-102 (3,0 м/эт. + 1,0 м кровля)"

    if cat == "Жильё многоквартирное":
        has_comm = any(k in t for k in ["встроен", "коммерч", "паркинг", "административ", "офис", "магазин", "нежил", "торгов", "многофункц", "детск"])
        roof = 1.5 if fl >= 5 else 0.6
        if fl == 1 and (has_comm or fp_m2 >= 250):
            return round(3.6 + roof, 1), "СП РК 3.02-101 (стилобат 3,6 м + покрытие)"
        if has_comm and fl >= 2:
            return round(3.6 + (fl - 1) * 3.0 + roof, 1), "СП РК 3.02-101 (1 эт. 3,6 м + 3,0 м/эт. + техкровля)"
        return round(fl * 3.0 + roof, 1), "СП РК 3.02-101 (3,0 м/эт. + техкровля)"

    if cat == "Соцобъекты (образование, медицина, спорт)":
        if any(k in t for k in ["спорт", "театр", "музей", "олимпийск", "стадион", "арен", "бассейн", "культур", "дворец", "развлекатель"]):
            return round(fl * 5.5 + 1.0, 1), "СП РК спорт/культура (5,5 м/эт. + 1,0 м)"
        roof = 1.5 if fl >= 4 else 1.0
        return round(fl * 3.6 + roof, 1), "СП РК образование/мед. (3,6 м/эт. + кровля)"

    if cat == "Общественно-деловые и коммерция":
        if any(k in t for k in ["трк", "тц", "магазин", "торгов", "ресторан", "кафе", "автосалон", "рынок", "супермаркет", "гипермаркет"]):
            return round(fl * 4.2 + 0.8, 1), "СП РК торговля/общепит (4,2 м/эт. + 0,8 м)"
        roof = 1.5 if fl >= 5 else 0.8
        return round(fl * 3.6 + roof, 1), "СП РК обществ./офисы (3,6 м/эт. + кровля)"

    if cat == "Инженерия, паркинги, транспорт, пром":
        if any(k in t for k in ["паркинг", "гараж"]):
            return round(fl * 3.3 + 0.6, 1), "СП РК паркинги (3,3 м/эт. + 0,6 м)"
        if re.search(r"\b(тп|ктп|уктп|рп|ггрп|кпп)\b", t) or "проходн" in t or "киоск" in t or (fl == 1 and fp_m2 <= 80):
            return round(fl * 3.2 + 0.3, 1), "СП РК инж./КПП (3,2 м/эт. + 0,3 м)"
        return round(fl * 5.4 + 0.8, 1), "СП РК пром/склад (5,4 м/эт. + 0,8 м)"

    if fl >= 5:
        return round(fl * 3.0 + 1.2, 1), "СП РК базовая ≥5 эт. (3,0 м/эт. + 1,2 м)"
    if fp_m2 >= 500:
        return round(fl * 3.6 + 0.8, 1), "СП РК базовая нежил. (3,6 м/эт. + 0,8 м)"
    return round(fl * 3.0 + 0.6, 1), "СП РК базовая (3,0 м/эт. + 0,6 м)"


def main():
    # Load Nura boundary from existing raw raiony_2026
    with open(BASE_DIR / "data" / "raw" / "raiony_2026.geojson", "r", encoding="utf-8") as f:
        raiony_raw = json.load(f)
    nura_polys = [safe_geom(ft["geometry"]) for ft in raiony_raw["features"] if (ft.get("properties") or {}).get("name_object") == "Нура"]
    nura_geom = unary_union([p for p in nura_polys if p])

    # Save clean Nura boundary
    nura_boundary_gj = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "properties": {"name": "Район Нура", "area_km2": round(to_meters(nura_geom).area / 1e6, 2)},
            "geometry": geom_to_compact(nura_geom, simplify_tol=0.00005),
        }],
    }

    # 1. Fetch ПДП Здания (page_15 L7)
    pdp_raw = fetch_nura_layer(
        "Sloi_geoportala_otkrytiy_kontur_0702/MapServer/7",
        NURA_RAW_DIR / "nura_page15_pdp.geojson",
        "OBJECTID,FLOOR,FUNCTIONAL,GPSUBTYPE_ID,SHAPE_Area",
        nura_geom,
        page_size=1000,
    )

    # 2. Fetch Красные линии (page_15 L5 existing + L4 planned)
    red_exist_raw = fetch_nura_layer(
        "Sloi_geoportala_otkrytiy_kontur_0702/MapServer/5",
        NURA_RAW_DIR / "nura_page15_red_exist.geojson",
        "OBJECTID,SHAPE_Length",
        nura_geom,
        clip_lines=True,
        page_size=1000,
    )
    red_plan_raw = fetch_nura_layer(
        "Sloi_geoportala_otkrytiy_kontur_0702/MapServer/4",
        NURA_RAW_DIR / "nura_page15_red_plan.geojson",
        "OBJECTID,SHAPE_Length",
        nura_geom,
        clip_lines=True,
        page_size=1000,
    )

    # 3. Load Здания и сооружения (page_15 Zdaniya_sooruzheniya/MapServer/0)
    zs_file = NURA_RAW_DIR / "nura_zdaniya_soor.geojson"
    if not zs_file.exists():
        zs_raw = fetch_nura_layer(
            "Zdaniya_sooruzheniya/MapServer/0",
            zs_file,
            "OBJECTID,NAME,NAME_OBJECT,AMOUNT_APART,NUMBER_STOREYS,FUNCTIONAL,PURPOSE,ADDRESS,Shape_Area",
            nura_geom,
            page_size=1000,
        )
    else:
        print("[skip] nura_zdaniya_soor.geojson already exists")
        with open(zs_file, "r", encoding="utf-8") as f:
            zs_raw = json.load(f)

    # 4. Fetch Земельные отводы ГУ (construction permit start/end dates & doc refs)
    fetch_nura_layer(
        "Hosted/Zemelnye_otvody_GU/FeatureServer/0",
        NURA_RAW_DIR / "nura_zem_otvody_gu.geojson",
        "objectid,name,address,stadia,doc_data,doc_data_end,doc_build_data,doc_build_data_end,doc_tek_data,doc_tek_end,sdan,smr,ekspertiza,apz,date_apz,house_area,floor,apart",
        nura_geom,
        page_size=500,
    )
    built_geoms = []
    for zft in zs_raw["features"]:
        zg = safe_geom(zft.get("geometry"))
        if zg:
            zmg = to_meters(zg).buffer(0)
            if not zmg.is_empty:
                built_geoms.append(zmg)
    match_construction = build_construction_matcher(built_geoms)

    # Process ПДП Здания
    pdp_features = []
    pdp_cat_stats = defaultdict(lambda: {"count": 0, "footprint_m2": 0.0, "gfa_m2": 0.0})
    for ft in pdp_raw["features"]:
        g = safe_geom(ft.get("geometry"))
        if not g:
            continue
        mg = to_meters(g)
        if mg.area < 10:
            continue
        p = ft.get("properties") or {}
        func_raw = (p.get("FUNCTIONAL") or "").strip() or "Не указано"
        cat = classify_functional(func_raw)
        fl = parse_floors(p.get("FLOOR"))
        fl_eff = fl if fl is not None else 1
        fp_m2 = round(mg.area, 1)
        gfa_m2 = round(mg.area * fl_eff, 1)
        h_m, vol_rule = calc_normative_height(func_raw, cat, fl, fp_m2)
        vol_m3 = round(mg.area * h_m) if h_m is not None else None
        c_start, c_start_src, c_end, c_end_src, sdan, doc_ref = match_construction(mg, "pdp", cat, func_raw)

        pdp_cat_stats[cat]["count"] += 1
        pdp_cat_stats[cat]["footprint_m2"] += fp_m2
        pdp_cat_stats[cat]["gfa_m2"] += gfa_m2

        pt = g.representative_point()
        props = {
            "id": p.get("OBJECTID"),
            "func": func_raw,
            "cat": cat,
            "floors": fl,
            "floors_label": f"{fl} эт." if fl is not None else "Не указана",
            "fp_m2": fp_m2,
            "gfa_m2": gfa_m2,
            "lbl": [round(pt.x, 5), round(pt.y, 5)],
        }
        if vol_m3 is not None:
            props["h_m"] = h_m
            props["vol_m3"] = vol_m3
            props["vol_rule"] = vol_rule
        if c_start:
            props["c_start"] = c_start
            props["c_start_src"] = c_start_src
        if c_end:
            props["c_end"] = c_end
            props["c_end_src"] = c_end_src
        if sdan:
            props["c_sdan"] = sdan
        if doc_ref:
            props["c_doc"] = doc_ref
        pdp_features.append({
            "type": "Feature",
            "properties": props,
            "geometry": geom_to_compact(g, simplify_tol=0.000012),
        })

    # Build floor lookup from Открытый_контур/15 (nura_exist_bld) & OSM buildings for enriching Zdaniya_sooruzheniya
    floor_geoms = []
    floor_vals = []
    for extra_fn, fl_key in [("nura_exist_bld.geojson", "FLOOR"), ("nura_osm_buildings.geojson", "levels")]:
        ep = NURA_RAW_DIR / extra_fn
        if not ep.exists():
            continue
        with open(ep, "r", encoding="utf-8") as f:
            egj = json.load(f)
        for eft in egj.get("features", []):
            efl = parse_floors((eft.get("properties") or {}).get(fl_key))
            if efl is None:
                continue
            eg = safe_geom(eft.get("geometry"))
            if eg:
                floor_geoms.append(to_meters(eg))
                floor_vals.append(efl)
    floor_tree = STRtree(floor_geoms) if floor_geoms else None
    print(f"Loaded {len(floor_geoms)} auxiliary building footprints with floor info for enrichment.")

    # Process Существующие здания (Zdaniya_sooruzheniya)
    bld_features = []
    bld_cat_stats = defaultdict(lambda: {"count": 0, "footprint_m2": 0.0, "gfa_m2": 0.0})
    for ft in zs_raw["features"]:
        g = safe_geom(ft.get("geometry"))
        if not g:
            continue
        mg = to_meters(g)
        if mg.area < 10:
            continue
        p = ft.get("properties") or {}
        purpose = (p.get("PURPOSE") or "").strip()
        func_field = (p.get("FUNCTIONAL") or "").strip()
        # Choose most descriptive functional designation
        if purpose and purpose.lower() not in ("здание", "сооружение", "известные по назначению", "известный по назначению"):
            func_raw = purpose
        elif func_field and func_field.lower() not in ("здание", "известные по назначению", "известный по назначению"):
            func_raw = func_field
        else:
            func_raw = purpose or func_field or "Не указано"

        cat = classify_functional(f"{purpose} {func_field} {p.get('NAME_OBJECT') or ''}")
        fl = parse_floors(p.get("NUMBER_STOREYS"))
        if fl is None and floor_tree is not None:
            hits = floor_tree.query(mg, predicate="intersects")
            best_area = 0.0
            for hi in hits:
                ia = mg.intersection(floor_geoms[hi]).area
                if ia > best_area and ia >= min(mg.area, floor_geoms[hi].area) * 0.35:
                    best_area = ia
                    fl = floor_vals[hi]
        fl_eff = fl if fl is not None else 1
        fp_m2 = round(mg.area, 1)
        gfa_m2 = round(mg.area * fl_eff, 1)
        name_obj = (p.get("NAME_OBJECT") or "").strip()
        h_m, vol_rule = calc_normative_height(f"{func_raw} {name_obj}", cat, fl, fp_m2)
        vol_m3 = round(mg.area * h_m) if h_m is not None else None
        c_start, c_start_src, c_end, c_end_src, sdan, doc_ref = match_construction(mg, "buildings", cat, f"{func_raw} {name_obj}")

        bld_cat_stats[cat]["count"] += 1
        bld_cat_stats[cat]["footprint_m2"] += fp_m2
        bld_cat_stats[cat]["gfa_m2"] += gfa_m2

        addr = (p.get("ADDRESS") or "").strip()
        apts = (p.get("AMOUNT_APART") or "").strip()
        pt = g.representative_point()

        props = {
            "id": p.get("OBJECTID"),
            "name": name_obj or func_raw,
            "func": func_raw,
            "func_group": func_field,
            "cat": cat,
            "floors": fl,
            "floors_label": f"{fl} эт." if fl is not None else "Не указана",
            "addr": addr,
            "apts": apts if apts and apts != "0" else "",
            "fp_m2": fp_m2,
            "gfa_m2": gfa_m2,
            "lbl": [round(pt.x, 5), round(pt.y, 5)],
        }
        if vol_m3 is not None:
            props["h_m"] = h_m
            props["vol_m3"] = vol_m3
            props["vol_rule"] = vol_rule
        if c_start:
            props["c_start"] = c_start
            props["c_start_src"] = c_start_src
        if c_end:
            props["c_end"] = c_end
            props["c_end_src"] = c_end_src
        if sdan:
            props["c_sdan"] = sdan
        if doc_ref:
            props["c_doc"] = doc_ref

        bld_features.append({
            "type": "Feature",
            "properties": props,
            "geometry": geom_to_compact(g, simplify_tol=0.000012),
        })

    # Process Красные линии
    red_features = []
    red_len_km = {"existing": 0.0, "planned": 0.0}
    for gj_src, kind, label in [
        (red_exist_raw, "existing", "Красная линия (существующая)"),
        (red_plan_raw, "planned", "Красная линия (проектируемая)"),
    ]:
        for ft in gj_src["features"]:
            g = safe_geom(ft.get("geometry"))
            if not g:
                continue
            mg = to_meters(g)
            if mg.length < 2:
                continue
            red_len_km[kind] += mg.length / 1000.0
            red_features.append({
                "type": "Feature",
                "properties": {
                    "id": (ft.get("properties") or {}).get("OBJECTID"),
                    "kind": kind,
                    "label": label,
                    "len_m": round(mg.length, 1),
                },
                "geometry": geom_to_compact(g, simplify_tol=0.000015),
            })

    # Clean old non-relevant files from web/data so only requested layers remain
    for old_f in WEB_DATA_DIR.glob("*"):
        if old_f.is_file():
            old_f.unlink()
    rasters_dir = WEB_DATA_DIR / "rasters"
    if rasters_dir.exists():
        for rf in rasters_dir.glob("*"):
            rf.unlink()
        rasters_dir.rmdir()

    # Save clean outputs
    outputs = {
        "nura_boundary.geojson": nura_boundary_gj,
        "nura_pdp.geojson": {"type": "FeatureCollection", "features": pdp_features},
        "nura_buildings.geojson": {"type": "FeatureCollection", "features": bld_features},
        "nura_red_lines.geojson": {"type": "FeatureCollection", "features": red_features},
    }
    for fname, obj in outputs.items():
        p = WEB_DATA_DIR / fname
        with open(p, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
        print(f"wrote {fname}: {len(obj['features'])} features ({p.stat().st_size // 1024} KB)")

    summary = {
        "district": "Нура",
        "area_km2": nura_boundary_gj["features"][0]["properties"]["area_km2"],
        "pdp_count": len(pdp_features),
        "buildings_count": len(bld_features),
        "red_lines_count": len(red_features),
        "red_lines_km": {k: round(v, 1) for k, v in red_len_km.items()},
        "pdp_by_cat": {k: {"count": v["count"], "fp_k_m2": round(v["footprint_m2"] / 1000, 1), "gfa_k_m2": round(v["gfa_m2"] / 1000, 1)} for k, v in pdp_cat_stats.items()},
        "buildings_by_cat": {k: {"count": v["count"], "fp_k_m2": round(v["footprint_m2"] / 1000, 1), "gfa_k_m2": round(v["gfa_m2"] / 1000, 1)} for k, v in bld_cat_stats.items()},
    }
    with open(WEB_DATA_DIR / "nura_summary.json", "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    print("Saved nura_summary.json!")


if __name__ == "__main__":
    main()
