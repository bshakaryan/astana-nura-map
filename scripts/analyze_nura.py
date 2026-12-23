#!/usr/bin/env python3
"""
Detailed spatial audit for Nura district (район Нура):
1. 2025 Plan Execution Audit: what was planned for 2025 (old_plan_2025 + Здания ПДП),
   what got built (Существующие здания + Zdaniya_sooruzheniya + OSM buildings),
   what is under active construction (OSM 2025-2026), and what was NOT built / shifted.
2. Greenery & Tree Removal Audit: intersect geoportal Озеленение + OSM woods/parks/trees
   with actual buildings, active OSM construction, and planned PDP/Genplan development.
3. Urban & Infrastructure Cost/Load Calculations (compensation planting, schools deficit, GFA, water/waste).

Outputs:
- web/data/nura_audit.json
- web/data/nura_plan2025_audit.geojson
- web/data/nura_pdp_sample.geojson
- web/data/nura_tree_loss.geojson
"""

import json
import math
import re
from collections import defaultdict
from pathlib import Path
from shapely import transform as shp_transform
from shapely.geometry import shape, mapping, GeometryCollection
from shapely.ops import unary_union
from shapely.strtree import STRtree
from shapely.validation import make_valid

BASE_DIR = Path(__file__).resolve().parent.parent
NURA_RAW_DIR = BASE_DIR / "data" / "nura_raw"
WEB_DATA_DIR = BASE_DIR / "web" / "data"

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
        polys = [s for s in g.geoms if s.geom_type in ("Polygon", "MultiPolygon") and not s.is_empty]
        if polys:
            g = unary_union(polys)
        else:
            return None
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


def geom_to_compact_geojson(geom, simplify_tol=0.00002, decimals=5):
    if simplify_tol and simplify_tol > 0:
        geom = geom.simplify(simplify_tol, preserve_topology=True)
    return _round_gj_geom(mapping(geom), decimals)


def to_wgs84_geom(m_geom):
    return shp_transform(
        m_geom,
        lambda coords: (
            coords / [M_PER_DEG_LON, M_PER_DEG_LAT] + [LON0, LAT0]
            if coords.shape[1] == 2
            else coords
        ),
    )


def load_json(path: Path) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def parse_floors(val) -> float:
    if val is None:
        return 1.0
    s = str(val).strip()
    m = re.findall(r"\d+", s)
    if not m:
        return 1.0
    nums = [int(x) for x in m if 1 <= int(x) <= 60]
    if not nums:
        return 1.0
    return sum(nums) / len(nums)


def classify_pdp_purpose(name: str | None) -> str:
    txt = (name or "").lower()
    if any(k in txt for k in ["школ", "детск", "сад", "ясли", "поликлиник", "больниц", "мед", "университет", "лицей", "гимназ"]):
        return "Соцобъекты (школы, сады, медицина)"
    if any(k in txt for k in ["многоквартир", "жилой комплекс", "жк"]):
        return "Многоквартирные ЖК"
    if any(k in txt for k in ["усадеб", "индивидуальн", "блокирован", "таунхаус", "коттедж", "жилой дом"]):
        return "Малоэтажная / усадебная / дома"
    if any(k in txt for k in ["строящ"]):
        return "Строящиеся здания (ПДП)"
    if any(k in txt for k in ["паркинг", "гараж", "тп ", "ктп", "грп", "кос ", "насос", "котельн"]):
        return "Инженерия и паркинги"
    return "Коммерция, админ. и прочее"


def is_residential_pdp(name: str | None) -> bool:
    txt = (name or "").lower()
    return any(k in txt for k in ["жил", "таунхаус", "блокирован", "коттедж", "жк", "усадеб"])


def classify_green_type(name: str | None, osm_nat: str | None = None, osm_lu: str | None = None, osm_lei: str | None = None) -> tuple[str, int]:
    """
    Returns (category, default_trees_per_ha).
    Categories:
      forest_belt: 450 trees/ha
      urban_green: 160 trees/ha
      mixed_green: 60 trees/ha
      lawn_only: 0 trees/ha (grass/lawn/reeds/gardens excluded from tree removal count)
    """
    txt = " ".join(filter(None, [name, osm_nat, osm_lu, osm_lei])).lower()
    if any(k in txt for k in ["лесопосад", "ель", "молодые", "сосн", "берез", "wood", "forest", "orchard", "tree_row"]):
        return "forest_belt", 450
    if any(k in txt for k in ["камыш", "трава", "огород", "цветы", "meadow"]):
        return "lawn_only", 0
    if txt.strip() in ("газон",):
        return "lawn_only", 0
    if any(k in txt for k in ["газон", "кустарник", "scrub", "recreation_ground"]):
        return "mixed_green", 60
    if any(k in txt for k in ["зелен", "парк", "сквер", "park", "garden"]):
        return "urban_green", 160
    return "urban_green", 140


def main():
    print("1. Loading Nura boundary & actual buildings...")
    raiony = load_json(WEB_DATA_DIR / "raiony.geojson")
    nura_feat = [ft for ft in raiony["features"] if ft["properties"]["name"] == "Нура"][0]
    nura_geom = safe_geom(nura_feat["geometry"])
    nura_m = to_meters(nura_geom)

    # Combine all factual built structures (Открытый_контур/15 + Zdaniya_sooruzheniya + OSM non-construction buildings)
    built_m_geoms = []
    seen_built_source = {"exist_bld": 0, "zdaniya_soor": 0, "osm_built": 0}

    for fn, key in [
        ("nura_exist_bld.geojson", "exist_bld"),
        ("nura_zdaniya_soor.geojson", "zdaniya_soor"),
        ("nura_osm_buildings.geojson", "osm_built"),
    ]:
        gj = load_json(NURA_RAW_DIR / fn)
        for ft in gj["features"]:
            p = ft.get("properties") or {}
            if key == "osm_built" and p.get("building") == "construction":
                continue
            g = safe_geom(ft.get("geometry"))
            if not g:
                continue
            mg = to_meters(g)
            if mg.area < 12:
                continue
            built_m_geoms.append(mg)
            seen_built_source[key] += 1

    print(f"   Loaded factual buildings in Nura: {seen_built_source} (total {len(built_m_geoms)})")
    built_tree = STRtree(built_m_geoms)

    # Active OSM construction inside Nura
    osm_all = load_json(WEB_DATA_DIR / "osm_construction.geojson")
    osm_constr_m = []
    for ft in osm_all["features"]:
        if (ft.get("properties") or {}).get("raion") != "Нура":
            continue
        g = safe_geom(ft.get("geometry"))
        if not g:
            continue
        mg = to_meters(g)
        if mg.geom_type not in ("Polygon", "MultiPolygon"):
            mg = mg.buffer(6.0)
        if mg.area >= 20:
            osm_constr_m.append(mg)
    osm_constr_tree = STRtree(osm_constr_m) if osm_constr_m else None
    print(f"   Active OSM construction polygons in Nura: {len(osm_constr_m)}")

    # 2. Audit of Old Plan "Проектное 2025" zones inside Nura
    print("2. Auditing Old Plan 'Проектное 2025' zones in Nura...")
    old_2025_all = load_json(WEB_DATA_DIR / "old_plan_2025.geojson")
    diff_zones_all = load_json(WEB_DATA_DIR / "diff_zones.geojson")
    nura_new_zones = []
    nura_new_zone_props = []
    for ft in diff_zones_all["features"]:
        if (ft.get("properties") or {}).get("raion") == "Нура":
            g = safe_geom(ft.get("geometry"))
            if g:
                nura_new_zones.append(to_meters(g))
                nura_new_zone_props.append(ft["properties"])
    new_zone_tree = STRtree(nura_new_zones)

    nura_2025_features = []
    zone_2025_stats = defaultdict(lambda: {"count": 0, "area_ha": 0.0, "built_footprint_ha": 0.0})
    zone_2025_by_type = defaultdict(lambda: {"built_ha": 0.0, "in_progress_ha": 0.0, "not_built_ha": 0.0})

    for ft in old_2025_all["features"]:
        p = ft.get("properties") or {}
        if p.get("raion") != "Нура":
            continue
        g = safe_geom(ft.get("geometry"))
        if not g:
            continue
        mg = to_meters(g).intersection(nura_m)
        if mg.is_empty or mg.area < 50:
            continue
        area_ha = mg.area / 1e4

        # Check factual built footprint inside this Проектное 2025 zone
        b_hits = built_tree.query(mg, predicate="intersects")
        b_polys = []
        for bi in b_hits:
            inter = mg.intersection(built_m_geoms[bi])
            if not inter.is_empty and inter.area > 15:
                b_polys.append(inter)
        built_union = unary_union(b_polys) if b_polys else None
        built_fp_area = built_union.area if built_union else 0.0
        built_fp_ha = built_fp_area / 1e4
        built_pct = (built_fp_area / mg.area) * 100.0

        # Check active OSM construction inside
        osm_area = 0.0
        if osm_constr_tree is not None:
            for oi in osm_constr_tree.query(mg, predicate="intersects"):
                osm_area += mg.intersection(osm_constr_m[oi]).area

        # Check dominant new Genplan status
        new_existing_area = 0.0
        new_est_times = defaultdict(float)
        for zi in new_zone_tree.query(mg, predicate="intersects"):
            inter_a = mg.intersection(nura_new_zones[zi]).area
            if inter_a > 10:
                zp = nura_new_zone_props[zi]
                if zp.get("new_status") == "Существующие":
                    new_existing_area += inter_a
                new_est_times[zp.get("est_time")] += inter_a

        dom_new_time = max(new_est_times.items(), key=lambda kv: kv[1])[0] if new_est_times else 2035
        new_exist_share = new_existing_area / mg.area

        if built_pct >= 6.0 or (len(b_polys) >= 3 and built_fp_area >= 400) or (new_exist_share >= 0.5 and len(b_polys) >= 1):
            status = "built"
            status_ru = "Построилось (факт)"
        elif osm_area > 150 or (osm_area / mg.area) >= 0.03:
            status = "in_progress"
            status_ru = "Строится сейчас (OSM)"
        else:
            status = "not_built"
            status_ru = "Не построено / перенесено"

        zgroup = p.get("zone_group") or "Прочие"
        zone_2025_stats[status]["count"] += 1
        zone_2025_stats[status]["area_ha"] += area_ha
        zone_2025_stats[status]["built_footprint_ha"] += built_fp_ha
        zone_2025_by_type[zgroup][f"{status}_ha"] += area_ha

        nura_2025_features.append({
            "type": "Feature",
            "properties": {
                "status": status,
                "status_ru": status_ru,
                "zone_group": zgroup,
                "functional": p.get("functional") or zgroup,
                "height": p.get("height") or "—",
                "area_ha": round(area_ha, 2),
                "built_cnt": len(b_polys),
                "built_fp_ha": round(built_fp_ha, 2),
                "built_pct": round(built_pct, 1),
                "osm_constr_ha": round(osm_area / 1e4, 2),
                "new_est_time": dom_new_time,
            },
            "geometry": geom_to_compact_geojson(to_wgs84_geom(mg), simplify_tol=0.00002),
        })

    print("   Nura 2025 Zone Audit:", {k: {sk: round(sv, 1) for sk, sv in v.items()} for k, v in zone_2025_stats.items()})

    # 3. Building-by-Building PDP Audit in Nura
    print("3. Auditing PDP buildings (nura_pdp_bld) vs Factual Buildings...")
    pdp_raw = load_json(NURA_RAW_DIR / "nura_pdp_bld.geojson")
    nura_2025_m = [to_meters(safe_geom(f["geometry"])) for f in nura_2025_features]
    nura_2025_tree = STRtree(nura_2025_m) if nura_2025_m else None

    pdp_summary = {
        "total_count": 0,
        "built_count": 0,
        "in_progress_count": 0,
        "not_built_count": 0,
        "total_gfa_m2": 0.0,
        "built_gfa_m2": 0.0,
        "in_progress_gfa_m2": 0.0,
        "not_built_gfa_m2": 0.0,
        "unbuilt_res_gfa_m2": 0.0,
        "plan2025_unbuilt_res_gfa_m2": 0.0,
        "in_plan2025_total": 0,
        "in_plan2025_built": 0,
        "in_plan2025_in_progress": 0,
        "in_plan2025_not_built": 0,
    }
    pdp_2025_by_purpose = defaultdict(lambda: {"built": 0, "in_progress": 0, "not_built": 0})
    pdp_sample_features = []

    for ft in pdp_raw["features"]:
        g = safe_geom(ft.get("geometry"))
        if not g:
            continue
        mg = to_meters(g)
        if mg.area < 20:
            continue
        p = ft.get("properties") or {}
        floors = parse_floors(p.get("FLOOR"))
        gfa = mg.area * floors

        # Check overlap with factual buildings
        b_inter = 0.0
        for bi in built_tree.query(mg, predicate="intersects"):
            b_inter += mg.intersection(built_m_geoms[bi]).area
        b_share = b_inter / mg.area

        c_inter = 0.0
        if osm_constr_tree is not None:
            for oi in osm_constr_tree.query(mg, predicate="intersects"):
                c_inter += mg.intersection(osm_constr_m[oi]).area
        c_share = c_inter / mg.area

        in_2025 = False
        if nura_2025_tree is not None and len(nura_2025_tree.query(mg, predicate="intersects")) > 0:
            in_2025 = True

        purpose_cat = classify_pdp_purpose(p.get("NAME"))
        res_flag = is_residential_pdp(p.get("NAME"))

        if b_share >= 0.25:
            b_status = "built"
            pdp_summary["built_count"] += 1
            pdp_summary["built_gfa_m2"] += gfa
            if in_2025:
                pdp_summary["in_plan2025_built"] += 1
                pdp_2025_by_purpose[purpose_cat]["built"] += 1
        elif c_share >= 0.15:
            b_status = "in_progress"
            pdp_summary["in_progress_count"] += 1
            pdp_summary["in_progress_gfa_m2"] += gfa
            if res_flag:
                pdp_summary["unbuilt_res_gfa_m2"] += gfa
            if in_2025:
                pdp_summary["in_plan2025_in_progress"] += 1
                pdp_2025_by_purpose[purpose_cat]["in_progress"] += 1
                if res_flag:
                    pdp_summary["plan2025_unbuilt_res_gfa_m2"] += gfa
        else:
            b_status = "not_built"
            pdp_summary["not_built_count"] += 1
            pdp_summary["not_built_gfa_m2"] += gfa
            if res_flag:
                pdp_summary["unbuilt_res_gfa_m2"] += gfa
            if in_2025:
                pdp_summary["in_plan2025_not_built"] += 1
                pdp_2025_by_purpose[purpose_cat]["not_built"] += 1
                if res_flag:
                    pdp_summary["plan2025_unbuilt_res_gfa_m2"] += gfa

        pdp_summary["total_count"] += 1
        pdp_summary["total_gfa_m2"] += gfa
        if in_2025:
            pdp_summary["in_plan2025_total"] += 1

        # Keep multi-storey/non-trivial PDP buildings in 2025 or major footprints (>=350 m2) for crisp map display
        if in_2025 or mg.area >= 450:
            pdp_sample_features.append({
                "type": "Feature",
                "properties": {
                    "status": b_status,
                    "name": p.get("NAME") or "Проектируемое здание (ПДП)",
                    "floors": floors,
                    "footprint_m2": round(mg.area, 0),
                    "gfa_m2": round(gfa, 0),
                    "in_plan2025": in_2025,
                },
                "geometry": geom_to_compact_geojson(g, simplify_tol=0.000015),
            })

    print(f"   PDP buildings in Nura: {pdp_summary['total_count']} (built={pdp_summary['built_count']}, prog={pdp_summary['in_progress_count']}, unbuilt={pdp_summary['not_built_count']})")

    # 4. Greenery & Tree Removal Audit in Nura
    print("4. Auditing greenery & tree loss in Nura...")
    green_gp = load_json(NURA_RAW_DIR / "nura_green_geoportal.geojson")
    green_osm = load_json(NURA_RAW_DIR / "nura_osm_greenery.geojson")

    # Collect greenery polygons (geoportal primary + OSM forests/parks) and OSM point trees
    green_items = []
    osm_point_trees = []
    green_totals_by_type = defaultdict(float)

    for ft in green_gp["features"]:
        g = safe_geom(ft.get("geometry"))
        if not g:
            continue
        mg = to_meters(g)
        if mg.area < 10:
            continue
        p = ft.get("properties") or {}
        cat, density = classify_green_type(p.get("NAME"))
        green_totals_by_type[cat] += mg.area / 1e4
        if cat == "lawn_only":
            continue
        green_items.append({
            "source": "Геопортал (Озеленение)",
            "name": p.get("NAME") or "Зелёные насаждения",
            "cat": cat,
            "density": density,
            "m_geom": mg,
        })

    gp_green_tree = STRtree([it["m_geom"] for it in green_items]) if green_items else None

    for ft in green_osm["features"]:
        p = ft.get("properties") or {}
        geom_dict = ft.get("geometry")
        if not geom_dict:
            continue
        if geom_dict["type"] == "Point":
            pt_m = to_meters(shape(geom_dict))
            osm_point_trees.append({"pt_m": pt_m, "name": p.get("name") or "Дерево OSM"})
            continue
        g = safe_geom(geom_dict)
        if not g:
            continue
        mg = to_meters(g)
        if mg.geom_type not in ("Polygon", "MultiPolygon"):
            mg = mg.buffer(3.0)
        if mg.area < 50:
            continue
        cat, density = classify_green_type(p.get("name"), p.get("natural"), p.get("landuse"), p.get("leisure"))
        if cat == "lawn_only":
            continue
        # Subtract geoportal greenery overlap to avoid double counting
        if gp_green_tree is not None:
            hits = gp_green_tree.query(mg, predicate="intersects")
            if len(hits) > 0:
                ov = unary_union([green_items[hi]["m_geom"] for hi in hits])
                mg = mg.difference(ov)
                if mg.is_empty or mg.area < 50:
                    continue
        green_totals_by_type[cat] += mg.area / 1e4
        green_items.append({
            "source": "OpenStreetMap",
            "name": p.get("name") or "Лесной массив / парк OSM",
            "cat": cat,
            "density": density,
            "m_geom": mg,
        })

    print(f"   Tree-bearing greenery polygons in Nura: {len(green_items)}, OSM point trees: {len(osm_point_trees)}")
    green_tree = STRtree([it["m_geom"] for it in green_items]) if green_items else None

    # Build 3 development impact masks in Nura:
    # A) Built footprints (уже утрачено под застройку)
    # B) Active OSM construction (под угрозой / сносится сейчас 2025-2026)
    # C) Planned PDP buildings NOT yet built (будет удалено при реализации ПДП)
    pdp_all_unbuilt_m = []
    for ft in pdp_raw["features"]:
        g = safe_geom(ft.get("geometry"))
        if not g:
            continue
        mg = to_meters(g)
        if mg.area < 20:
            continue
        # Only if not already built
        is_b = False
        for bi in built_tree.query(mg, predicate="intersects"):
            if mg.intersection(built_m_geoms[bi]).area / mg.area >= 0.25:
                is_b = True
                break
        if not is_b:
            pdp_all_unbuilt_m.append(mg)

    # Also planned development zones (2025/2030/2035 residential/commercial/industrial) in Nura
    planned_dev_zones_m = [
        nura_new_zones[i]
        for i, zp in enumerate(nura_new_zone_props)
        if zp.get("new_status") == "Проектируемые"
        and zp.get("new_zone") in ("Жилые зоны", "Общественно-деловые и соцобъекты", "Промышленные и коммунально-складские", "Транспорт и инженерная инфраструктура")
    ]

    loss_stats = {
        "already_built": {"area_ha": 0.0, "est_trees": 0, "osm_point_trees": 0, "by_green_cat": defaultdict(float)},
        "active_osm_construction": {"area_ha": 0.0, "est_trees": 0, "osm_point_trees": 0, "by_green_cat": defaultdict(float)},
        "planned_pdp_buildings": {"area_ha": 0.0, "est_trees": 0, "osm_point_trees": 0, "by_green_cat": defaultdict(float)},
        "planned_genplan_zones": {"area_ha": 0.0, "est_trees": 0, "osm_point_trees": 0, "by_green_cat": defaultdict(float)},
    }
    tree_loss_features = []

    def compute_greenery_loss(impact_geoms: list, impact_key: str, impact_label: str, record_features: bool = True):
        if not impact_geoms or green_tree is None:
            return
        imp_tree = STRtree(impact_geoms)
        # Count OSM point trees inside impact
        for ot in osm_point_trees:
            if len(imp_tree.query(ot["pt_m"], predicate="intersects")) > 0:
                loss_stats[impact_key]["osm_point_trees"] += 1

        # Intersect greenery polygons with impact mask
        for git in green_items:
            hits = imp_tree.query(git["m_geom"], predicate="intersects")
            if len(hits) == 0:
                continue
            imp_union = unary_union([impact_geoms[hi] for hi in hits])
            inter = git["m_geom"].intersection(imp_union)
            if isinstance(inter, GeometryCollection):
                polys = [s for s in inter.geoms if s.geom_type in ("Polygon", "MultiPolygon") and not s.is_empty]
                inter = unary_union(polys) if polys else GeometryCollection()
            if inter.is_empty or inter.area < 10:
                continue
            ha = inter.area / 1e4
            trees = round(ha * git["density"])
            loss_stats[impact_key]["area_ha"] += ha
            loss_stats[impact_key]["est_trees"] += trees
            loss_stats[impact_key]["by_green_cat"][git["cat"]] += ha

            if record_features and inter.area >= 40:
                tree_loss_features.append({
                    "type": "Feature",
                    "properties": {
                        "impact": impact_key,
                        "impact_label": impact_label,
                        "green_name": git["name"],
                        "green_cat": git["cat"],
                        "source": git["source"],
                        "area_ha": round(ha, 3),
                        "area_m2": round(inter.area, 0),
                        "est_trees": trees,
                        "density_per_ha": git["density"],
                    },
                    "geometry": geom_to_compact_geojson(to_wgs84_geom(inter), simplify_tol=0.000015),
                })

    compute_greenery_loss(built_m_geoms, "already_built", "Уже застроено поверх озеленения")
    compute_greenery_loss(osm_constr_m, "active_osm_construction", "Вырубка / стройки OSM (2025–2026)")
    compute_greenery_loss(pdp_all_unbuilt_m, "planned_pdp_buildings", "Попадает под проектируемые здания ПДП")
    compute_greenery_loss(planned_dev_zones_m, "planned_genplan_zones", "Попадает в проектные зоны застройки 2030–2035", record_features=False)

    # 5. Compute Urban / Infrastructure Load & Cost Model for Nura
    # Schools in Nura
    schools_nura = load_json(WEB_DATA_DIR / "stats.json")["schools_by_district"].get("Нура", {"fact": 44, "pdp": 81})
    school_deficit = max(0, schools_nura["pdp"] - schools_nura["fact"])

    # Unbuilt RESIDENTIAL GFA -> population & utility loads (~42 m2 gross residential GFA per resident)
    unbuilt_res_gfa_m2 = pdp_summary["unbuilt_res_gfa_m2"]
    plan2025_res_gfa_m2 = pdp_summary["plan2025_unbuilt_res_gfa_m2"]
    est_new_residents_2025 = round(plan2025_res_gfa_m2 / 42.0)
    est_new_residents_full_pdp = round(unbuilt_res_gfa_m2 / 42.0)
    water_m3_day_2025 = round(est_new_residents_2025 * 0.25)   # ~250 L/day per resident
    waste_tons_year_2025 = round(est_new_residents_2025 * 0.4) # ~400 kg/year per resident
    water_m3_day_full = round(est_new_residents_full_pdp * 0.25)
    waste_tons_year_full = round(est_new_residents_full_pdp * 0.4)

    # Tree totals for 2025-2026 active + PDP footprint removal (excluding already built historical overlap)
    future_loss_trees = (
        loss_stats["active_osm_construction"]["est_trees"]
        + loss_stats["planned_pdp_buildings"]["est_trees"]
    )
    future_loss_ha = (
        loss_stats["active_osm_construction"]["area_ha"]
        + loss_stats["planned_pdp_buildings"]["area_ha"]
    )

    audit_summary = {
        "district": "Нура",
        "district_area_km2": nura_feat["properties"]["area_km2"],
        "factual_buildings_count": len(built_m_geoms),
        "osm_construction_count": len(osm_constr_m),
        "plan2025_zones": {
            k: {
                "count": v["count"],
                "area_ha": round(v["area_ha"], 1),
                "built_footprint_ha": round(v["built_footprint_ha"], 1),
            }
            for k, v in zone_2025_stats.items()
        },
        "plan2025_by_type": {
            k: {sk: round(sv, 1) for sk, sv in v.items()}
            for k, v in zone_2025_by_type.items()
        },
        "pdp_buildings": {
            "total_count": pdp_summary["total_count"],
            "built_count": pdp_summary["built_count"],
            "in_progress_count": pdp_summary["in_progress_count"],
            "not_built_count": pdp_summary["not_built_count"],
            "total_gfa_thousand_m2": round(pdp_summary["total_gfa_m2"] / 1000.0, 1),
            "built_gfa_thousand_m2": round(pdp_summary["built_gfa_m2"] / 1000.0, 1),
            "in_progress_gfa_thousand_m2": round(pdp_summary["in_progress_gfa_m2"] / 1000.0, 1),
            "not_built_gfa_thousand_m2": round(pdp_summary["not_built_gfa_m2"] / 1000.0, 1),
            "in_plan2025_total": pdp_summary["in_plan2025_total"],
            "in_plan2025_built": pdp_summary["in_plan2025_built"],
            "in_plan2025_in_progress": pdp_summary["in_plan2025_in_progress"],
            "in_plan2025_not_built": pdp_summary["in_plan2025_not_built"],
            "plan2025_by_purpose": dict(pdp_2025_by_purpose),
        },
        "greenery": {
            "total_green_ha_by_cat": {k: round(v, 1) for k, v in green_totals_by_type.items()},
            "osm_mapped_trees_total": len(osm_point_trees),
            "loss": {
                k: {
                    "area_ha": round(v["area_ha"], 2),
                    "est_trees": v["est_trees"],
                    "osm_point_trees": v["osm_point_trees"],
                    "by_green_cat_ha": {gk: round(gv, 2) for gk, gv in v["by_green_cat"].items()},
                }
                for k, v in loss_stats.items()
            },
            "future_pdp_and_construction_ha": round(future_loss_ha, 2),
            "future_pdp_and_construction_trees": future_loss_trees,
            "default_norms": {
                "forest_belt_trees_per_ha": 450,
                "urban_green_trees_per_ha": 160,
                "mixed_green_trees_per_ha": 60,
                "compensation_ratio": 10,
                "cost_per_tree_kzt": 95000,
                "removal_cost_per_tree_kzt": 25000,
            },
        },
        "infrastructure_loads": {
            "schools_fact": schools_nura["fact"],
            "schools_pdp": schools_nura["pdp"],
            "schools_deficit": school_deficit,
            "default_school_cost_billion_kzt": 7.5,
            "plan2025_unbuilt_res_gfa_thousand_m2": round(plan2025_res_gfa_m2 / 1000.0, 1),
            "full_pdp_unbuilt_res_gfa_thousand_m2": round(unbuilt_res_gfa_m2 / 1000.0, 1),
            "est_new_residents_2025": est_new_residents_2025,
            "est_new_residents_full_pdp": est_new_residents_full_pdp,
            "water_m3_per_day_2025": water_m3_day_2025,
            "waste_tons_per_year_2025": waste_tons_year_2025,
            "water_m3_per_day_full": water_m3_day_full,
            "waste_tons_per_year_full": waste_tons_year_full,
        },
    }

    # Write outputs
    out_files = [
        ("nura_plan2025_audit.geojson", {"type": "FeatureCollection", "features": nura_2025_features}),
        ("nura_pdp_sample.geojson", {"type": "FeatureCollection", "features": pdp_sample_features}),
        ("nura_tree_loss.geojson", {"type": "FeatureCollection", "features": tree_loss_features}),
    ]
    for fname, obj in out_files:
        p = WEB_DATA_DIR / fname
        with open(p, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
        print(f"   wrote {fname}: {len(obj['features'])} features ({p.stat().st_size // 1024} KB)")

    with open(WEB_DATA_DIR / "nura_audit.json", "w", encoding="utf-8") as f:
        json.dump(audit_summary, f, ensure_ascii=False, indent=2)
    print("Done! nura_audit.json saved.")


if __name__ == "__main__":
    main()
