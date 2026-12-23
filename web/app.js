/* Район Нура · ПДП, Красные линии и Здания (gis.esaulet.kz page_15) */

const state = {
  catFilter: "ALL",
  floorsFilter: "ALL",
  showFloorLabels: true,
  filteredPdp: [],
  filteredBuildings: [],
  data: {
    summary: null,
    boundary: null,
    pdp: null,
    buildings: null,
    redLines: null,
  },
  layers: {},
};

const map = L.map("map", {
  center: [51.124, 71.388],
  zoom: 15,
  preferCanvas: true,
});

// Single shared Canvas renderer so PDP and Existing Buildings never block each other's clicks
const vectorCanvas = L.canvas({ padding: 0.4 });
map.createPane("redPane").style.zIndex = 430;
map.getPane("redPane").style.pointerEvents = "none";
map.createPane("boundPane").style.zIndex = 440;
map.getPane("boundPane").style.pointerEvents = "none";
const redCanvas = L.canvas({ padding: 0.4, pane: "redPane" });

const BASEMAPS = {
  osm_clean: L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    attribution: "&copy; OpenStreetMap",
    className: "osm-clean-tiles",
    maxZoom: 19,
  }),
  dark: L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    attribution: "&copy; OpenStreetMap",
    className: "dark-basemap-tiles",
    maxZoom: 19,
  }),
  satellite: L.tileLayer("https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}", {
    attribution: "&copy; Esri",
    maxZoom: 19,
  }),
};

let currentBasemap = BASEMAPS.osm_clean.addTo(map);
const fmtNum = (v) => Number(v || 0).toLocaleString("ru-RU");

// Dedicated crisp Retina Canvas inside labelPane (zIndex 450: above buildings/red lines, below popupPane 700)
const labelPane = map.createPane("labelPane");
labelPane.style.zIndex = 450;
labelPane.style.pointerEvents = "none";
const labelCanvas = document.createElement("canvas");
labelCanvas.style.cssText = "position:absolute;top:0;left:0;pointer-events:none;";
labelPane.appendChild(labelCanvas);

function showLoading(msg) {
  document.getElementById("loading-text").textContent = msg;
  document.getElementById("loading-overlay").classList.remove("hidden");
}
function hideLoading() {
  document.getElementById("loading-overlay").classList.add("hidden");
}

async function fetchJson(url) {
  const res = await fetch(url);
  if (!res.ok) throw new Error(`HTTP ${res.status}: ${url}`);
  return res.json();
}

function matchesFilters(p) {
  if (state.catFilter !== "ALL" && p.cat !== state.catFilter) return false;
  if (state.floorsFilter !== "ALL") {
    const fl = p.floors;
    if (state.floorsFilter === "none") return fl == null;
    if (fl == null) return false;
    if (state.floorsFilter === "1-3") return fl >= 1 && fl <= 3;
    if (state.floorsFilter === "4-9") return fl >= 4 && fl <= 9;
    if (state.floorsFilter === "10-17") return fl >= 10 && fl <= 17;
    if (state.floorsFilter === "18+") return fl >= 18;
  }
  return true;
}

function drawFloorLabels() {
  const size = map.getSize();
  const topLeft = map.containerPointToLayerPoint([0, 0]);
  L.DomUtil.setPosition(labelCanvas, topLeft);

  const dpr = window.devicePixelRatio || 1;
  if (labelCanvas.width !== size.x * dpr || labelCanvas.height !== size.y * dpr) {
    labelCanvas.width = size.x * dpr;
    labelCanvas.height = size.y * dpr;
    labelCanvas.style.width = `${size.x}px`;
    labelCanvas.style.height = `${size.y}px`;
  }

  const ctx = labelCanvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, size.x, size.y);

  const zoom = map.getZoom();
  const hintEl = document.getElementById("zoom-hint");

  if (!state.showFloorLabels) {
    hintEl.classList.add("hidden");
    return;
  }

  if (zoom < 17) {
    hintEl.classList.remove("hidden");
    return;
  }
  hintEl.classList.add("hidden");

  const showPdp = document.getElementById("layer-pdp").checked;
  const showBld = document.getElementById("layer-buildings").checked;
  if (!showPdp && !showBld) return;

  const bounds = map.getBounds();
  const minLat = bounds.getSouth();
  const maxLat = bounds.getNorth();
  const minLon = bounds.getWest();
  const maxLon = bounds.getEast();
  const minArea = 0;

  const candidates = [];
  if (showBld) {
    for (const ft of state.filteredBuildings) {
      const p = ft.properties;
      if (p.floors == null || !p.lbl || p.fp_m2 < minArea) continue;
      const [lon, lat] = p.lbl;
      if (lat >= minLat && lat <= maxLat && lon >= minLon && lon <= maxLon) {
        candidates.push({ lat, lon, text: `${p.floors} эт.`, area: p.fp_m2, color: "#052e16", border: "#4ade80" });
      }
    }
  }
  if (showPdp) {
    for (const ft of state.filteredPdp) {
      const p = ft.properties;
      if (p.floors == null || !p.lbl || p.fp_m2 < minArea) continue;
      const [lon, lat] = p.lbl;
      if (lat >= minLat && lat <= maxLat && lon >= minLon && lon <= maxLon) {
        candidates.push({ lat, lon, text: `${p.floors} эт.`, area: p.fp_m2, color: "#082f49", border: "#38bdf8" });
      }
    }
  }

  // Prefer larger buildings first so labels stay clean and legible
  candidates.sort((a, b) => b.area - a.area);

  ctx.font = zoom >= 16 ? "600 11px -apple-system, BlinkMacSystemFont, sans-serif" : "600 10px -apple-system, BlinkMacSystemFont, sans-serif";
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  const isDarkMap = document.getElementById("basemap-select")?.value === "dark";

  const placed = [];
  const padX = 2;

  for (const item of candidates) {
    const pt = map.latLngToContainerPoint([item.lat, item.lon]);
    const w = ctx.measureText(item.text).width + padX * 2;
    const h = 13;
    const x1 = pt.x - w / 2;
    const y1 = pt.y - h / 2;
    const x2 = x1 + w;
    const y2 = y1 + h;

    // Simple collision check
    let collides = false;
    for (let i = 0; i < placed.length; i++) {
      const b = placed[i];
      if (x1 < b[2] + 2 && x2 > b[0] - 2 && y1 < b[3] + 2 && y2 > b[1] - 2) {
        collides = true;
        break;
      }
    }
    if (collides) continue;
    placed.push([x1, y1, x2, y2]);

    // Clean architectural text with white halo (no pill box)
    ctx.lineJoin = "round";
    ctx.lineWidth = 3;
    ctx.strokeStyle = isDarkMap ? "rgba(15, 23, 42, 0.9)" : "rgba(255, 255, 255, 0.92)";
    ctx.strokeText(item.text, pt.x, pt.y);

    ctx.fillStyle = isDarkMap ? "#f8fafc" : "#111827";
    ctx.fillText(item.text, pt.x, pt.y);

    if (placed.length >= 800) break;
  }
}

function highlightFeature(feat) {
  if (state.layers.highlight) {
    map.removeLayer(state.layers.highlight);
    state.layers.highlight = null;
  }
  if (!feat) return;
  state.layers.highlight = L.geoJSON(feat, {
    pane: "boundPane",
    interactive: false,
    style: {
      color: "#00e5ff",
      weight: 2.5,
      fillColor: "#00e5ff",
      fillOpacity: 0.10,
    },
  }).addTo(map);
}

function formatTimelineCell(rawVal, src, sdanNote, isEnd) {
  if (!rawVal) {
    return sdanNote ? `Сдан<div class="arcgis-popup-sub">${sdanNote}</div>` : (isEnd ? "Не указан" : "Не указано");
  }
  const srcMap = {
    "пост. на стр.": "пост. на строительство",
    "пост. отвода": "пост. об отводе",
    "срок отвода": "срок отвода",
    "утв. ПДП": "утверждение ПДП",
    "этап ГП": "этап Генплана",
  };
  const srcText = srcMap[src] || src || "";
  const exactMatch = rawVal.match(/^(\d{2}\.\d{2}\.(\d{4}))$/);
  const quarterMatch = rawVal.match(/^([IVX]+\s*кв\.\s*(\d{4})\s*г\.)$/i);

  let mainText = rawVal;
  let subText = srcText;

  if (exactMatch) {
    mainText = `${exactMatch[2]} г.`;
    const datePhrase = isEnd ? `до ${exactMatch[1]}` : `от ${exactMatch[1]}`;
    subText = sdanNote
      ? `сдан (${sdanNote})`
      : (srcText ? `${srcText} (${datePhrase})` : exactMatch[1]);
  } else if (quarterMatch) {
    mainText = `${quarterMatch[2]} г.`;
    subText = srcText ? `${srcText} (${quarterMatch[1]})` : quarterMatch[1];
  } else if (sdanNote) {
    subText = `сдан (${sdanNote})`;
  }

  return `${mainText}${subText ? `<div class="arcgis-popup-sub">${subText}</div>` : ""}`;
}

function showBuildingPopup(kind, feat, latlng) {
  const p = feat.properties;
  const isPdp = kind === "pdp";
  const titleText = isPdp ? "Здания (ПДП):" : (kind === "redline" ? "Красные линии:" : "Здания и сооружения:");

  let gridHtml = "";
  if (kind === "redline") {
    gridHtml = `
      <div class="arcgis-popup-lbl">Тип линии</div>
      <div class="arcgis-popup-val">${p.kind === "existing" ? "Существующая" : "Проектируемая"}</div>
      <div class="arcgis-popup-lbl">Длина участка</div>
      <div class="arcgis-popup-val">${fmtNum(p.len_m)} м</div>
    `;
  } else {
    const flDisplay = p.floors != null ? p.floors : "Не указана";
    const volDisplay = p.vol_m3 != null
      ? `${fmtNum(p.vol_m3)} м³<div class="arcgis-popup-sub">H ≈ ${p.h_m} м · ${p.vol_rule}</div>`
      : "Не указан";
    const startDisplay = formatTimelineCell(p.c_start, p.c_start_src, null, false);
    const endDisplay = formatTimelineCell(p.c_end, p.c_end_src, p.c_sdan, true);
    const docRow = p.c_doc
      ? `<div class="arcgis-popup-lbl">Документ</div><div class="arcgis-popup-val">${p.c_doc}</div>`
      : "";
    gridHtml = `
      <div class="arcgis-popup-lbl">Функциональное назначение</div>
      <div class="arcgis-popup-val">${p.func}</div>
      <div class="arcgis-popup-lbl">Этажность</div>
      <div class="arcgis-popup-val">${flDisplay}</div>
      <div class="arcgis-popup-lbl">Объём здания</div>
      <div class="arcgis-popup-val">${volDisplay}</div>
      <div class="arcgis-popup-lbl">Начало стройки</div>
      <div class="arcgis-popup-val">${startDisplay}</div>
      <div class="arcgis-popup-lbl">Конец стройки</div>
      <div class="arcgis-popup-val">${endDisplay}</div>
      ${docRow}
    `;
  }

  const container = document.createElement("div");
  container.innerHTML = `
    <div class="arcgis-popup-bar"></div>
    <div class="arcgis-popup-body">
      <div class="arcgis-popup-title">${titleText}</div>
      <div class="arcgis-popup-grid">${gridHtml}</div>
      <div class="arcgis-popup-footer">
        <button type="button" class="arcgis-zoom-link">Приблизить к</button>
        ${kind === "redline" ? "" : '<button type="button" class="arcgis-zoom-link arcgis-sprk-link">Таблица СП РК</button>'}
      </div>
    </div>
  `;

  container.querySelector(".arcgis-zoom-link").addEventListener("click", () => {
    const bounds = L.geoJSON(feat).getBounds();
    map.fitBounds(bounds, { maxZoom: 18, padding: [50, 50] });
  });
  container.querySelector(".arcgis-sprk-link")?.addEventListener("click", openSprkModal);

  highlightFeature(feat);
  L.popup({ closeButton: true, offset: [0, -4] })
    .setLatLng(latlng)
    .setContent(container)
    .openOn(map);
}

map.on("popupclose", () => highlightFeature(null));

function renderFilteredLayers() {
  if (state.layers.pdp) map.removeLayer(state.layers.pdp);
  state.filteredPdp = [];
  let pdpGfa = 0;
  const catCounts = {};

  for (const ft of state.data.pdp.features) {
    if (matchesFilters(ft.properties)) {
      state.filteredPdp.push(ft);
      pdpGfa += ft.properties.gfa_m2 || 0;
      const c = ft.properties.cat;
      catCounts[c] = (catCounts[c] || 0) + 1;
    }
  }

  state.layers.pdp = L.geoJSON(
    { type: "FeatureCollection", features: state.filteredPdp },
    {
      renderer: vectorCanvas,
      style: {
        color: "#2563eb",
        weight: 1.0,
        fillColor: "#93c5fd",
        fillOpacity: 0.28,
      },
      onEachFeature: (feat, l) => l.on("click", (e) => showBuildingPopup("pdp", feat, e.latlng)),
    }
  );
  if (document.getElementById("layer-pdp").checked) state.layers.pdp.addTo(map);

  if (state.layers.buildings) map.removeLayer(state.layers.buildings);
  state.filteredBuildings = [];
  let bldGfa = 0;

  for (const ft of state.data.buildings.features) {
    if (matchesFilters(ft.properties)) {
      state.filteredBuildings.push(ft);
      bldGfa += ft.properties.gfa_m2 || 0;
    }
  }

  state.layers.buildings = L.geoJSON(
    { type: "FeatureCollection", features: state.filteredBuildings },
    {
      renderer: vectorCanvas,
      style: {
        color: "#65a30d",
        weight: 0.9,
        fillColor: "#bef264",
        fillOpacity: 0.28,
      },
      onEachFeature: (feat, l) => l.on("click", (e) => showBuildingPopup("building", feat, e.latlng)),
    }
  );
  if (document.getElementById("layer-buildings").checked) state.layers.buildings.addTo(map);

  // Update KPIs & breakdown
  document.getElementById("kpi-pdp-cnt").textContent = fmtNum(state.filteredPdp.length);
  document.getElementById("kpi-pdp-gfa").textContent = `${fmtNum(Math.round(pdpGfa / 1000))} тыс. м²`;
  document.getElementById("kpi-bld-cnt").textContent = fmtNum(state.filteredBuildings.length);
  document.getElementById("kpi-bld-gfa").textContent = `${fmtNum(Math.round(bldGfa / 1000))} тыс. м²`;

  const breakdownEl = document.getElementById("cat-breakdown");
  const sortedCats = Object.entries(catCounts).sort((a, b) => b[1] - a[1]);
  breakdownEl.innerHTML = sortedCats.length
    ? sortedCats.map(([c, cnt]) => `<div class="cat-row"><span>${c}</span><strong>${fmtNum(cnt)} (ПДП)</strong></div>`).join("")
    : `<div class="cat-row"><span>Нет объектов ПДП по фильтру</span><strong>0</strong></div>`;

  drawFloorLabels();
}

function renderRedLines() {
  if (state.layers.redLines) map.removeLayer(state.layers.redLines);
  state.layers.redLines = L.geoJSON(state.data.redLines, {
    pane: "redPane",
    renderer: redCanvas,
    interactive: false,
    style: (f) => ({
      color: "#dc2626",
      weight: f.properties.kind === "existing" ? 1.4 : 1.2,
      dashArray: f.properties.kind === "planned" ? "5 4" : null,
      opacity: 0.9,
    }),
  });
  if (document.getElementById("layer-redlines").checked) state.layers.redLines.addTo(map);
}

function initSearch() {
  const input = document.getElementById("search-input");
  const resEl = document.getElementById("search-results");
  input.addEventListener("input", () => {
    const q = input.value.trim().toLowerCase();
    if (q.length < 2) { resEl.classList.add("hidden"); return; }

    const hits = [];
    for (const f of state.data.buildings.features) {
      const p = f.properties;
      if (`${p.name} ${p.func} ${p.addr}`.toLowerCase().includes(q)) {
        hits.push({ kind: "building", feat: f, title: p.name || p.func, sub: `Здание · ${p.floors_label} · ${p.addr || p.func}` });
        if (hits.length >= 10) break;
      }
    }
    for (const f of state.data.pdp.features) {
      const p = f.properties;
      if (`${p.func} ${p.cat}`.toLowerCase().includes(q)) {
        hits.push({ kind: "pdp", feat: f, title: p.func, sub: `ПДП · ${p.floors_label} · ${fmtNum(p.fp_m2)} м²` });
        if (hits.length >= 20) break;
      }
    }

    resEl.innerHTML = hits.length ? "" : `<div class="search-item">Ничего не найдено</div>`;
    for (const h of hits) {
      const div = document.createElement("div");
      div.className = "search-item";
      div.innerHTML = `<strong>${h.title}</strong><br><span style="color:#94a3b8">${h.sub}</span>`;
      div.addEventListener("click", () => {
        const bounds = L.geoJSON(h.feat).getBounds();
        map.fitBounds(bounds, { maxZoom: 17, padding: [40, 40] });
        showBuildingPopup(h.kind, h.feat, bounds.getCenter());
      });
      resEl.appendChild(div);
    }
    resEl.classList.remove("hidden");
  });

  document.getElementById("search-clear").addEventListener("click", () => {
    input.value = "";
    resEl.classList.add("hidden");
  });
}

function openSprkModal() {
  document.getElementById("sprk-modal")?.classList.remove("hidden");
}

function closeSprkModal() {
  document.getElementById("sprk-modal")?.classList.add("hidden");
}

function initUI() {
  const catSel = document.getElementById("filter-cat");
  const cats = Object.keys(state.data.summary.pdp_by_cat || {});
  for (const c of cats) {
    const opt = document.createElement("option");
    opt.value = c;
    opt.textContent = c;
    catSel.appendChild(opt);
  }

  catSel.addEventListener("change", (e) => {
    state.catFilter = e.target.value;
    renderFilteredLayers();
  });

  document.getElementById("filter-floors").addEventListener("change", (e) => {
    state.floorsFilter = e.target.value;
    renderFilteredLayers();
  });

  document.getElementById("layer-pdp").addEventListener("change", (e) => {
    if (e.target.checked) state.layers.pdp?.addTo(map);
    else if (state.layers.pdp) map.removeLayer(state.layers.pdp);
    drawFloorLabels();
  });
  document.getElementById("layer-buildings").addEventListener("change", (e) => {
    if (e.target.checked) state.layers.buildings?.addTo(map);
    else if (state.layers.buildings) map.removeLayer(state.layers.buildings);
    drawFloorLabels();
  });
  document.getElementById("layer-redlines").addEventListener("change", (e) => {
    if (e.target.checked) state.layers.redLines?.addTo(map);
    else if (state.layers.redLines) map.removeLayer(state.layers.redLines);
  });
  document.getElementById("layer-floorlabels").addEventListener("change", (e) => {
    state.showFloorLabels = e.target.checked;
    drawFloorLabels();
  });
  document.getElementById("btn-fit-nura").addEventListener("click", () => {
    if (state.data.boundary) {
      map.fitBounds(L.geoJSON(state.data.boundary).getBounds(), { padding: [24, 24] });
    }
  });

  document.getElementById("basemap-select").addEventListener("change", (e) => {
    map.removeLayer(currentBasemap);
    currentBasemap = BASEMAPS[e.target.value].addTo(map);
    currentBasemap.bringToBack();
    drawFloorLabels();
  });

  map.on("move zoom resize", drawFloorLabels);

  const sprkModal = document.getElementById("sprk-modal");
  document.getElementById("btn-sprk-modal")?.addEventListener("click", openSprkModal);
  document.getElementById("btn-sprk-close")?.addEventListener("click", closeSprkModal);
  sprkModal?.addEventListener("click", (e) => {
    if (e.target === sprkModal) closeSprkModal();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !sprkModal?.classList.contains("hidden")) closeSprkModal();
  });

  initSearch();
}

async function boot() {
  try {
    showLoading("Загрузка ПДП, красных линий и зданий района Нура...");
    const [summary, boundary, pdp, buildings, redLines] = await Promise.all([
      fetchJson("data/nura_summary.json?v=4"),
      fetchJson("data/nura_boundary.geojson?v=4"),
      fetchJson("data/nura_pdp.geojson?v=4"),
      fetchJson("data/nura_buildings.geojson?v=4"),
      fetchJson("data/nura_red_lines.geojson?v=4"),
    ]);

    state.data.summary = summary;
    state.data.boundary = boundary;
    state.data.pdp = pdp;
    state.data.buildings = buildings;
    state.data.redLines = redLines;

    const totalRedKm = ((summary.red_lines_km.existing || 0) + (summary.red_lines_km.planned || 0)).toFixed(1);
    document.getElementById("top-stats").textContent =
      `ПДП: ${fmtNum(summary.pdp_count)} об. · Здания: ${fmtNum(summary.buildings_count)} · Красные линии: ${totalRedKm} км`;

    L.geoJSON(boundary, {
      pane: "boundPane",
      interactive: false,
      style: { color: "#0f172a", weight: 2.2, dashArray: "6 4", fillOpacity: 0 },
    }).addTo(map);

    initUI();
    renderFilteredLayers();
    renderRedLines();
    hideLoading();
  } catch (err) {
    console.error(err);
    document.getElementById("loading-text").textContent = `Ошибка загрузки: ${err.message}`;
  }
}

boot();
