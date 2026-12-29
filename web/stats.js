(() => {
  const fmtInt = (n) => (n == null ? "—" : Math.round(n).toLocaleString("ru-RU"));
  const fmtDec = (n, d = 2) =>
    n == null ? "—" : Number(n).toLocaleString("ru-RU", { minimumFractionDigits: d, maximumFractionDigits: d });

  const SOURCES = {
    puo: {
      title: "ПУО (2021–2024)",
      subtitle: "Проекты с отдельным томом ПУО на ecoportal.kz (каждая группа считается строго по одной базе площади)",
    },
    roos_opz: {
      title: "РООС + ОПЗ (2021–2026)",
      subtitle: "Проекты ЖК без отдельного ПУО: отходы СМР взяты из РООС, площади — из ТЭП в ОПЗ",
    },
  };

  const GROUPS = {
    living: {
      title: "Жилая площадь + отходы",
      areaLabel: "Жилая площадь, м²",
      areaKey: "s_liv",
      cls: "green",
    },
    apts: {
      title: "Общая площадь квартир + отходы",
      areaLabel: "Общая площадь квартир, м²",
      areaKey: "s_apts",
      cls: "",
    },
    total: {
      title: "Общая площадь здания + отходы",
      areaLabel: "Общая площадь здания, м²",
      areaKey: "s_total",
      cls: "amber",
    },
  };

  const BUCKETS = [
    { id: "0", label: "< 1", color: "#ef4444", test: (v) => v < 1 },
    { id: "1", label: "1–5", color: "#f97316", test: (v) => v >= 1 && v < 5 },
    { id: "2", label: "5–15", color: "#f59e0b", test: (v) => v >= 5 && v < 15 },
    { id: "3", label: "15–30", color: "#22c55e", test: (v) => v >= 15 && v < 30 },
    { id: "4", label: "30–60", color: "#10b981", test: (v) => v >= 30 && v < 60 },
    { id: "5", label: "> 60", color: "#38bdf8", test: (v) => v >= 60 },
  ];

  let BUNDLE = null;
  let activeSource = "puo";
  let activeGroup = "living";
  let activeBucket = "ALL";
  let sortCol = "kg";
  let sortDir = "desc";

  async function init() {
    const resp = await fetch("data/puo_stats_bundle.json?v=5");
    BUNDLE = await resp.json();
    bindEvents();
    refreshAll();
  }

  function getSourceList() {
    if (!BUNDLE) return [];
    const list = activeSource === "roos_opz" ? BUNDLE.roos_opz || [] : BUNDLE.puo || [];
    const hideOut = activeSource === "roos_opz" && document.getElementById("tbl-hide-outliers").checked;
    return hideOut ? list.filter((r) => !r.outlier) : list;
  }

  function getGroupRows(groupKey, applyFilters = false) {
    const g = GROUPS[groupKey];
    const q = applyFilters ? document.getElementById("tbl-search").value.trim().toLowerCase() : "";
    const nuraOnly = document.getElementById("tbl-nura").checked;
    const bObj = applyFilters && activeBucket !== "ALL" ? BUCKETS.find((b) => b.id === activeBucket) : null;

    const rows = getSourceList()
      .filter((r) => (r.cw_t || 0) > 0 && (r[g.areaKey] || 0) > 0)
      .map((r) => ({
        ...r,
        area: r[g.areaKey],
        kg: (r.cw_t * 1000) / r[g.areaKey],
      }))
      .filter((r) => (!applyFilters || !nuraOnly || r.nura))
      .filter((r) => (!bObj || bObj.test(r.kg)))
      .filter((r) => {
        if (!q) return true;
        return `${r.name} ${r.init} ${r.file || ""} ${r.id}`.toLowerCase().includes(q);
      });

    rows.sort((a, b) => compareVals(a, b, sortCol, sortDir));
    return rows;
  }

  function calcMedian(vals) {
    if (!vals.length) return 0;
    const s = [...vals].sort((a, b) => a - b);
    const mid = Math.floor(s.length / 2);
    return s.length % 2 ? s[mid] : (s[mid - 1] + s[mid]) / 2;
  }

  function renderHeaderState() {
    const sInfo = SOURCES[activeSource];
    document.getElementById("summary-heading").textContent = `Сводка по 3 раздельным группам расчёта · ${sInfo.title}`;
    document.getElementById("load-status").textContent = sInfo.subtitle;
    document.getElementById("wrap-hide-outliers").style.display = activeSource === "roos_opz" ? "" : "none";
    const outCnt = (BUNDLE.roos_opz || []).filter((r) => r.outlier).length;
    const lblOut = document.getElementById("lbl-hide-outliers");
    if (lblOut) lblOut.textContent = `Без ${outCnt} выбросов (1–5 тыс. т на 1 блок)`;

    document.querySelectorAll("#source-tabs .tab-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.source === activeSource);
    });
    document.querySelectorAll("#group-tabs .tab-btn").forEach((b) => {
      const gk = b.dataset.group;
      const cnt = getGroupRows(gk, false).length;
      b.textContent = `${GROUPS[gk].title} (${cnt})`;
      b.classList.toggle("active", gk === activeGroup);
    });

    const bLabel = activeBucket !== "ALL" ? ` · диапазон ${BUCKETS.find((b) => b.id === activeBucket)?.label} кг/м²` : "";
    document.getElementById("tbl-heading").textContent = `${sInfo.title}: ${GROUPS[activeGroup].title}${bLabel}`;
  }

  function renderCards() {
    const el = document.getElementById("summary-cards");
    const tag = activeSource === "roos_opz" ? "ЖК" : "ПУО";
    el.innerHTML = Object.entries(GROUPS)
      .map(([key, g]) => {
        const rows = getGroupRows(key, false);
        const sumArea = rows.reduce((s, r) => s + r.area, 0);
        const sumCw = rows.reduce((s, r) => s + r.cw_t, 0);
        const weighted = sumArea > 0 ? (sumCw * 1000) / sumArea : 0;
        const med = calcMedian(rows.map((r) => r.kg));
        const activeStyle = key === activeGroup ? "outline: 2px solid var(--accent);" : "";
        return `
          <div class="kpi-card ${g.cls}" data-pick-group="${key}" style="${activeStyle} cursor:pointer;">
            <span class="kpi-label">${g.title} · ${rows.length} ${tag}</span>
            <strong class="kpi-val">${fmtDec(weighted)} кг/м² <small style="font-size:13px;font-weight:500;color:var(--muted)">(Σт / Σм²)</small></strong>
            <span class="kpi-sub">Медиана: <strong>${fmtDec(med)} кг/м²</strong> · Сумма: <strong>${fmtInt(sumArea)} м²</strong> / <strong>${fmtDec(sumCw, 1)} т</strong></span>
          </div>`;
      })
      .join("");

    el.querySelectorAll("[data-pick-group]").forEach((card) => {
      card.addEventListener("click", () => switchGroup(card.dataset.pickGroup, "ALL"));
    });
  }

  function renderCharts() {
    const wrap = document.getElementById("group-charts");
    const nuraOnly = document.getElementById("tbl-nura").checked;
    const tag = activeSource === "roos_opz" ? "ЖК" : "ПУО";

    wrap.innerHTML = Object.entries(GROUPS)
      .map(([key, g]) => {
        const rows = getGroupRows(key, false).filter((r) => !nuraOnly || r.nura);
        const totalN = rows.length || 1;
        const counts = BUCKETS.map((b) => ({
          ...b,
          count: rows.filter((r) => b.test(r.kg)).length,
        }));
        const maxC = Math.max(...counts.map((c) => c.count), 1);
        const isCardActive = key === activeGroup;

        return `
          <div class="card" style="${isCardActive ? "border-color: var(--accent);" : ""}">
            <div class="card-title">${g.title} (${rows.length} ${tag})</div>
            <div class="card-sub">Распределение проектов по удельному выходу (кг/м²)</div>
            <div class="vchart" style="height:195px;">
              ${counts
                .map((c) => {
                  const h = c.count > 0 ? Math.max(8, Math.round((c.count / maxC) * 125)) : 2;
                  const pct = Math.round((c.count / totalN) * 100);
                  const isBarActive = isCardActive && activeBucket === c.id;
                  return `
                    <div class="vcol" data-chart-group="${key}" data-chart-bucket="${c.id}" style="cursor:pointer; ${isBarActive ? "background:rgba(56,189,248,0.12); border-radius:6px;" : ""}" title="${c.label} кг/м²: ${c.count} (${pct}%) — нажмите для фильтра">
                      <div class="vbars" style="height:140px;">
                        <div class="vbar vbar-single" style="width:26px; height:${h}px; background:${c.count ? c.color : "#334155"}; ${isBarActive ? "outline:2px solid #fff;" : ""}">
                          <span class="vbar-num" style="color:${c.count ? "#f8fafc" : "#64748b"}">${c.count}</span>
                        </div>
                      </div>
                      <div class="vcol-lbl">${c.label}</div>
                      <div class="vcol-sub">${pct}%</div>
                    </div>`;
                })
                .join("")}
            </div>
          </div>`;
      })
      .join("");

    wrap.querySelectorAll("[data-chart-group]").forEach((col) => {
      col.addEventListener("click", () => {
        const gKey = col.dataset.chartGroup;
        const bId = col.dataset.chartBucket;
        const nextBucket = activeGroup === gKey && activeBucket === bId ? "ALL" : bId;
        switchGroup(gKey, nextBucket);
      });
    });
  }

  function refreshAll() {
    renderHeaderState();
    renderCards();
    renderCharts();
    renderTable();
  }

  function switchSource(src) {
    activeSource = src;
    activeBucket = "ALL";
    document.getElementById("tbl-bucket").value = "ALL";
    refreshAll();
  }

  function switchGroup(groupKey, bucketId = "ALL") {
    activeGroup = groupKey;
    activeBucket = bucketId;
    document.getElementById("tbl-bucket").value = bucketId;
    refreshAll();
  }

  function bindEvents() {
    document.querySelectorAll("#source-tabs .tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => switchSource(btn.dataset.source));
    });
    document.querySelectorAll("#group-tabs .tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => switchGroup(btn.dataset.group, "ALL"));
    });
    document.getElementById("tbl-bucket").addEventListener("change", (e) => {
      switchGroup(activeGroup, e.target.value);
    });
    document.getElementById("tbl-search").addEventListener("input", renderTable);
    document.getElementById("tbl-nura").addEventListener("change", () => {
      renderCharts();
      renderTable();
    });
    document.getElementById("tbl-hide-outliers").addEventListener("change", () => {
      refreshAll();
    });
    document.getElementById("btn-export-csv").addEventListener("click", exportCSV);
  }

  function compareVals(a, b, col, dir) {
    let va = a[col];
    let vb = b[col];
    if (col === "date") {
      va = toIsoDate(va);
      vb = toIsoDate(vb);
    }
    if (va == null && vb == null) return 0;
    if (va == null) return 1;
    if (vb == null) return -1;
    if (typeof va === "number" && typeof vb === "number") {
      return dir === "asc" ? va - vb : vb - va;
    }
    return dir === "asc" ? String(va).localeCompare(String(vb), "ru") : String(vb).localeCompare(String(va), "ru");
  }

  function toIsoDate(d) {
    const m = String(d || "").match(/(\d{2})\.(\d{2})\.(\d{4})/);
    return m ? `${m[3]}-${m[2]}-${m[1]}` : String(d || "");
  }

  function escapeHtml(s) {
    return String(s || "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }

  function kgBadge(v) {
    if (v == null || v <= 0) return '<span class="badge b-slate">—</span>';
    if (v >= 60) return `<span class="badge b-blue">${fmtDec(v)} кг/м²</span>`;
    if (v >= 20) return `<span class="badge b-green">${fmtDec(v)} кг/м²</span>`;
    if (v >= 5) return `<span class="badge b-amber">${fmtDec(v)} кг/м²</span>`;
    return `<span class="badge b-red">${fmtDec(v)} кг/м²</span>`;
  }

  function renderDocLinks(r) {
    if (activeSource === "roos_opz") {
      return `<div class="file-links">
        <a class="file-chip" href="${escapeHtml(r.roos_url)}" target="_blank" rel="noopener">РООС (PDF)</a>
        <a class="file-chip" href="${escapeHtml(r.opz_url)}" target="_blank" rel="noopener">ОПЗ (ТЭП)</a>
      </div>`;
    }
    return `<a class="file-chip" href="${escapeHtml(r.url)}" target="_blank" rel="noopener" title="${escapeHtml(r.file)}">${escapeHtml(r.file)}</a>`;
  }

  function renderTable() {
    const g = GROUPS[activeGroup];
    const rows = getGroupRows(activeGroup, true);
    const sumArea = rows.reduce((s, r) => s + r.area, 0);
    const sumCw = rows.reduce((s, r) => s + r.cw_t, 0);
    const weighted = sumArea > 0 ? (sumCw * 1000) / sumArea : 0;

    document.getElementById("table-wrap").innerHTML = `
      <table class="data-table">
        <thead>
          <tr>
            <th data-col="date">Дата</th>
            <th data-col="name">Проект / ЖК</th>
            <th data-col="init">Застройщик</th>
            <th data-col="area" class="num">${g.areaLabel}</th>
            <th data-col="cw_t" class="num">Отходы СМР, т</th>
            <th data-col="kg" class="num">Выход, кг/м²</th>
            <th>Документы</th>
          </tr>
        </thead>
        <tbody>
          <tr style="background:rgba(56,189,248,0.08); font-weight:700;">
            <td>ИТОГО (${rows.length})</td>
            <td>Суммарно по выборке</td>
            <td>—</td>
            <td class="num">${fmtInt(sumArea)}</td>
            <td class="num">${fmtDec(sumCw, 1)}</td>
            <td class="num">${kgBadge(weighted)}</td>
            <td style="color:#94a3b8;font-size:11px;">Σ отходы / Σ площадь</td>
          </tr>
          ${rows
            .map((r) => {
              const nuraTag = r.nura ? '<span class="badge b-blue" style="margin-right:4px">Нура</span>' : "";
              const outTag = r.outlier ? '<span class="badge b-red" style="margin-right:4px" title="Круглая оценка 2–5 тыс. т на 1 блок">выброс</span>' : "";
              return `
              <tr>
                <td style="white-space:nowrap">${escapeHtml(r.date)}</td>
                <td style="min-width:280px">${nuraTag}${outTag}${escapeHtml(r.name)}</td>
                <td style="min-width:170px; color:#cbd5e1">${escapeHtml(r.init)}</td>
                <td class="num">${fmtInt(r.area)}</td>
                <td class="num">${fmtDec(r.cw_t, 2)}</td>
                <td class="num">${kgBadge(r.kg)}</td>
                <td>${renderDocLinks(r)}</td>
              </tr>`;
            })
            .join("")}
        </tbody>
      </table>`;

    document.querySelectorAll("#table-wrap th[data-col]").forEach((th) => {
      th.addEventListener("click", () => {
        const col = th.dataset.col;
        if (sortCol === col) sortDir = sortDir === "desc" ? "asc" : "desc";
        else {
          sortCol = col;
          sortDir = "desc";
        }
        renderTable();
      });
    });
  }

  function exportCSV() {
    const g = GROUPS[activeGroup];
    const rows = getGroupRows(activeGroup, true);
    const esc = (v) => `"${String(v ?? "").replace(/"/g, '""')}"`;
    let csv = `\ufeffДата,Проект,Застройщик,Нура,${g.areaLabel},Отходы_СМР_т,Выход_кг_м2,Ссылка_1,Ссылка_2\n`;
    for (const r of rows) {
      const u1 = activeSource === "roos_opz" ? r.roos_url : r.url;
      const u2 = activeSource === "roos_opz" ? r.opz_url : "";
      csv += [r.date, r.name, r.init, r.nura ? "Да" : "Нет", r.area.toFixed(2), r.cw_t.toFixed(3), r.kg.toFixed(2), u1, u2]
        .map(esc)
        .join(",") + "\n";
    }
    const blob = new Blob([csv], { type: "text/csv;charset=utf-8;" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `${activeSource}_${activeGroup}_waste.csv`;
    a.click();
  }

  init().catch((err) => {
    document.getElementById("load-status").textContent = "Ошибка загрузки: " + err.message;
  });
})();
