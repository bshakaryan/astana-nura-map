#!/usr/bin/env python3
"""
Compute spatial difference between:
- Previous Astana Master Plan (Генплан_Астаны: existing, Проектное 2025, 2035, 2050)
- Current Official Master Plan up to 2035 (Генеральный_план_2026_11: 2025 base, 2030, 2035, 2050)
- Active 2025/2026 construction from OpenStreetMap + Land Allocations + Schools (Fact vs PDP)

Outputs compact GeoJSON layers and analytics JSON into web/data/ for the interactive Difference Map.
"""

import json
import math
from collections import defaultdict
from pathlib import Path
from shapely import transform as shp_transform, prepare as shp_prepare
from shapely.geometry import shape, mapping, GeometryCollection, MultiPolygon
from shapely.ops import unary_union
from shapely.strtree import STRtree
from shapely.validation import make_valid

BASE_DIR = Path(__file__).resolve().parent.parent
RAW_DIR = BASE_DIR / "data" / "raw"
OUT_DIR = BASE_DIR / "web" / "data"
OUT_DIR.mkdir(parents=True, exist_ok=True)

# Local Astana tangent plane (meters) centered at 71.4214 E, 51.1697 N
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
        g = make_valid(g)
    if isinstance(g, GeometryCollection):
        polys = [sub for sub in g.geoms if sub.geom_type in ("Polygon", "MultiPolygon") and not sub.is_empty]
        if polys:
            g = unary_union(polys)
        else:
            return None
    if g.is_empty:
        return None
    return g


def round_coords(obj, decimals=5):
    if isinstance(obj, float):
        return round(obj, decimals)
    if isinstance(obj, list):
        return [round_coords(x, decimals) for x in obj]
    if isinstance(obj, tuple):
        return [round_coords(x, decimals) for x in obj]
    return obj


def _round_gj_geom(gj: dict, decimals: int) -> dict:
    if "coordinates" in gj:
        gj["coordinates"] = round_coords(gj["coordinates"], decimals)
    elif "geometries" in gj:
        gj["geometries"] = [_round_gj_geom(sub, decimals) for sub in gj["geometries"]]
    return gj


def geom_to_compact_geojson(geom, simplify_tol=0.00003, decimals=5):
    if simplify_tol and simplify_tol > 0:
        geom = geom.simplify(simplify_tol, preserve_topology=True)
    gj = mapping(geom)
    return _round_gj_geom(gj, decimals)


def load_geojson(path: Path) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def normalize_old_stage(impl: str | None) -> str:
    if not impl:
        return "unknown"
    s = impl.strip().lower()
    if "сущ" in s:
        return "existing"
    if "2025" in s:
        return "plan_2025"
    if "2035" in s:
        return "plan_2035"
    if "2050" in s:
        return "plan_2050"
    if "проект" in s:
        return "plan_project"
    return "unknown"


def normalize_new_zone_group(zone_type: str | None, note: str | None, code_desc: str | None) -> str:
    txt = " ".join(filter(None, [zone_type, note, code_desc])).lower()
    if any(k in txt for k in ["жил", "усадеб", "этажн"]):
        return "Жилые зоны"
    if any(k in txt for k in ["обществен", "делов", "учрежден", "административ", "образован", "здравоохр", "социальн", "культур", "спорт", "коммерч"]):
        return "Общественно-деловые и соцобъекты"
    if any(k in txt for k in ["рекреац", "зелен", "парк", "сквер", "лес", "озелен", "набереж"]):
        return "Рекреационные и зелёные зоны"
    if any(k in txt for k in ["промышл", "производств", "коммунальн", "склад", "индустриал", "санитарно"]):
        return "Промышленные и коммунально-складские"
    if any(k in txt for k in ["транспорт", "инженер", "дорог", "улиц", "ж/д", "железн", "аэропорт", "вокзал", "парков"]):
        return "Транспорт и инженерная инфраструктура"
    if any(k in txt for k in ["сельскохоз", "агро", "садовод", "огород", "сельхоз"]):
        return "Сельхоз и садоводческие земли"
    if any(k in txt for k in ["водн", "гидрограф", "река", "озеро"]):
        return "Водный фонд"
    if any(k in txt for k in ["резерв"]):
        return "Резервные территории"
    if any(k in txt for k in ["спец", "кладбищ", "исправит", "тбо", "оборон", "режим"]):
        return "Зоны специального назначения"
    return zone_type or "Прочие зоны"


def normalize_old_zone_group(layer_tag: str, functional: str | None, name_usl: str | None) -> str:
    if layer_tag == "etazh":
        return "Жилые зоны"
    if layer_tag == "institutions":
        return "Общественно-деловые и соцобъекты"
    if layer_tag == "green":
        return "Рекреационные и зелёные зоны"
    if layer_tag == "industrial":
        return "Промышленные и коммунально-складские"
    if layer_tag == "transport":
        return "Транспорт и инженерная инфраструктура"
    return normalize_new_zone_group(functional, name_usl, None)


def extract_old_height(functional: str | None, name_usl: str | None) -> str | None:
    txt = " ".join(filter(None, [functional, name_usl])).lower()
    if "усадеб" in txt:
        return "Усадебная"
    if "малоэтаж" in txt:
        return "Малоэтажная"
    if "среднеэтаж" in txt:
        return "Среднеэтажная"
    if "многоэтаж" in txt:
        return "Многоэтажная"
    return None


def extract_new_height(note: str | None, code_desc: str | None) -> str | None:
    txt = " ".join(filter(None, [note, code_desc])).lower()
    if "усадеб" in txt:
        return "Усадебная"
    if "малоэтаж" in txt:
        return "Малоэтажная"
    if "среднеэтаж" in txt:
        return "Среднеэтажная"
    if "многоэтаж" in txt:
        return "Многоэтажная"
    return None


def main():
    print("1. Loading districts (raiony_2026)...")
    raiony_raw = load_geojson(RAW_DIR / "raiony_2026.geojson")
    district_polys = defaultdict(list)
    for feat in raiony_raw["features"]:
        props = feat.get("properties") or {}
        dname = props.get("name_object") or props.get("name") or "Неизвестно"
        g = safe_geom(feat.get("geometry"))
        if g:
            district_polys[dname].append(g)

    districts = []
    for dname, geoms in sorted(district_polys.items()):
        merged = unary_union(geoms)
        m_geom = to_meters(merged)
        districts.append({
            "name": dname,
            "geom": merged,
            "m_geom": m_geom,
            "area_km2": round(m_geom.area / 1e6, 2),
        })
    district_tree = STRtree([d["m_geom"] for d in districts])

    def find_district(m_geom):
        if m_geom.is_empty:
            return "Вне границ"
        pt = m_geom.representative_point()
        hits = district_tree.query(pt)
        for idx in hits:
            if districts[idx]["m_geom"].contains(pt):
                return districts[idx]["name"]
        # Fallback by largest intersection
        hits2 = district_tree.query(m_geom)
        best_name, best_area = "Пригород / Вне районов", 0.0
        for idx in hits2:
            inter = districts[idx]["m_geom"].intersection(m_geom)
            if inter.area > best_area:
                best_area = inter.area
                best_name = districts[idx]["name"]
        return best_name

    print("2. Loading previous Genplan layers (Генплан_Астаны)...")
    old_layers_cfg = [
        ("etazh", "gp_old_etazh_65.geojson"),
        ("institutions", "gp_old_institutions_63.geojson"),
        ("green", "gp_old_green_60.geojson"),
        ("industrial", "gp_old_industrial_62.geojson"),
        ("transport", "gp_old_transport_54.geojson"),
    ]
    old_items = []
    old_plan_2025_features = []

    for tag, fn in old_layers_cfg:
        gj = load_geojson(RAW_DIR / fn)
        for feat in gj["features"]:
            g = safe_geom(feat.get("geometry"))
            if not g:
                continue
            mg = to_meters(g)
            if mg.area < 10:
                continue
            p = feat.get("properties") or {}
            stage = normalize_old_stage(p.get("implementation"))
            zgroup = normalize_old_zone_group(tag, p.get("functional"), p.get("name_usl"))
            height = extract_old_height(p.get("functional"), p.get("name_usl"))
            item = {
                "tag": tag,
                "stage": stage,
                "impl_raw": p.get("implementation") or "",
                "zone_group": zgroup,
                "functional": p.get("functional") or p.get("name_usl") or zgroup,
                "height": height,
                "m_geom": mg,
                "geom": g,
            }
            old_items.append(item)
            if stage == "plan_2025":
                old_plan_2025_features.append({
                    "type": "Feature",
                    "properties": {
                        "zone_group": zgroup,
                        "functional": item["functional"],
                        "impl": item["impl_raw"],
                        "height": height,
                        "area_ha": round(mg.area / 1e4, 2),
                        "raion": find_district(mg),
                    },
                    "geometry": geom_to_compact_geojson(g, simplify_tol=0.00004),
                })

    print(f"   Loaded {len(old_items)} old Genplan polygons ({len(old_plan_2025_features)} marked Проектное 2025).")
    old_tree = STRtree([it["m_geom"] for it in old_items])

    print("3. Loading OSM construction sites...")
    osm_raw = load_geojson(RAW_DIR / "osm_construction.geojson")
    osm_m_geoms = []
    osm_out_features = []
    osm_by_district = defaultdict(lambda: {"count": 0, "area_ha": 0.0})

    for feat in osm_raw["features"]:
        g = safe_geom(feat.get("geometry"))
        if not g:
            continue
        mg = to_meters(g)
        p = feat.get("properties") or {}
        raion = find_district(mg)
        area_ha = round(mg.area / 1e4, 3) if mg.geom_type in ("Polygon", "MultiPolygon") else 0.0
        osm_by_district[raion]["count"] += 1
        osm_by_district[raion]["area_ha"] += area_ha

        if mg.geom_type in ("Polygon", "MultiPolygon"):
            osm_m_geoms.append(mg)
        else:
            osm_m_geoms.append(mg.buffer(8.0))

        props_out = dict(p)
        props_out["raion"] = raion
        props_out["area_ha"] = round(area_ha, 2)
        osm_out_features.append({
            "type": "Feature",
            "properties": props_out,
            "geometry": geom_to_compact_geojson(g, simplify_tol=0.00001),
        })

    osm_tree = STRtree(osm_m_geoms) if osm_m_geoms else None
    print(f"   Loaded {len(osm_out_features)} OSM construction features.")

    print("4. Loading Land Allocations (Земельные отводы)...")
    otvod_raw = load_geojson(RAW_DIR / "zem_otvody.geojson")
    otvod_m_geoms = []
    otvod_out_features = []
    for feat in otvod_raw["features"]:
        g = safe_geom(feat.get("geometry"))
        if not g:
            continue
        mg = to_meters(g)
        otvod_m_geoms.append(mg)
        p = feat.get("properties") or {}
        if mg.area >= 300:  # Keep significant plots for web overlay (~300+ m2) to keep GeoJSON fast
            otvod_out_features.append({
                "type": "Feature",
                "properties": {
                    "name": p.get("NAME") or "Земельный отвод",
                    "address": p.get("ADDRESS") or "",
                    "owner": p.get("OWNER") or "",
                    "rayon": p.get("RAYON") or "",
                    "area_ha": round(mg.area / 1e4, 2),
                },
                "geometry": geom_to_compact_geojson(g, simplify_tol=0.00004),
            })
    otvod_tree = STRtree(otvod_m_geoms) if otvod_m_geoms else None
    print(f"   Loaded {len(otvod_m_geoms)} land allocations ({len(otvod_out_features)} >= 300 m2 for map).")

    print("5. Processing new Master Plan (Генеральный_план_2026_11) & computing spatial diff...")
    gp_new = load_geojson(RAW_DIR / "gp_2026_11_zones.geojson")

    diff_features = []
    stats_by_cat = defaultdict(lambda: {"count": 0, "area_ha": 0.0})
    stats_by_stage = defaultdict(lambda: {"count": 0, "area_ha": 0.0})
    stats_by_zone = defaultdict(lambda: {"existing_ha": 0.0, "plan_2030_ha": 0.0, "plan_2035_ha": 0.0, "plan_2050_ha": 0.0})
    stats_by_district = defaultdict(lambda: defaultdict(float))
    transitions = defaultdict(float)
    old_2025_fate = defaultdict(float)

    for idx, feat in enumerate(gp_new["features"]):
        g = safe_geom(feat.get("geometry"))
        if not g:
            continue
        mg = to_meters(g)
        area_m2 = mg.area
        if area_m2 < 25:
            continue
        area_ha = area_m2 / 1e4
        p = feat.get("properties") or {}

        new_status = p.get("func_zone_status_id1") or "Проектируемые"
        est_time = p.get("estimated_time") or (2025 if new_status == "Существующие" else 2035)
        new_zgroup = normalize_new_zone_group(
            p.get("zone_type_id1"), p.get("note"), p.get("gp_func_zone_code_id1")
        )
        new_desc = p.get("gp_func_zone_code_id1") or p.get("note") or new_zgroup
        new_height = extract_new_height(p.get("note"), p.get("gp_func_zone_code_id1"))
        raion = find_district(mg)

        mg_cmp = mg.simplify(3.0, preserve_topology=True) if area_m2 > 2_000_000 else mg
        if not mg_cmp.is_valid:
            mg_cmp = make_valid(mg_cmp)

        # Intersect with old Genplan polygons (C-level spatial predicate)
        old_hits = old_tree.query(mg_cmp, predicate="intersects")
        stage_areas = defaultdict(float)
        zone_areas = defaultdict(float)
        height_areas = defaultdict(float)
        total_old_overlap = 0.0

        for oi in old_hits:
            oitem = old_items[oi]
            inter_area = mg_cmp.intersection(oitem["m_geom"]).area
            if inter_area > 1.0:
                total_old_overlap += inter_area
                stage_areas[oitem["stage"]] += inter_area
                zone_areas[oitem["zone_group"]] += inter_area
                if oitem["height"]:
                    height_areas[oitem["height"]] += inter_area

        overlap_ratio = min(1.0, total_old_overlap / area_m2) if area_m2 > 0 else 0.0
        dom_old_stage = max(stage_areas.items(), key=lambda kv: kv[1])[0] if stage_areas else "none"
        dom_old_zone = max(zone_areas.items(), key=lambda kv: kv[1])[0] if zone_areas else "Не было в базе"
        dom_old_height = max(height_areas.items(), key=lambda kv: kv[1])[0] if height_areas else None

        # Intersect with OSM construction
        osm_count = 0
        if osm_tree is not None:
            for oi in osm_tree.query(mg_cmp, predicate="intersects"):
                if mg_cmp.intersection(osm_m_geoms[oi]).area > 20:
                    osm_count += 1

        # Count intersecting Land allocations
        otvod_count = len(otvod_tree.query(mg_cmp, predicate="intersects")) if otvod_tree is not None else 0

        # Classify Difference Category
        is_existing_now = (new_status == "Существующие")
        had_func_change = (
            overlap_ratio >= 0.25
            and dom_old_zone not in ("Не было в базе", new_zgroup)
            and not (dom_old_zone == "Транспорт и инженерная инфраструктура" and new_zgroup == "Транспорт и инженерная инфраструктура")
        )
        had_height_change = (
            dom_old_height is not None
            and new_height is not None
            and dom_old_height != new_height
        )

        if osm_count > 0:
            diff_cat = "active_construction_2025"
        elif is_existing_now and stage_areas.get("plan_2025", 0) / area_m2 >= 0.25:
            diff_cat = "built_as_planned_2025"
        elif not is_existing_now and stage_areas.get("plan_2025", 0) / area_m2 >= 0.25:
            diff_cat = "stage_shifted"
        elif had_func_change or had_height_change:
            diff_cat = "changed_function"
        elif is_existing_now:
            diff_cat = "stable_existing"
        else:
            diff_cat = "new_expansion_2030_2035"

        # Track fate of old Проектное 2025 polygons
        if stage_areas.get("plan_2025", 0) > 0:
            p25_ha = stage_areas["plan_2025"] / 1e4
            if osm_count > 0:
                old_2025_fate["В активной стройке (OSM)"] += p25_ha
            elif is_existing_now:
                old_2025_fate["Реализовано (перешло в Существующие)"] += p25_ha
            else:
                old_2025_fate[f"Перенесено на этап {est_time}"] += p25_ha

        # Track functional transitions
        if overlap_ratio >= 0.25 and dom_old_zone != "Не было в базе":
            if dom_old_zone != new_zgroup:
                transitions[f"{dom_old_zone} → {new_zgroup}"] += area_ha
            elif had_height_change:
                transitions[f"Этажность: {dom_old_height} → {new_height}"] += area_ha

        change_label = ""
        if had_func_change:
            change_label = f"{dom_old_zone} → {new_zgroup}"
        elif had_height_change:
            change_label = f"Этажность: {dom_old_height} → {new_height}"
        elif diff_cat == "built_as_planned_2025":
            change_label = "План 2025 → Существующая застройка"
        elif diff_cat == "active_construction_2025":
            change_label = f"Активная стройка OSM ({osm_count} уч.)"
        elif diff_cat == "stage_shifted":
            change_label = f"План 2025 → перенесено на {est_time}"
        elif diff_cat == "new_expansion_2030_2035":
            change_label = f"Новое освоение (этап {est_time})"
        else:
            change_label = "Без изменений (существующая база)"

        # Update aggregates
        stats_by_cat[diff_cat]["count"] += 1
        stats_by_cat[diff_cat]["area_ha"] += area_ha

        stage_key = "2025_existing" if is_existing_now else f"plan_{est_time}"
        stats_by_stage[stage_key]["count"] += 1
        stats_by_stage[stage_key]["area_ha"] += area_ha

        if is_existing_now:
            stats_by_zone[new_zgroup]["existing_ha"] += area_ha
        elif est_time == 2030:
            stats_by_zone[new_zgroup]["plan_2030_ha"] += area_ha
        elif est_time == 2035:
            stats_by_zone[new_zgroup]["plan_2035_ha"] += area_ha
        else:
            stats_by_zone[new_zgroup]["plan_2050_ha"] += area_ha

        stats_by_district[raion][diff_cat] += area_ha
        stats_by_district[raion]["total_ha"] += area_ha

        diff_features.append({
            "type": "Feature",
            "properties": {
                "id": p.get("OBJECTID"),
                "raion": raion,
                "diff_cat": diff_cat,
                "new_status": new_status,
                "est_time": est_time,
                "new_zone": new_zgroup,
                "new_desc": new_desc,
                "zone_index": p.get("zone_index") or "",
                "new_height": new_height,
                "old_stage": dom_old_stage,
                "old_zone": dom_old_zone,
                "old_height": dom_old_height,
                "change_label": change_label,
                "area_ha": round(area_ha, 2),
                "osm_cnt": osm_count,
                "otvod_cnt": otvod_count,
            },
            "geometry": geom_to_compact_geojson(g, simplify_tol=0.000035, decimals=5),
        })

        if (idx + 1) % 3000 == 0:
            print(f"   processed {idx + 1}/{len(gp_new['features'])} polygons...")

    print("6. Processing schools (Fact vs PDP)...")
    schools_features = []
    schools_by_district = defaultdict(lambda: {"fact": 0, "pdp": 0})
    for fn, stype in [("shkoly_fakt.geojson", "fact"), ("shkoly_pdp.geojson", "pdp")]:
        gj = load_geojson(RAW_DIR / fn)
        for feat in gj["features"]:
            g = safe_geom(feat.get("geometry"))
            if not g:
                continue
            mg = to_meters(g)
            raion = find_district(mg)
            schools_by_district[raion][stype] += 1
            p = feat.get("properties") or {}
            schools_features.append({
                "type": "Feature",
                "properties": {
                    "type": stype,
                    "name": p.get("name_object") or p.get("name") or ("Школа (факт)" if stype == "fact" else "Школа (ПДП)"),
                    "address": p.get("address") or p.get("note_") or "",
                    "floors": p.get("number_storeys") or p.get("floor") or "",
                    "raion": raion,
                },
                "geometry": geom_to_compact_geojson(g, simplify_tol=0, decimals=5),
            })

    print("7. Saving web/data GeoJSON & stats.json...")
    raiony_out = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {
                    "name": d["name"],
                    "area_km2": d["area_km2"],
                    "osm_construction_count": osm_by_district[d["name"]]["count"],
                    "osm_construction_ha": round(osm_by_district[d["name"]]["area_ha"], 1),
                    "schools_fact": schools_by_district[d["name"]]["fact"],
                    "schools_pdp": schools_by_district[d["name"]]["pdp"],
                    "diff_ha": {k: round(v, 1) for k, v in stats_by_district[d["name"]].items()},
                },
                "geometry": geom_to_compact_geojson(d["geom"], simplify_tol=0.0001, decimals=5),
            }
            for d in districts
        ],
    }

    outputs = {
        "raiony.geojson": raiony_out,
        "diff_zones.geojson": {"type": "FeatureCollection", "features": diff_features},
        "old_plan_2025.geojson": {"type": "FeatureCollection", "features": old_plan_2025_features},
        "osm_construction.geojson": {"type": "FeatureCollection", "features": osm_out_features},
        "schools_diff.geojson": {"type": "FeatureCollection", "features": schools_features},
        "zem_otvody.geojson": {"type": "FeatureCollection", "features": otvod_out_features},
    }

    for fname, obj in outputs.items():
        out_path = OUT_DIR / fname
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
        print(f"   wrote {fname}: {len(obj['features'])} features ({out_path.stat().st_size // 1024} KB)")

    top_transitions = sorted(
        [{"label": k, "area_ha": round(v, 1)} for k, v in transitions.items()],
        key=lambda x: x["area_ha"],
        reverse=True,
    )[:15]

    stats = {
        "total_polygons": len(diff_features),
        "by_diff_cat": {k: {"count": v["count"], "area_ha": round(v["area_ha"], 1)} for k, v in stats_by_cat.items()},
        "by_stage": {k: {"count": v["count"], "area_ha": round(v["area_ha"], 1)} for k, v in stats_by_stage.items()},
        "by_zone": {
            k: {sk: round(sv, 1) for sk, sv in v.items()}
            for k, v in sorted(stats_by_zone.items(), key=lambda kv: sum(kv[1].values()), reverse=True)
        },
        "by_district": {
            d: {k: round(v, 1) for k, v in vals.items()}
            for d, vals in stats_by_district.items()
        },
        "osm_by_district": {
            d: {"count": v["count"], "area_ha": round(v["area_ha"], 1)}
            for d, v in osm_by_district.items()
        },
        "schools_by_district": dict(schools_by_district),
        "old_2025_fate": {k: round(v, 1) for k, v in old_2025_fate.items()},
        "top_transitions": top_transitions,
    }
    with open(OUT_DIR / "stats.json", "w", encoding="utf-8") as f:
        json.dump(stats, f, ensure_ascii=False, indent=2)
    print("Done! stats.json saved.")


if __name__ == "__main__":
    main()
