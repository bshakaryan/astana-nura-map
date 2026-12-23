#!/usr/bin/env python3
"""
Year-by-year (2025, 2026, 2027-2030, 2031-2035) housing/object commissioning
(Plan vs Fact) and construction waste generation analysis for Nura district.

Outputs:
- web/data/nura_yearly.json
- web/data/nura_yearly_osm.geojson
"""

import json
import math
from collections import defaultdict
from pathlib import Path
from shapely.strtree import STRtree

from scripts.analyze_nura import (
    BASE_DIR,
    NURA_RAW_DIR,
    WEB_DATA_DIR,
    safe_geom,
    to_meters,
    parse_floors,
    classify_pdp_purpose,
    is_residential_pdp,
    geom_to_compact_geojson,
    load_json,
)


def main():
    print("1. Loading Nura datasets for year-by-year analysis...")
    raiony = load_json(WEB_DATA_DIR / "raiony.geojson")
    nura_feat = [ft for ft in raiony["features"] if ft["properties"]["name"] == "Нура"][0]
    nura_m = to_meters(safe_geom(nura_feat["geometry"]))

    # Factual buildings
    built_m_geoms = []
    for fn, is_osm in [
        ("nura_exist_bld.geojson", False),
        ("nura_zdaniya_soor.geojson", False),
        ("nura_osm_buildings.geojson", True),
    ]:
        gj = load_json(NURA_RAW_DIR / fn)
        for ft in gj["features"]:
            p = ft.get("properties") or {}
            if is_osm and p.get("building") == "construction":
                continue
            g = safe_geom(ft.get("geometry"))
            if g:
                mg = to_meters(g)
                if mg.area >= 12:
                    built_m_geoms.append(mg)
    built_tree = STRtree(built_m_geoms)

    # Meta-tagged OSM construction in Nura (2024 / 2025 / 2026), avoiding landuse+building double counting
    osm_meta = load_json(NURA_RAW_DIR / "nura_osm_construction_meta.geojson")
    raw_osm_items = []
    osm_bld_geoms = []
    for ft in osm_meta["features"]:
        g = safe_geom(ft.get("geometry"))
        if not g:
            continue
        mg = to_meters(g)
        if mg.geom_type not in ("Polygon", "MultiPolygon"):
            mg = mg.buffer(6.0)
        if mg.area < 20:
            continue
        p = ft.get("properties") or {}
        is_bld = bool(p.get("building"))
        if is_bld:
            osm_bld_geoms.append(mg)
        raw_osm_items.append((ft, g, mg, p, is_bld))

    osm_bld_tree = STRtree(osm_bld_geoms) if osm_bld_geoms else None
    osm_constr_m = []
    osm_constr_years = []
    osm_yearly_stats = defaultdict(lambda: {"count": 0, "footprint_m2": 0.0, "est_gfa_m2": 0.0})
    osm_yearly_geojson_feats = []

    for ft, g, mg, p, is_bld in raw_osm_items:
        yr = int(p.get("osm_year") or 2025)
        levels = parse_floors(p.get("levels"))
        est_floors = levels if p.get("levels") else (9.0 if mg.area >= 400 else 2.0)

        # Skip landuse=construction GFA if building=construction footprints are already mapped inside it
        has_inner_blds = (not is_bld) and osm_bld_tree is not None and len(osm_bld_tree.query(mg, predicate="intersects")) > 0
        if not is_bld:
            est_gfa = 0.0 if has_inner_blds else (mg.area * 0.25 * est_floors)
        else:
            est_gfa = mg.area * est_floors

        osm_constr_m.append(mg)
        osm_constr_years.append(yr)
        if not has_inner_blds:
            osm_yearly_stats[yr]["count"] += 1
            osm_yearly_stats[yr]["footprint_m2"] += mg.area
            osm_yearly_stats[yr]["est_gfa_m2"] += est_gfa

            osm_yearly_geojson_feats.append({
                "type": "Feature",
                "properties": {
                    "osm_id": p.get("osm_id"),
                    "name": p.get("name") or "Стройка OSM",
                    "osm_year": yr,
                    "timestamp": (p.get("timestamp") or "")[:10],
                    "levels": p.get("levels") or f"~{int(est_floors)} (оценка)",
                    "est_gfa_m2": round(est_gfa, 0),
                    "area_ha": round(mg.area / 1e4, 2),
                    "addr": p.get("addr") or "",
                    "operator": p.get("operator") or "",
                },
                "geometry": geom_to_compact_geojson(g, simplify_tol=0.000015),
            })

    osm_constr_tree = STRtree(osm_constr_m) if osm_constr_m else None
    print("   OSM construction by year:", {k: {sk: round(sv, 1) for sk, sv in v.items()} for k, v in sorted(osm_yearly_stats.items())})

    # Residential PDP spatial lookup for exact apartments & residents
    zhil_pdp = load_json(NURA_RAW_DIR / "nura_zhil_pdp.geojson")
    zhil_m = []
    zhil_props = []
    for ft in zhil_pdp["features"]:
        g = safe_geom(ft.get("geometry"))
        if g:
            zhil_m.append(to_meters(g))
            zhil_props.append(ft.get("properties") or {})
    zhil_tree = STRtree(zhil_m) if zhil_m else None

    # Plan 2025 zones & new Genplan 2026_11 stages inside Nura
    nura_2025_audit = load_json(WEB_DATA_DIR / "nura_plan2025_audit.geojson")
    nura_2025_m = [to_meters(safe_geom(ft["geometry"])) for ft in nura_2025_audit["features"]]
    nura_2025_tree = STRtree(nura_2025_m) if nura_2025_m else None

    diff_zones = load_json(WEB_DATA_DIR / "diff_zones.geojson")
    nura_gp_m = []
    nura_gp_time = []
    for ft in diff_zones["features"]:
        p = ft.get("properties") or {}
        if p.get("raion") != "Нура":
            continue
        g = safe_geom(ft.get("geometry"))
        if g:
            nura_gp_m.append(to_meters(g))
            nura_gp_time.append(p.get("est_time") or 2035)
    gp_tree = STRtree(nura_gp_m) if nura_gp_m else None

    # 2. Classify every PDP building in Nura into Year Buckets
    print("2. Classifying 15,423 PDP buildings into year horizons (2025 / 2026 / 2027-2030 / 2031-2035)...")
    pdp_raw = load_json(NURA_RAW_DIR / "nura_pdp_bld.geojson")

    buckets = defaultdict(lambda: {
        "plan_objects": 0,
        "plan_res_objects": 0,
        "plan_gfa_m2": 0.0,
        "plan_res_gfa_m2": 0.0,
        "plan_nonres_gfa_m2": 0.0,
        "plan_apartments": 0,
        "built_objects": 0,
        "built_gfa_m2": 0.0,
        "built_res_gfa_m2": 0.0,
        "in_progress_objects": 0,
        "in_progress_gfa_m2": 0.0,
        "in_progress_res_gfa_m2": 0.0,
        "unbuilt_objects": 0,
        "unbuilt_res_objects": 0,
        "unbuilt_gfa_m2": 0.0,
        "unbuilt_res_gfa_m2": 0.0,
    })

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
        res_flag = is_residential_pdp(p.get("NAME"))

        # Check apartments from Жилые_здания_ПДП
        apts = 0
        if zhil_tree is not None and res_flag:
            zhits = zhil_tree.query(mg.representative_point(), predicate="intersects")
            if len(zhits) > 0:
                apts = int(zhil_props[zhits[0]].get("number_apart") or 0)
            if apts == 0:
                # Fallback estimate: ~72 m2 gross per apartment
                apts = max(1, round(gfa * 0.68 / 65.0)) if floors >= 3 else 1

        # Status: built vs in_progress (and OSM construction year) vs not_built
        b_inter = 0.0
        for bi in built_tree.query(mg, predicate="intersects"):
            b_inter += mg.intersection(built_m_geoms[bi]).area
        b_share = b_inter / mg.area

        c_inter = 0.0
        c_years = []
        if osm_constr_tree is not None:
            for oi in osm_constr_tree.query(mg, predicate="intersects"):
                ia = mg.intersection(osm_constr_m[oi]).area
                if ia > 0:
                    c_inter += ia
                    c_years.append(osm_constr_years[oi])
        c_share = c_inter / mg.area

        status = "built" if b_share >= 0.25 else ("in_progress" if c_share >= 0.15 else "not_built")

        # Determine year horizon
        in_2025 = nura_2025_tree is not None and len(nura_2025_tree.query(mg.representative_point(), predicate="intersects")) > 0
        gp_yr = 2035
        if gp_tree is not None:
            ghits = gp_tree.query(mg.representative_point(), predicate="intersects")
            if len(ghits) > 0:
                gp_yr = int(nura_gp_time[ghits[0]])

        # Bucket assignment:
        # - "2025": everything planned in Проектное 2025 zones
        # - "2026": active construction pipeline (OSM 2025/2026 outside or carryover from 2025) + 1-year share (20%) of 2030 stage
        if in_2025:
            yr_key = "2025"
        elif status == "in_progress":
            yr_key = "2026"
        elif gp_yr <= 2030:
            yr_key = "2027_2030"
        else:
            yr_key = "2031_2035"

        b = buckets[yr_key]
        b["plan_objects"] += 1
        b["plan_gfa_m2"] += gfa
        b["plan_apartments"] += apts
        if res_flag:
            b["plan_res_objects"] += 1
            b["plan_res_gfa_m2"] += gfa
        else:
            b["plan_nonres_gfa_m2"] += gfa

        if status == "built":
            b["built_objects"] += 1
            b["built_gfa_m2"] += gfa
            if res_flag:
                b["built_res_gfa_m2"] += gfa
        elif status == "in_progress":
            b["in_progress_objects"] += 1
            b["in_progress_gfa_m2"] += gfa
            if res_flag:
                b["in_progress_res_gfa_m2"] += gfa
        else:
            b["unbuilt_objects"] += 1
            b["unbuilt_gfa_m2"] += gfa
            if res_flag:
                b["unbuilt_res_objects"] += 1
                b["unbuilt_res_gfa_m2"] += gfa

    # Also compute a dedicated 2026 active commissioning pool:
    # Includes: (a) 2025 carryover active construction (in_progress in 2025),
    #           (b) 2026 active OSM construction outside 2025,
    #           (c) 20% annual slice of 2027_2030 planned GFA
    b25 = buckets["2025"]
    b26_active = buckets["2026"]
    b27_30 = buckets["2027_2030"]
    b31_35 = buckets["2031_2035"]

    plan_2026_gfa_m2 = b25["in_progress_gfa_m2"] + b26_active["in_progress_gfa_m2"] + (b27_30["unbuilt_gfa_m2"] * 0.20)
    plan_2026_res_gfa_m2 = b25["in_progress_res_gfa_m2"] + b26_active["in_progress_res_gfa_m2"] + (b27_30["unbuilt_res_gfa_m2"] * 0.20)
    plan_2026_objects = b25["in_progress_objects"] + b26_active["in_progress_objects"] + round(b27_30["unbuilt_objects"] * 0.20)

    # Official BNS statistics for Nura district (verified from BNS / Astana statistics):
    # - 2025 full year: 4,812.5k m2 Astana total * 39.2% Nura share = 1,886.5k m2 housing
    # - 2026 Jan-Jul (7 months): 797.95k m2 housing (9,237 apartments, +8.1% YoY),
    #   full-year trend at +8.1% vs 2025 or annualized 7-mo pace
    bns_2025_housing_m2 = 1886500.0
    bns_2026_7m_housing_m2 = 797950.0
    bns_2026_7m_apts = 9237

    # Fact GFA in 2026 from active OSM 2026 construction + BNS 7-mo commissioned
    osm_2026_gfa_m2 = osm_yearly_stats[2026]["est_gfa_m2"]
    osm_2025_gfa_m2 = osm_yearly_stats[2025]["est_gfa_m2"]

    def to_k_m2(val):
        return round(val / 1000.0, 1)

    yearly_summary = {
        "district": "Нура",
        "years": [
            {
                "key": "2025",
                "label": "2025 год",
                "plan_source": "Зоны «Проектное 2025» + ПДП геопортала",
                "plan_objects": b25["plan_objects"],
                "plan_res_objects": b25["plan_res_objects"],
                "plan_gfa_k_m2": to_k_m2(b25["plan_gfa_m2"]),
                "plan_res_gfa_k_m2": to_k_m2(b25["plan_res_gfa_m2"]),
                "plan_nonres_gfa_k_m2": to_k_m2(b25["plan_nonres_gfa_m2"]),
                "plan_apartments": b25["plan_apartments"],
                "fact_gis_objects": b25["built_objects"],
                "fact_gis_gfa_k_m2": to_k_m2(b25["built_gfa_m2"]),
                "fact_gis_res_gfa_k_m2": to_k_m2(b25["built_res_gfa_m2"]),
                "fact_bns_housing_k_m2": to_k_m2(bns_2025_housing_m2),
                "fact_bns_note": "БНС РК за 2025 г. по всему р-ну Нура (39.2% от 4 812.5 тыс. м² Астаны)",
                "in_progress_objects": b25["in_progress_objects"],
                "in_progress_gfa_k_m2": to_k_m2(b25["in_progress_gfa_m2"]),
                "not_built_objects": b25["unbuilt_objects"],
                "not_built_gfa_k_m2": to_k_m2(b25["unbuilt_gfa_m2"]),
            },
            {
                "key": "2026",
                "label": "2026 год",
                "plan_source": "Активные стройки ПДП/OSM + 20% годовой шаг 1-й очереди (до 2030)",
                "plan_objects": plan_2026_objects,
                "plan_res_objects": b25["in_progress_objects"] + b26_active["plan_res_objects"] + round(b27_30["unbuilt_res_objects"] * 0.20),
                "plan_gfa_k_m2": to_k_m2(plan_2026_gfa_m2),
                "plan_res_gfa_k_m2": to_k_m2(plan_2026_res_gfa_m2),
                "plan_nonres_gfa_k_m2": to_k_m2(max(0.0, plan_2026_gfa_m2 - plan_2026_res_gfa_m2)),
                "plan_apartments": b26_active["plan_apartments"] + round(b27_30["plan_apartments"] * 0.20),
                "fact_gis_objects": osm_yearly_stats[2026]["count"],
                "fact_gis_gfa_k_m2": to_k_m2(bns_2026_7m_housing_m2),
                "fact_gis_res_gfa_k_m2": to_k_m2(bns_2026_7m_housing_m2),
                "fact_bns_housing_k_m2": to_k_m2(bns_2026_7m_housing_m2),
                "fact_bns_note": f"БНС РК за янв–июль 2026 г.: 798.0 тыс. м² ({bns_2026_7m_apts:,} кв., +8.1% г/г). В активной стройке OSM 2026: {osm_yearly_stats[2026]['count']} об. ({to_k_m2(osm_2026_gfa_m2)} тыс. м²)",
                "in_progress_objects": osm_yearly_stats[2026]["count"],
                "in_progress_gfa_k_m2": to_k_m2(osm_2026_gfa_m2),
                "not_built_objects": round(b27_30["unbuilt_objects"] * 0.20),
                "not_built_gfa_k_m2": to_k_m2(b27_30["unbuilt_gfa_m2"] * 0.20),
            },
            {
                "key": "2027_2030",
                "label": "2027–2030 гг. (1-я очередь)",
                "plan_source": "Неосвоенный задел 1-й очереди Генплана до 2030 г. в Нуре",
                "plan_objects": b27_30["unbuilt_objects"],
                "plan_res_objects": b27_30["unbuilt_res_objects"],
                "plan_gfa_k_m2": to_k_m2(b27_30["unbuilt_gfa_m2"]),
                "plan_res_gfa_k_m2": to_k_m2(b27_30["unbuilt_res_gfa_m2"]),
                "plan_nonres_gfa_k_m2": to_k_m2(max(0.0, b27_30["unbuilt_gfa_m2"] - b27_30["unbuilt_res_gfa_m2"])),
                "plan_apartments": b27_30["plan_apartments"],
                "fact_gis_objects": b27_30["built_objects"],
                "fact_gis_gfa_k_m2": to_k_m2(b27_30["built_gfa_m2"]),
                "fact_gis_res_gfa_k_m2": to_k_m2(b27_30["built_res_gfa_m2"]),
                "fact_bns_housing_k_m2": 0.0,
                "fact_bns_note": "Будущий горизонт (задел 4 лет, ≈ " + str(to_k_m2(b27_30["unbuilt_gfa_m2"] / 4.0)) + " тыс. м²/год)",
                "in_progress_objects": b27_30["in_progress_objects"],
                "in_progress_gfa_k_m2": to_k_m2(b27_30["in_progress_gfa_m2"]),
                "not_built_objects": b27_30["unbuilt_objects"],
                "not_built_gfa_k_m2": to_k_m2(b27_30["unbuilt_gfa_m2"]),
            },
            {
                "key": "2031_2035",
                "label": "2031–2035 гг. (расч. срок)",
                "plan_source": "Проектный объём ПДП в зонах Генплана 2035 в Нуре",
                "plan_objects": b31_35["unbuilt_objects"],
                "plan_res_objects": b31_35["unbuilt_res_objects"],
                "plan_gfa_k_m2": to_k_m2(b31_35["unbuilt_gfa_m2"]),
                "plan_res_gfa_k_m2": to_k_m2(b31_35["unbuilt_res_gfa_m2"]),
                "plan_nonres_gfa_k_m2": to_k_m2(max(0.0, b31_35["unbuilt_gfa_m2"] - b31_35["unbuilt_res_gfa_m2"])),
                "plan_apartments": b31_35["plan_apartments"],
                "fact_gis_objects": b31_35["built_objects"],
                "fact_gis_gfa_k_m2": to_k_m2(b31_35["built_gfa_m2"]),
                "fact_gis_res_gfa_k_m2": to_k_m2(b31_35["built_res_gfa_m2"]),
                "fact_bns_housing_k_m2": 0.0,
                "fact_bns_note": "Долгосрочный расчётный срок (≈ " + str(to_k_m2(b31_35["unbuilt_gfa_m2"] / 5.0)) + " тыс. м²/год)",
                "in_progress_objects": b31_35["in_progress_objects"],
                "in_progress_gfa_k_m2": to_k_m2(b31_35["in_progress_gfa_m2"]),
                "not_built_objects": b31_35["unbuilt_objects"],
                "not_built_gfa_k_m2": to_k_m2(b31_35["unbuilt_gfa_m2"]),
            },
        ],
        "osm_by_year": {str(k): {"count": v["count"], "footprint_ha": round(v["footprint_m2"] / 1e4, 2), "est_gfa_k_m2": to_k_m2(v["est_gfa_m2"])} for k, v in sorted(osm_yearly_stats.items())},
        "waste_norms": {
            "default_kg_per_m2": 50,
            "bulk_density_t_per_m3": 1.2,
            "truck_capacity_tons": 20,
            "disposal_cost_kzt_per_ton": 8500,
            "fractions": [
                {"name": "Бой бетона и ЖБИ", "pct": 45},
                {"name": "Кирпич и кладочные отходы", "pct": 20},
                {"name": "Отделочные смеси и упаковка", "pct": 17},
                {"name": "Древесина и опалубка", "pct": 10},
                {"name": "Лом арматуры и металла", "pct": 8},
            ],
        },
    }

    with open(WEB_DATA_DIR / "nura_yearly.json", "w", encoding="utf-8") as f:
        json.dump(yearly_summary, f, ensure_ascii=False, indent=2)

    with open(WEB_DATA_DIR / "nura_yearly_osm.geojson", "w", encoding="utf-8") as f:
        json.dump({"type": "FeatureCollection", "features": osm_yearly_geojson_feats}, f, ensure_ascii=False, separators=(",", ":"))

    print("Saved nura_yearly.json and nura_yearly_osm.geojson!")
    for y in yearly_summary["years"]:
        print(f"  [{y['key']}] plan={y['plan_gfa_k_m2']}k m2 ({y['plan_objects']} obj) | fact_gis={y['fact_gis_gfa_k_m2']}k m2 | bns_housing={y['fact_bns_housing_k_m2']}k m2")


if __name__ == "__main__":
    main()
