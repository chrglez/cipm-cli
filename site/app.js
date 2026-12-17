(() => {
  const PAGE_SIZE = 25;
  const CAT_LABELS = {
    new_medicine: "Nuevo medicamento",
    new_indication: "Nueva indicación",
    offer_alteration: "Alteración oferta",
    allegations: "Alegaciones",
    unknown: "Otra",
  };

  let DATA = null;
  let filtered = [];
  let currentPage = 1;
  let chartsInitialized = false;

  const $ = (id) => document.getElementById(id);

  function esc(str) {
    if (str == null) return "";
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function fmtEur(val) {
    if (val == null) return "—";
    return Number(val).toLocaleString("es-ES", {
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    }) + " €";
  }

  function fmtPct(val) {
    if (val == null) return "—";
    return (Number(val) * 100).toFixed(1).replace(".", ",") + " %";
  }

  function decisionBadge(dec) {
    return dec === "accepted"
      ? `<span class="badge badge-accepted">Aceptado</span>`
      : `<span class="badge badge-denied">Denegado</span>`;
  }

  function criteriaBadges(codes) {
    if (!codes || !codes.length) return `<span style="color:#94a3b8;">—</span>`;
    return codes
      .map((c) => {
        const def = DATA?.criteria_defs?.[c];
        const tip = def ? `${def.article}: ${def.short_label}` : c;
        return `<span class="badge badge-crit" title="${esc(tip)}">${esc(c)}</span>`;
      })
      .join("");
  }

  async function init() {
    try {
      const resp = await fetch("data/cipm_data.json");
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      DATA = await resp.json();
      renderHeaderAndKpis();
      populateFilterOptions();
      bindEvents();
      applyFilters();
      renderLongitudinalInit();
      renderDataTab();
    } catch (err) {
      $("explorer-tbody").innerHTML = `<tr><td colspan="7" style="color:#991b1b; padding:1.5rem;">Error cargando <code>data/cipm_data.json</code>: ${esc(err.message)}</td></tr>`;
    }
  }

  function renderHeaderAndKpis() {
    const m = DATA.meta;
    $("notice-text").textContent = m.notice;
    $("kpi-sessions").textContent = m.sessions_count;
    $("kpi-dates").textContent =
      m.date_min && m.date_max ? `${m.date_min} → ${m.date_max}` : "Sesiones sincronizadas";
    $("kpi-expedientes").textContent = m.expedientes_count.toLocaleString("es-ES");
    $("kpi-presentations").textContent = `${m.presentations_count.toLocaleString("es-ES")} presentaciones (CN)`;
    $("kpi-acceptance").textContent = fmtPct(m.acceptance_rate);
    $("kpi-acc-den").textContent = `${m.accepted_count} aceptados · ${m.denied_count} denegados`;
    $("kpi-audit").textContent =
      m.overall_extraction_rate != null ? fmtPct(m.overall_extraction_rate) : "N/A";
    $("footer-meta").textContent = `Actualizado: ${m.generated_at.slice(0, 10)} · parser v${m.parser_version}`;
  }

  function populateFilterOptions() {
    // ATC-1
    const atcSel = $("f-atc1");
    Object.entries(DATA.atc1_names).forEach(([k, label]) => {
      const opt = document.createElement("option");
      opt.value = k;
      opt.textContent = `${k} — ${label}`;
      atcSel.appendChild(opt);
    });

    // Criteria
    const critSel = $("f-criteria");
    const seenCrit = new Set();
    DATA.stats.by_criteria.forEach((c) => {
      seenCrit.add(c.code);
      const opt = document.createElement("option");
      opt.value = c.code;
      opt.textContent = `${c.code} (${c.total}) — ${c.label.slice(0, 38)}`;
      critSel.appendChild(opt);
    });

    // Sessions
    const sessSel = $("f-session");
    DATA.sessions.forEach((s) => {
      const opt = document.createElement("option");
      opt.value = String(s.session_number);
      opt.textContent = `Sesión ${s.session_number} (${s.session_date || "s/f"})`;
      sessSel.appendChild(opt);
    });
  }

  function bindEvents() {
    // Tabs
    document.querySelectorAll(".tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => switchTab(btn.dataset.tab));
    });

    // Filters
    ["f-query", "f-decision", "f-category", "f-atc1", "f-criteria", "f-session"].forEach(
      (id) => {
        const el = $(id);
        el.addEventListener(id === "f-query" ? "input" : "change", () => {
          currentPage = 1;
          applyFilters();
        });
      }
    );

    $("btn-reset").addEventListener("click", () => {
      ["f-query", "f-decision", "f-category", "f-atc1", "f-criteria", "f-session"].forEach(
        (id) => ($(id).value = "")
      );
      currentPage = 1;
      applyFilters();
    });

    $("btn-prev").addEventListener("click", () => {
      if (currentPage > 1) {
        currentPage--;
        renderTable();
      }
    });
    $("btn-next").addEventListener("click", () => {
      const maxPage = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE));
      if (currentPage < maxPage) {
        currentPage++;
        renderTable();
      }
    });

    $("btn-export-filtered").addEventListener("click", exportFilteredCsv);

    // Longitudinal
    $("btn-long-search").addEventListener("click", () => {
      renderLongitudinal($("long-query").value.trim());
    });
    $("long-query").addEventListener("keydown", (e) => {
      if (e.key === "Enter") renderLongitudinal($("long-query").value.trim());
    });

    // Modal close
    $("modal-close").addEventListener("click", closeModal);
    $("detail-modal").addEventListener("click", (e) => {
      if (e.target === $("detail-modal")) closeModal();
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") closeModal();
    });
  }

  function switchTab(tabName) {
    document.querySelectorAll(".tab-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.tab === tabName);
    });
    document.querySelectorAll(".tab-panel").forEach((p) => {
      p.classList.toggle("active", p.id === `tab-${tabName}`);
    });
    if (tabName === "stats" && !chartsInitialized) {
      chartsInitialized = true;
      renderStatsCharts();
    }
  }

  function norm(s) {
    return (s || "")
      .toLowerCase()
      .normalize("NFD")
      .replace(/[\u0300-\u036f]/g, "");
  }

  function applyFilters() {
    const q = norm($("f-query").value.trim());
    const dec = $("f-decision").value;
    const cat = $("f-category").value;
    const atc1 = $("f-atc1").value;
    const crit = $("f-criteria").value;
    const sess = $("f-session").value;

    filtered = DATA.expedientes.filter((e) => {
      if (dec && e.decision !== dec) return false;
      if (cat && e.category !== cat) return false;
      if (atc1 && e.atc_level1 !== atc1) return false;
      if (crit && !(e.criteria_codes || []).includes(crit)) return false;
      if (sess && String(e.session_number) !== sess) return false;
      if (q) {
        const hay = norm(
          [
            e.medicine_heading,
            e.active_ingredient,
            e.atc_code,
            e.authorized_indication,
            ...(e.laboratories || []),
            ...(e.presentations || []).map((p) => `${p.cn} ${p.medicine_name}`),
          ].join(" ")
        );
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    renderTable();
  }

  function renderTable() {
    const total = filtered.length;
    const maxPage = Math.max(1, Math.ceil(total / PAGE_SIZE));
    if (currentPage > maxPage) currentPage = maxPage;

    const start = (currentPage - 1) * PAGE_SIZE;
    const slice = filtered.slice(start, start + PAGE_SIZE);

    const acc = filtered.filter((e) => e.decision === "accepted").length;
    const den = total - acc;
    $("results-summary").innerHTML = `Mostrando <strong>${total.toLocaleString("es-ES")}</strong> expedientes (${acc} aceptados · ${den} denegados)`;
    $("page-info").textContent = `Página ${currentPage} de ${maxPage}`;
    $("btn-prev").disabled = currentPage <= 1;
    $("btn-next").disabled = currentPage >= maxPage;

    if (!slice.length) {
      $("explorer-tbody").innerHTML = `<tr><td colspan="7" style="text-align:center; padding:2rem; color:#64748b;">No hay expedientes que coincidan con los filtros actuales.</td></tr>`;
      return;
    }

    $("explorer-tbody").innerHTML = slice
      .map((e) => {
        const pvlStr =
          e.pvl_min == null
            ? "—"
            : e.pvl_min === e.pvl_max
            ? fmtEur(e.pvl_min)
            : `${fmtEur(e.pvl_min)} – ${fmtEur(e.pvl_max)}`;
        return `
          <tr class="clickable" data-exp-id="${e.id}">
            <td>
              <div class="mono" style="font-weight:600;">#${e.session_number}</div>
              <div style="font-size:0.75rem; color:var(--text-subtle);">${esc(e.session_date || "")}</div>
            </td>
            <td>
              <div class="med-title">${esc(e.medicine_heading)}</div>
              <div class="med-sub">${esc(e.active_ingredient || "Principio activo no especificado")}</div>
            </td>
            <td class="mono">${esc(e.atc_code || "—")}</td>
            <td>${decisionBadge(e.decision)}</td>
            <td><span class="badge badge-cat">${esc(CAT_LABELS[e.category] || e.category)}</span></td>
            <td class="mono" style="white-space:nowrap;">${pvlStr}</td>
            <td>${criteriaBadges(e.criteria_codes)}</td>
          </tr>`;
      })
      .join("");

    document.querySelectorAll("#explorer-tbody tr.clickable").forEach((tr) => {
      tr.addEventListener("click", () => {
        const id = Number(tr.dataset.expId);
        const exp = DATA.expedientes.find((x) => x.id === id);
        if (exp) openModal(exp);
      });
    });
  }

  function openModal(exp) {
    const flags = [];
    if (exp.has_visado) flags.push("Visado");
    if (exp.is_hospital_use) flags.push("Uso Hospitalario");
    if (exp.is_hospital_dispensing) flags.push("Dispensación Hospitalaria");
    if (exp.has_seguimed) flags.push("SEGUIMED");

    $("modal-badges").innerHTML =
      decisionBadge(exp.decision) +
      ` <span class="badge badge-cat">${esc(CAT_LABELS[exp.category] || exp.category)}</span>` +
      ` <span class="badge badge-cat">Sesión #${exp.session_number} (${esc(exp.session_date || "")})</span>`;

    $("modal-title").textContent = exp.medicine_heading;
    $("modal-subtitle").textContent = [
      exp.active_ingredient,
      exp.atc_code ? `ATC ${exp.atc_code}` : null,
      exp.atc_level1 ? `Grupo ${exp.atc_level1}: ${DATA.atc1_names[exp.atc_level1] || ""}` : null,
    ]
      .filter(Boolean)
      .join(" · ");

    const presRows = (exp.presentations || [])
      .map(
        (p) => `
        <tr>
          <td class="mono">
            <a href="https://cima.aemps.es/cima/publico/lista.html?cn=${esc(p.cn)}" target="_blank" rel="noopener" title="Consultar CN en CIMA (AEMPS)">${esc(p.cn)} ↗</a>
          </td>
          <td>${esc(p.laboratory || "—")}</td>
          <td>${esc(p.medicine_name)}</td>
          <td>${esc(p.format_desc || "—")}</td>
          <td class="mono" style="white-space:nowrap;">
            ${p.pvl_previous != null ? `<span style="text-decoration:line-through; color:#94a3b8;">${fmtEur(p.pvl_previous)}</span> → ` : ""}
            <strong>${fmtEur(p.pvl)}</strong>
          </td>
          <td class="mono">${esc(p.criteria_raw || "—")}</td>
        </tr>`
      )
      .join("");

    const pdfLink = `${exp.source_url}#page=${exp.source_page}`;
    const medClean = (exp.medicine_heading || "").replace(/®/g, "").trim();

    $("modal-body").innerHTML = `
      <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:0.5rem; margin-bottom:1rem;">
        <div>
          ${criteriaBadges(exp.criteria_codes)}
          ${flags.map((f) => `<span class="badge badge-flag">${esc(f)}</span>`).join("")}
        </div>
        <button class="btn btn-primary" id="btn-jump-long">Ver trayectoria longitudinal →</button>
      </div>

      <div class="detail-section">
        <h4>Presentaciones (${(exp.presentations || []).length}) — clic en el CN para abrir CIMA</h4>
        ${
          presRows
            ? `<div class="table-wrap"><table><thead><tr><th>CN</th><th>Laboratorio</th><th>Medicamento</th><th>Formato</th><th>PVL</th><th>Criterios</th></tr></thead><tbody>${presRows}</tbody></table></div>`
            : `<div class="detail-text">Este expediente no contiene tabla de presentaciones en el PDF oficial.</div>`
        }
      </div>

      ${
        exp.authorized_indication
          ? `<div class="detail-section"><h4>Indicación terapéutica autorizada</h4><div class="detail-text">${esc(exp.authorized_indication)}</div></div>`
          : ""
      }
      ${
        exp.financed_indication
          ? `<div class="detail-section"><h4>Indicación financiada</h4><div class="detail-text">${esc(exp.financed_indication)}</div></div>`
          : ""
      }
      ${
        exp.prescription_conditions
          ? `<div class="detail-section"><h4>Condiciones de prescripción y dispensación</h4><div class="detail-text">${esc(exp.prescription_conditions)}</div></div>`
          : ""
      }
      ${
        exp.resolution_text
          ? `<div class="detail-section"><h4>Texto del acuerdo CIPM</h4><div class="detail-text">${esc(exp.resolution_text)}</div></div>`
          : ""
      }

      <div class="detail-section">
        <h4>Trazabilidad científica</h4>
        <div class="provenance-box">
          <span><strong>PDF oficial:</strong> <a href="${esc(pdfLink)}" target="_blank" rel="noopener">Abrir sesión #${exp.session_number} (pág. ${exp.source_page}) ↗</a></span>
          <span class="mono"><strong>SHA-256:</strong> ${esc((exp.pdf_sha256 || "").slice(0, 16))}…</span>
        </div>
      </div>
    `;

    $("btn-jump-long").addEventListener("click", () => {
      closeModal();
      switchTab("longitudinal");
      $("long-query").value = medClean;
      renderLongitudinal(medClean);
    });

    $("detail-modal").classList.add("open");
    $("detail-modal").setAttribute("aria-hidden", "false");
  }

  function closeModal() {
    $("detail-modal").classList.remove("open");
    $("detail-modal").setAttribute("aria-hidden", "true");
  }

  function renderLongitudinalInit() {
    const chipsEl = $("long-chips");
    const examples = DATA.longitudinal_examples || [];
    chipsEl.innerHTML = examples
      .map(
        (ex) => `
        <button class="chip" data-name="${esc(ex.name)}">
          ${ex.has_decision_change ? '<span class="chip-dot" title="Cambio de decisión entre sesiones"></span>' : ""}
          <span>${esc(ex.name)}</span>
          <span style="color:var(--text-subtle); font-size:0.74rem;">(${ex.sessions_count})</span>
        </button>`
      )
      .join("");

    chipsEl.querySelectorAll(".chip").forEach((chip) => {
      chip.addEventListener("click", () => {
        $("long-query").value = chip.dataset.name;
        renderLongitudinal(chip.dataset.name);
      });
    });

    if (examples.length) {
      $("long-query").value = examples[0].name;
      renderLongitudinal(examples[0].name);
    }
  }

  function renderLongitudinal(term) {
    const box = $("long-results");
    if (!term) {
      box.innerHTML = `<p style="color:var(--text-muted);">Introduce un término para visualizar su trayectoria.</p>`;
      return;
    }
    const q = norm(term);
    const matches = DATA.expedientes
      .filter((e) => {
        const hay = norm(
          [
            e.medicine_heading,
            e.active_ingredient,
            ...(e.presentations || []).map((p) => `${p.cn} ${p.medicine_name}`),
          ].join(" ")
        );
        return hay.includes(q);
      })
      .sort((a, b) => a.session_number - b.session_number);

    if (!matches.length) {
      box.innerHTML = `<p style="color:#991b1b;">No se encontraron registros para <strong>${esc(term)}</strong> en las sesiones cargadas.</p>`;
      return;
    }

    box.innerHTML = `
      <div style="margin-bottom:0.85rem; font-size:0.86rem; color:var(--text-muted);">
        Encontrados <strong>${matches.length}</strong> acuerdos cronológicos para <strong>${esc(term)}</strong>:
      </div>
      <div class="timeline">
        ${matches
          .map((e) => {
            const pvlStr =
              e.pvl_min == null
                ? "Sin PVL"
                : e.pvl_min === e.pvl_max
                ? `PVL: ${fmtEur(e.pvl_min)}`
                : `PVL: ${fmtEur(e.pvl_min)} – ${fmtEur(e.pvl_max)}`;
            return `
            <div class="timeline-item is-${e.decision}">
              <div style="display:flex; justify-content:space-between; flex-wrap:wrap; gap:0.5rem; margin-bottom:0.35rem;">
                <div>
                  <span class="mono" style="font-weight:700; color:var(--primary);">Sesión #${e.session_number}</span>
                  <span style="color:var(--text-subtle); font-size:0.83rem;"> · ${esc(e.session_date || "")}</span>
                </div>
                <div>
                  ${decisionBadge(e.decision)}
                  <span class="badge badge-cat">${esc(CAT_LABELS[e.category] || e.category)}</span>
                </div>
              </div>
              <div style="font-weight:600; margin-bottom:0.2rem;">${esc(e.medicine_heading)} <span style="font-weight:400; color:var(--text-muted);">(${esc(e.active_ingredient || "—")})</span></div>
              <div style="font-size:0.82rem; color:var(--text-muted); display:flex; flex-wrap:wrap; gap:0.75rem; align-items:center; margin-top:0.35rem;">
                <span class="mono">${pvlStr}</span>
                <span>Criterios: ${criteriaBadges(e.criteria_codes)}</span>
                <a href="${esc(e.source_url)}#page=${e.source_page}" target="_blank" rel="noopener">PDF pág. ${e.source_page} ↗</a>
                <button class="btn" style="padding:0.2rem 0.55rem; font-size:0.77rem;" data-open-id="${e.id}">Ver detalle</button>
              </div>
            </div>`;
          })
          .join("")}
      </div>`;

    box.querySelectorAll("[data-open-id]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const exp = DATA.expedientes.find((x) => x.id === Number(btn.dataset.openId));
        if (exp) openModal(exp);
      });
    });
  }

  function renderStatsCharts() {
    // 1. ATC-1
    const atc1 = [...(DATA.stats.by_atc1 || [])]
      .filter((g) => g.atc_level1)
      .sort((a, b) => b.total - a.total);
    new Chart($("chart-atc1"), {
      type: "bar",
      data: {
        labels: atc1.map((g) => `${g.atc_level1} · ${(DATA.atc1_names[g.atc_level1] || "").slice(0, 22)}`),
        datasets: [
          { label: "Aceptados", data: atc1.map((g) => g.accepted), backgroundColor: "#0d9488" },
          { label: "Denegados", data: atc1.map((g) => g.denied), backgroundColor: "#e11d48" },
        ],
      },
      options: {
        indexAxis: "y",
        responsive: true,
        maintainAspectRatio: false,
        scales: { x: { stacked: true }, y: { stacked: true } },
      },
    });

    // 2. Criteria
    const crits = (DATA.stats.by_criteria || []).slice(0, 10);
    new Chart($("chart-criteria"), {
      type: "bar",
      data: {
        labels: crits.map((c) => c.code),
        datasets: [
          { label: "Aceptados", data: crits.map((c) => c.accepted), backgroundColor: "#0d9488" },
          { label: "Denegados", data: crits.map((c) => c.denied), backgroundColor: "#e11d48" },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        scales: { x: { stacked: true }, y: { stacked: true } },
      },
    });

    // 3. Sessions timeline
    const sess = [...(DATA.stats.by_session || [])].sort(
      (a, b) => a.session_number - b.session_number
    );
    new Chart($("chart-sessions"), {
      type: "bar",
      data: {
        labels: sess.map((s) => `#${s.session_number}`),
        datasets: [
          { label: "Aceptados", data: sess.map((s) => s.accepted_count ?? s.accepted ?? 0), backgroundColor: "#0f2942" },
          { label: "Denegados", data: sess.map((s) => s.denied_count ?? s.denied ?? 0), backgroundColor: "#f43f5e" },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        scales: { x: { stacked: true }, y: { stacked: true } },
      },
    });

    // 4. Category
    const cats = DATA.stats.by_category || [];
    new Chart($("chart-category"), {
      type: "bar",
      data: {
        labels: cats.map((c) => CAT_LABELS[c.category] || c.category),
        datasets: [
          { label: "Aceptados", data: cats.map((c) => c.accepted), backgroundColor: "#0d9488" },
          { label: "Denegados", data: cats.map((c) => c.denied), backgroundColor: "#e11d48" },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        scales: { x: { stacked: true }, y: { stacked: true } },
      },
    });

    // Criteria definitions table
    $("criteria-defs-tbody").innerHTML = Object.values(DATA.criteria_defs)
      .map(
        (d) => `
        <tr>
          <td class="mono" style="font-weight:600;">${esc(d.code)}</td>
          <td class="mono">${esc(d.article)}</td>
          <td><strong>${esc(d.short_label)}</strong></td>
          <td>${esc(d.description)}</td>
        </tr>`
      )
      .join("");
  }

  function renderDataTab() {
    $("downloads-grid").innerHTML = (DATA.csv_files || [])
      .map(
        (f) => `
        <div class="dl-card">
          <div>
            <div class="dl-title">${esc(f.filename)}</div>
            <div class="dl-meta">${f.rows.toLocaleString("es-ES")} filas · SHA-256: <span class="mono">${esc(f.sha256.slice(0, 10))}…</span></div>
          </div>
          <a class="btn btn-primary" href="data/csv/${esc(f.filename)}" download>Descargar CSV ↓</a>
        </div>`
      )
      .join("");

    const auditBySess = new Map((DATA.audit || []).map((a) => [a.session_number, a]));
    $("audit-tbody").innerHTML = DATA.sessions
      .map((s) => {
        const a = auditBySess.get(s.session_number);
        const rate = s.extraction_rate != null ? fmtPct(s.extraction_rate) : "N/A";
        return `
          <tr>
            <td class="mono" style="font-weight:600;">#${s.session_number}</td>
            <td>${esc(s.session_date || "—")}</td>
            <td class="mono">${esc(s.template_era)}</td>
            <td class="mono">${s.toc_items_count || "—"}</td>
            <td class="mono">${s.expedientes_count}</td>
            <td><span class="badge ${s.extraction_rate === 1 ? "badge-accepted" : "badge-cat"}">${rate}</span></td>
            <td class="mono">${esc((s.pdf_sha256 || "").slice(0, 14))}…</td>
            <td><a href="${esc(s.source_url)}" target="_blank" rel="noopener">PDF oficial ↗</a></td>
          </tr>`;
      })
      .join("");
  }

  function exportFilteredCsv() {
    const cols = [
      "session_number",
      "session_date",
      "medicine_heading",
      "active_ingredient",
      "atc_code",
      "atc_level1",
      "decision",
      "category",
      "pvl_min",
      "pvl_max",
      "criteria_codes",
      "laboratories",
      "source_page",
      "source_url",
    ];
    const csvEsc = (v) => {
      const s = Array.isArray(v) ? v.join("; ") : v == null ? "" : String(v);
      return `"${s.replace(/"/g, '""')}"`;
    };
    const lines = [
      cols.join(","),
      ...filtered.map((e) => cols.map((c) => csvEsc(e[c])).join(",")),
    ];
    const blob = new Blob(["\ufeff" + lines.join("\n")], { type: "text/csv;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "cipm_vista_filtrada.csv";
    a.click();
    URL.revokeObjectURL(url);
  }

  init();
})();
