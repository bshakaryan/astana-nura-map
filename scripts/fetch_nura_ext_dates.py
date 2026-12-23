#!/usr/bin/env python3
"""
Fetch external and auxiliary construction timeline sources for Nura district:
1. developers.kz/market/astana-nura (official Kazreestr/MIO shared-construction start & end dates)
2. krisha.kz/complex/search/astana-nura/ (commissioned & under-construction complex deadlines)
3. gis.esaulet.kz Hosted/Модели_2019_2020/FeatureServer/1 (2019-2020 sector completion years)
"""

import json
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
import requests
from shapely.geometry import shape
from shapely.ops import unary_union

BASE_DIR = Path(__file__).resolve().parent.parent
NURA_RAW_DIR = BASE_DIR / "data" / "nura_raw"
NURA_RAW_DIR.mkdir(parents=True, exist_ok=True)

HEADERS = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AstanaNuraResearch/1.0"}

MONTHS_RU = {
    "января": "01", "февраля": "02", "марта": "03", "апреля": "04",
    "мая": "05", "июня": "06", "июля": "07", "августа": "08",
    "сентября": "09", "октября": "10", "ноября": "11", "декабря": "12",
    "январь": "01", "февраль": "02", "март": "03", "апрель": "04",
    "май": "05", "июнь": "06", "июль": "07", "август": "08",
    "сентябрь": "09", "октябрь": "10", "ноябрь": "11", "декабрь": "12",
}


def parse_ru_date(text: str) -> str | None:
    if not text:
        return None
    m = re.search(r"\b(\d{2}\.\d{2}\.\d{4})\b", text)
    if m:
        return m.group(1)
    m = re.search(r"\b(\d{1,2})\s+([а-яё]+)\s+(\d{4})\b", text.lower())
    if m and m.group(2) in MONTHS_RU:
        return f"{int(m.group(1)):02d}.{MONTHS_RU[m.group(2)]}.{m.group(3)}"
    m = re.search(r"\b([а-яё]+)\s+(\d{4})\b", text.lower())
    if m and m.group(1) in MONTHS_RU:
        return f"{MONTHS_RU[m.group(1)]}.{m.group(2)}"
    return None


def fetch_developers_kz() -> list[dict]:
    out_file = NURA_RAW_DIR / "nura_developers_kz.json"
    if out_file.exists() and out_file.stat().st_size > 100:
        print("[skip] nura_developers_kz.json already exists")
        return json.loads(out_file.read_text(encoding="utf-8"))

    r = requests.get("https://developers.kz/market/astana-nura", headers=HEADERS, timeout=20)
    r.raise_for_status()
    slugs = list(dict.fromkeys(re.findall(r'data-district="Нура"[^>]*><td><a href="([^"]+)"', r.text)))
    print(f"[fetch] developers.kz Nura complexes: {len(slugs)}")

    def fetch_one(slug: str) -> dict | None:
        try:
            resp = requests.get("https://developers.kz" + slug, headers=HEADERS, timeout=20)
            if resp.status_code != 200:
                return None
            html = resp.text
            txt = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))

            m_title = re.search(r"<h1[^>]*>(.*?)</h1>", html, re.S)
            title = re.sub(r"<[^>]+>", "", m_title.group(1)).strip() if m_title else slug

            m_lat = re.search(r'"latitude"\s*:\s*"?([0-9.]+)"?', html)
            m_lon = re.search(r'"longitude"\s*:\s*"?([0-9.]+)"?', html)
            if not (m_lat and m_lon):
                return None
            lat, lon = float(m_lat.group(1)), float(m_lon.group(1))

            start_date = None
            m_st = re.search(r"Старт продаж по реестру\s*[—–-]\s*(\d{2}\.\d{2}\.\d{4}|\d{1,2}\s+[а-яё]+\s+\d{4}|[а-яё]+\s+\d{4})", txt, re.I)
            if m_st:
                start_date = parse_ru_date(m_st.group(1))

            end_date = None
            m_en = re.search(r"Плановый срок ввода(?: по реестру)?\s*[—–-]\s*(\d{2}\.\d{2}\.\d{4}|\d{1,2}\s+[а-яё]+\s+\d{4}|[а-яё]+\s+\d{4})", txt, re.I)
            if m_en:
                end_date = parse_ru_date(m_en.group(1))

            if not (start_date or end_date):
                return None
            return {
                "slug": slug,
                "name": title,
                "lat": lat,
                "lon": lon,
                "start_date": start_date,
                "end_date": end_date,
            }
        except Exception:
            return None

    items = []
    with ThreadPoolExecutor(max_workers=6) as ex:
        futs = [ex.submit(fetch_one, s) for s in slugs]
        for fut in as_completed(futs):
            res = fut.result()
            if res:
                items.append(res)

    out_file.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"  saved nura_developers_kz.json: {len(items)} items")
    return items


def parse_krisha_deadline(raw: str) -> str | None:
    if not raw:
        return None
    s = re.sub(r"\s+", " ", raw).strip()
    # Exact date
    m = re.search(r"\b(\d{2}\.\d{2}\.\d{4})\b", s)
    if m:
        return m.group(1)
    # Month + year -> MM.YYYY
    for mo, mm in MONTHS_RU.items():
        m_mo = re.search(rf"\b{mo}\s+(\d{{4}})\b", s.lower())
        if m_mo:
            return f"{mm}.{m_mo.group(1)}"
    # Quarter + year -> last month of quarter MM.YYYY (and keep quarter hint or just MM.YYYY / I кв. 2026)
    q_map = {"i": "03", "1": "03", "ii": "06", "2": "06", "iii": "09", "3": "09", "iv": "12", "4": "12"}
    matches_q = re.findall(r"\b(IV|III|II|I|[1-4])\s*квартал\s*(\d{4})", s, re.I)
    if matches_q:
        # Take the latest completion quarter if multiple queues listed
        best = max(matches_q, key=lambda x: (int(x[1]), int(q_map.get(x[0].lower(), "12"))))
        q_roman = best[0].upper()
        return f"{q_roman} кв. {best[1]} г."
    # Year only
    years = [int(y) for y in re.findall(r"\b(20\d{2})\b", s)]
    if years:
        return f"{max(years)} г."
    return None


def fetch_krisha_kz() -> list[dict]:
    out_file = NURA_RAW_DIR / "nura_krisha_kz.json"
    if out_file.exists() and out_file.stat().st_size > 100:
        print("[skip] nura_krisha_kz.json already exists")
        return json.loads(out_file.read_text(encoding="utf-8"))

    first = requests.get("https://krisha.kz/complex/search/astana-nura/", headers=HEADERS, timeout=20)
    first.raise_for_status()
    max_page = max((int(p) for p in re.findall(r"page=(\d+)", first.text)), default=1)
    slugs = set(re.findall(r"/complex/show/astana/[a-zA-Z0-9_-]+/", first.text))

    def fetch_search_page(p: int) -> list[str]:
        r = requests.get(f"https://krisha.kz/complex/search/astana-nura/?page={p}", headers=HEADERS, timeout=20)
        return re.findall(r"/complex/show/astana/[a-zA-Z0-9_-]+/", r.text)

    if max_page > 1:
        with ThreadPoolExecutor(max_workers=5) as ex:
            for res in ex.map(fetch_search_page, range(2, max_page + 1)):
                slugs.update(res)

    slug_list = sorted(slugs)
    print(f"[fetch] krisha.kz Nura complex URLs across {max_page} pages: {len(slug_list)}")

    def fetch_complex(slug: str) -> dict | None:
        try:
            r = requests.get("https://krisha.kz" + slug, headers=HEADERS, timeout=20)
            if r.status_code != 200:
                return None
            html = r.text
            # Verify it is in Nura district (or inside Nura bbox)
            m_lat = re.search(r'"lat"\s*:\s*([0-9.]+)\s*,\s*"lon"\s*:\s*([0-9.]+)', html)
            if not m_lat:
                return None
            lat, lon = float(m_lat.group(1)), float(m_lat.group(2))

            m_title = re.search(r"<h1[^>]*>(.*?)</h1>", html, re.S)
            title = re.sub(r"<[^>]+>", "", m_title.group(1)).strip() if m_title else slug

            txt = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))
            deadline_raw = None
            m_dl = re.search(r"Срок сдачи\s+(.{3,160}?)(?:Расположение|Застройщик|Класс жилья|$)", txt)
            if m_dl:
                deadline_raw = m_dl.group(1).strip()
            end_date = parse_krisha_deadline(deadline_raw) if deadline_raw else None

            year_built = None
            m_yb = re.search(r"Год постройки\s+(\d{4})", txt)
            if m_yb:
                year_built = f"{m_yb.group(1)} г."

            is_nura = ("Нура р-н" in txt) or ("район Нура" in txt)
            if not (end_date or year_built):
                return None
            return {
                "slug": slug,
                "name": title,
                "lat": lat,
                "lon": lon,
                "is_nura": is_nura,
                "end_date": end_date or year_built,
                "raw": deadline_raw,
            }
        except Exception:
            return None

    items = []
    with ThreadPoolExecutor(max_workers=6) as ex:
        futs = [ex.submit(fetch_complex, s) for s in slug_list]
        for fut in as_completed(futs):
            res = fut.result()
            if res:
                items.append(res)

    out_file.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"  saved nura_krisha_kz.json: {len(items)} items")
    return items


def fetch_esaulet_models2020():
    out_file = NURA_RAW_DIR / "nura_esaulet_models2020.geojson"
    if out_file.exists() and out_file.stat().st_size > 100:
        print("[skip] nura_esaulet_models2020.geojson already exists")
        return
    with open(BASE_DIR / "web" / "data" / "nura_boundary.geojson", "r", encoding="utf-8") as f:
        nb = json.load(f)
    nura_geom = unary_union([shape(ft["geometry"]) for ft in nb["features"]])
    minx, miny, maxx, maxy = nura_geom.bounds
    r = requests.get(
        "https://gis.esaulet.kz/server/rest/services/Hosted/Модели_2019_2020/FeatureServer/1/query",
        params={
            "geometry": f"{minx},{miny},{maxx},{maxy}",
            "geometryType": "esriGeometryEnvelope",
            "inSR": "4326",
            "spatialRel": "esriSpatialRelIntersects",
            "outFields": "fid,name,status,god",
            "outSR": "4326",
            "f": "geojson",
        },
        headers=HEADERS,
        timeout=30,
    )
    r.raise_for_status()
    gj = r.json()
    kept = [ft for ft in gj.get("features", []) if shape(ft["geometry"]).intersects(nura_geom)]
    out_file.write_text(json.dumps({"type": "FeatureCollection", "features": kept}, ensure_ascii=False), encoding="utf-8")
    print(f"  saved nura_esaulet_models2020.geojson: {len(kept)} sectors")


if __name__ == "__main__":
    fetch_developers_kz()
    fetch_krisha_kz()
    fetch_esaulet_models2020()
