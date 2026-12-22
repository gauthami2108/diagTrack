/* DiagTrack interface behaviour. Plain JavaScript, no libraries, works without internet. */
(function () {
  "use strict";
  const $ = (s, r) => (r || document).querySelector(s);
  const $$ = (s, r) => Array.from((r || document).querySelectorAll(s));
  const root = document.documentElement;
  const store = {
    get(k) { try { return localStorage.getItem(k); } catch (e) { return null; } },
    set(k, v) { try { localStorage.setItem(k, v); } catch (e) {} },
  };
  const isMac = /Mac|iPhone|iPad/.test(navigator.platform);
  const icon = (name) => `<svg class="i" aria-hidden="true"><use href="${window.DT_ICONS}#${name}"/></svg>`;
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const typing = (el) => el && (el.matches("input, textarea, select, [contenteditable]"));

  $$("[data-mod-key]").forEach(k => { k.textContent = isMac ? "⌘ K" : "Ctrl K"; });

  /* ---------- theme, menu, density ---------- */
  $$("[data-theme-toggle]").forEach(b => b.addEventListener("click", () => {
    const next = root.dataset.theme === "dark" ? "light" : "dark";
    root.dataset.theme = next; store.set("dt-theme", next);
  }));
  const updateNavTooltips = () => {
    const isMini = root.dataset.nav === "mini";
    $$(".nav nav a").forEach(a => {
      const label = a.querySelector("span")?.textContent.trim();
      if (label) a.setAttribute("data-tooltip", label);
    });
    $$("[data-nav-fold]").forEach(b => {
      const tip = isMini ? "Expand menu" : "Collapse menu";
      b.setAttribute("data-tooltip", tip);
      b.setAttribute("aria-label", tip);
    });
  };
  updateNavTooltips();
  $$("[data-nav-fold]").forEach(b => b.addEventListener("click", () => {
    const mini = root.dataset.nav === "mini";
    if (mini) delete root.dataset.nav; else root.dataset.nav = "mini";
    store.set("dt-nav", mini ? "full" : "mini");
    updateNavTooltips();
  }));
  $$("[data-nav-open]").forEach(b => b.addEventListener("click", () => document.body.classList.add("nav-open")));
  $$("[data-nav-close]").forEach(b => b.addEventListener("click", () => document.body.classList.remove("nav-open")));
  const densityLabel = () => $$("[data-density-label]").forEach(l => { l.textContent = root.dataset.density === "compact" ? "Comfortable rows" : "Compact rows"; });
  densityLabel();
  $$("[data-density-toggle]").forEach(b => b.addEventListener("click", () => {
    if (root.dataset.density === "compact") { delete root.dataset.density; store.set("dt-density", ""); }
    else { root.dataset.density = "compact"; store.set("dt-density", "compact"); }
    densityLabel();
  }));

  /* ---------- drop-down menus ---------- */
  const closeMenus = () => { $$(".menu > .pop").forEach(p => { p.hidden = true; }); $$("[data-menu]").forEach(b => b.setAttribute("aria-expanded", "false")); };
  $$("[data-menu]").forEach(btn => btn.addEventListener("click", e => {
    e.stopPropagation();
    const pop = btn.nextElementSibling, open = pop.hidden;
    closeMenus();
    pop.hidden = !open; btn.setAttribute("aria-expanded", String(open));
  }));
  document.addEventListener("click", e => { if (!e.target.closest(".pop")) closeMenus(); });

  /* ---------- dialogs ---------- */
  $$("[data-open]").forEach(b => b.addEventListener("click", () => {
    const d = document.getElementById(b.dataset.open);
    if (!d) return;
    closeMenus();
    if (b.dataset.call) { const i = $("[data-call-input]", d); if (i) i.value = b.dataset.call; }
    if (b.dataset.vendor) { const v = $("[data-vendor-name]", d); if (v) v.textContent = b.dataset.vendor; }
    Object.entries(b.dataset).forEach(([k, v]) => {  // data-set-name="x" fills [name=name] and [data-show=name]
      if (!k.startsWith("set") || k.length < 4) return;
      const n = k.charAt(3).toLowerCase() + k.slice(4);
      const inputs = d.querySelectorAll(`[name="${n}"]`);
      if (inputs.length === 1 && inputs[0].type === "checkbox") {
        inputs[0].checked = (v === "on" || v === "1" || v === "true");
      } else if (inputs.length > 1 && inputs[0].type === "checkbox") {
        const valSet = new Set((v || "").split(",").map(x => x.trim()));
        inputs.forEach(cb => { cb.checked = valSet.has(cb.value); });
      } else if (inputs.length) {
        inputs[0].value = v;
      }
      $$(`[data-show="${n}"]`, d).forEach(t => { t.textContent = v; });
    });
    $$("[data-filter-target]", d).forEach(input => {
      input.value = "";
      input.dispatchEvent(new Event("input"));
    });
    d.showModal();
    const f = $("textarea, select, input:not([type=hidden])", d); if (f) f.focus();
  }));
  $$("[data-close]").forEach(b => b.addEventListener("click", () => b.closest("dialog").close()));
  $$("dialog.dialog").forEach(d => d.addEventListener("click", e => { if (e.target === d) d.close(); }));
  $$("[data-dismiss]").forEach(b => b.addEventListener("click", () => b.closest(".toast").remove()));

  /* ---------- live search / filter for checkbox grids ---------- */
  $$("[data-filter-target]").forEach(input => {
    input.addEventListener("input", () => {
      const target = document.getElementById(input.dataset.filterTarget);
      if (!target) return;
      const q = input.value.trim().toLowerCase();
      const items = $$(".check-pill, label.check", target);
      let matches = 0;
      items.forEach(el => {
        const text = el.textContent.toLowerCase();
        const hit = !q || text.includes(q);
        el.hidden = !hit;
        if (hit) matches++;
      });
      const emptyMsg = target.querySelector(".check-grid-empty");
      if (emptyMsg) emptyMsg.hidden = (matches > 0 || !q);
    });
  });

  /* ---------- reports: show the date boxes only for "Choose dates" ---------- */
  const rf = $("[data-report-form]");
  if (rf) rf.addEventListener("change", e => {
    if (e.target.name === "period") $("[data-custom-dates]", rf).hidden = e.target.value !== "custom";
  });

  /* ---------- filters apply as soon as they change ---------- */
  $$("[data-autosubmit]").forEach(f => f.addEventListener("change", e => {
    if (e.target.type === "search") return;
    if (e.target.name === "state") { const s = f.elements.status; if (s) s.value = ""; }
    f.submit();
  }));

  /* ---------- numbers count up once when the page opens ---------- */
  const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
  $$("[data-count]").forEach(el => {
    const end = parseInt(el.textContent, 10);
    if (reduce || !end || end < 2) return;
    const t0 = performance.now(), dur = 700;
    const tick = (t) => {
      const p = Math.min(1, (t - t0) / dur), e = 1 - Math.pow(1 - p, 3);
      el.textContent = Math.round(end * e);
      if (p < 1) requestAnimationFrame(tick);
    };
    el.textContent = "0"; requestAnimationFrame(tick);
  });

  /* ---------- ticket preview drawer ---------- */
  const drawer = $("#drawer"), drawerBody = $("[data-drawer-body]"), drawerScrim = $(".drawer-scrim");
  let drawerRow = null;
  const closeDrawer = () => {
    drawer.hidden = true; drawerScrim.hidden = true;
    if (drawerRow) drawerRow.classList.remove("is-selected"); drawerRow = null;
  };
  const openDrawer = (url, row) => {
    if (drawerRow) drawerRow.classList.remove("is-selected");
    drawerRow = row; if (row) row.classList.add("is-selected");
    drawer.hidden = false; drawerScrim.hidden = false;
    drawerBody.innerHTML = '<div class="skeleton"><i></i><i></i><i></i><i></i></div>';
    fetch(url, { credentials: "same-origin" }).then(r => r.ok ? r.text() : Promise.reject(r.status)).then(html => {
      drawerBody.innerHTML = html;
      $$("[data-drawer-close]", drawerBody).forEach(b => b.addEventListener("click", closeDrawer));
      bindLightbox(drawerBody);
    }).catch(() => { window.location = url.replace(/\?preview=1$/, ""); });
  };
  $$("[data-drawer-close]").forEach(b => b.addEventListener("click", closeDrawer));
  // Insurance list: tick policies to act on several at once
  const bulk = $("[data-bulk-bar]");
  if (bulk) {
    const ones = $$("[data-bulk-one]"), all = $("[data-bulk-all]");
    const sync = () => {
      const n = ones.filter(c => c.checked).length;
      bulk.hidden = n === 0;
      $("[data-bulk-count]", bulk).textContent = n;
      if (all) { all.checked = n > 0 && n === ones.length; all.indeterminate = n > 0 && n < ones.length; }
    };
    ones.forEach(c => c.addEventListener("change", sync));
    if (all) all.addEventListener("change", () => { ones.forEach(c => { c.checked = all.checked; }); sync(); });
  }
  $$("tr[data-href]").forEach(tr => tr.addEventListener("click", e => {
    if (e.target.closest("a, button, input, select")) return;
    if (tr.dataset.preview && !e.metaKey && !e.ctrlKey && innerWidth > 820) openDrawer(tr.dataset.preview, tr);
    else window.location = tr.dataset.href;
  }));
  $$("a.row[data-preview]").forEach(a => a.addEventListener("click", e => {
    if (e.metaKey || e.ctrlKey || e.shiftKey || innerWidth <= 820) return;
    e.preventDefault(); openDrawer(a.dataset.preview, a);
  }));

  /* ---------- photo viewer ---------- */
  const lb = $("#lightbox"), lbImg = $("[data-lb-img]"), lbCap = $("[data-lb-cap]");
  let lbSet = [], lbAt = 0;
  const lbShow = () => { const a = lbSet[lbAt]; lbImg.src = a.href; lbCap.textContent = (a.querySelector("img") || {}).alt || ""; $$(".lb-nav", lb).forEach(b => { b.hidden = lbSet.length < 2; }); };
  function bindLightbox(scope) {
    $$("a[data-lightbox]", scope).forEach(a => a.addEventListener("click", e => {
      if (e.metaKey || e.ctrlKey) return;
      e.preventDefault();
      lbSet = $$("a[data-lightbox]", a.closest(".block, .drawer-body, main") || document);
      lbAt = Math.max(0, lbSet.indexOf(a)); lbShow(); lb.hidden = false;
    }));
  }
  bindLightbox(document);
  const lbMove = (d) => { lbAt = (lbAt + d + lbSet.length) % lbSet.length; lbShow(); };
  $("[data-lb-close]").addEventListener("click", () => { lb.hidden = true; });
  $("[data-lb-prev]").addEventListener("click", () => lbMove(-1));
  $("[data-lb-next]").addEventListener("click", () => lbMove(1));
  lb.addEventListener("click", e => { if (e.target === lb) lb.hidden = true; });

  /* ---------- insurance form: tick lists, +1 year, date warnings ---------- */
  const skipped = el => el.hidden || el.classList.contains("scoped-out");
  $$("[data-check-all], [data-check-none]").forEach(b => b.addEventListener("click", () => {
    const t = document.getElementById(b.dataset.checkAll || b.dataset.checkNone); if (!t) return;
    const on = b.hasAttribute("data-check-all");
    $$("label", t).forEach(l => { const i = $("input[type=checkbox]", l); if (i && !skipped(l)) { i.checked = on; i.dispatchEvent(new Event("change", { bubbles: true })); } });
  }));
  const insC = $("#ins-centres"), insM = $("#ins-machines");
  if (insC && insM) {
    const scope = () => {
      const on = $$("input:checked", insC).map(i => i.value);
      $$("label[data-centre]", insM).forEach(l => {
        const ticked = $("input", l).checked;
        l.classList.toggle("scoped-out", on.length > 0 && !on.includes(l.dataset.centre) && !ticked);
      });
    };
    insC.addEventListener("change", scope); scope();
  }
  const isoPlusYear = (iso) => { const [y, m, d] = iso.split("-").map(Number); const t = new Date(Date.UTC(y + 1, m - 1, d)); t.setUTCDate(t.getUTCDate() - 1); return t.toISOString().slice(0, 10); };
  $$("[data-plus-year]").forEach(b => b.addEventListener("click", () => {
    const st = document.getElementById(b.dataset.start), en = document.getElementById(b.dataset.end);
    if (!st || !en) return;
    if (!st.value) { st.focus(); return; }
    en.value = isoPlusYear(st.value); en.dispatchEvent(new Event("input", { bubbles: true }));
  }));
  const warnBox = $("[data-date-warn]");
  if (warnBox) {
    const g = id => (document.getElementById(id) || {}).value || "";
    const check = () => {
      const st = g("id_start_date"), en = g("id_expiry_date"), due = g("id_premium_due"), out = [];
      if (st && en && en >= st) {
        const days = Math.round((Date.parse(en) - Date.parse(st)) / 864e5) + 1;
        if (days > 1096) out.push(`The policy runs for about ${(days / 365).toFixed(1)} years. Most policies run for one year.`);
        else if (days < 30) out.push(`The policy runs for only ${days} day${days === 1 ? "" : "s"}.`);
        if (en < new Date().toISOString().slice(0, 10)) out.push("The expiry date has already passed, so this policy will show as Expired.");
      }
      if (st && en && en < st) out.push("The expiry date is before the start date.");
      if (due && st && en && (due < st || due > en)) out.push("The next premium due date is outside the policy dates.");
      warnBox.hidden = !out.length;
      $("div", warnBox).innerHTML = out.map(esc).join("<br>");
    };
    ["id_start_date", "id_expiry_date", "id_premium_due"].forEach(id => { const e = document.getElementById(id); if (e) { e.addEventListener("input", check); e.addEventListener("change", check); } });
    check();
  }

  /* ---------- policy document viewer (stays inside the app, also when installed as an app) ---------- */
  const dv = $("#doc-viewer");
  if (dv) {
    const body = $("[data-doc-body]", dv);
    $$("a[data-doc-view]").forEach(a => a.addEventListener("click", e => {
      if (e.metaKey || e.ctrlKey || e.shiftKey) return;
      e.preventDefault();
      $("[data-doc-name]", dv).textContent = a.dataset.name;
      $("[data-doc-open]", dv).href = a.href;
      $("[data-doc-download]", dv).href = a.href + (a.href.includes("?") ? "&" : "?") + "download=1";
      body.innerHTML = "";
      if (a.dataset.kind !== "image" && window.matchMedia("(pointer: coarse)").matches) {
        // Phone and tablet browsers mostly cannot show a PDF inside a page (blank, or the first page only):
        // say so plainly and leave Open in new tab and Download as the way in.
        const m = document.createElement("p");
        m.className = "doc-phone";
        m.textContent = "This document opens in your phone's own viewer. Tap Open in new tab to read it, or Download to keep a copy.";
        body.appendChild(m);
        dv.showModal();
        return;
      }
      const el = document.createElement(a.dataset.kind === "image" ? "img" : "iframe");
      if (a.dataset.kind === "image") el.alt = a.dataset.name; else el.title = a.dataset.name;
      el.src = a.href; body.appendChild(el);
      dv.showModal();
    }));
    $$("[data-doc-close]", dv).forEach(b => b.addEventListener("click", () => dv.close()));
    dv.addEventListener("close", () => { body.innerHTML = ""; });
    dv.addEventListener("click", e => { if (e.target === dv) dv.close(); });
  }

  /* ---------- command palette ---------- */
  const pal = $("#palette"), palIn = $("[data-palette-input]"), palList = $("[data-palette-list]");
  let screens = []; try { screens = JSON.parse($("#palette-screens").textContent); } catch (e) {}
  let palItems = [], palSel = 0, palTimer = null, palSeq = 0;
  const palRender = (tickets) => {
    const q = palIn.value.trim().toLowerCase();
    const scr = screens.filter(s => !q || s.t.toLowerCase().includes(q)).slice(0, q ? 6 : 12);
    let html = "";
    palItems = [];
    if (tickets && tickets.length) {
      html += "<li><p>Tickets</p></li>";
      tickets.forEach(t => {
        palItems.push(`/tickets/${t.number}/`);
        html += `<li><a href="/tickets/${esc(t.number)}/" data-i="${palItems.length - 1}"><span class="pi"><span class="prio prio-${esc(t.priority)}">${esc(t.priority)}</span></span><span><b class="num">${esc(t.number)}</b> ${esc(t.subject)}<small>${esc(t.meta)}</small></span><span class="loz">${esc(t.status)}</span></a></li>`;
      });
    }
    if (scr.length) {
      html += "<li><p>Go to</p></li>";
      scr.forEach(s => {
        palItems.push(s.u);
        html += `<li><a href="${esc(s.u)}" data-i="${palItems.length - 1}"><span class="pi">${icon(s.i)}</span><span>${esc(s.t)}</span><span></span></a></li>`;
      });
    }
    if (!palItems.length) html = `<li class="empty-s">Nothing matches "${esc(palIn.value)}". Try a ticket number such as KKP-000123.</li>`;
    palList.innerHTML = html;
    palSel = 0; palMark();
  };
  const palMark = () => $$("a[data-i]", palList).forEach(a => {
    const on = +a.dataset.i === palSel; a.setAttribute("aria-selected", on);
    if (on) a.scrollIntoView({ block: "nearest" });
  });
  const palOpen = () => { closeMenus(); palIn.value = ""; palRender([]); pal.showModal(); palIn.focus(); };
  $$("[data-palette-open]").forEach(b => b.addEventListener("click", palOpen));
  palIn.addEventListener("input", () => {
    clearTimeout(palTimer);
    const q = palIn.value.trim(), seq = ++palSeq;
    palRender([]);
    if (q.length < 2) return;
    palTimer = setTimeout(() => fetch("/api/search/?q=" + encodeURIComponent(q), { credentials: "same-origin" })
      .then(r => r.json()).then(d => { if (seq === palSeq) palRender(d.tickets); }).catch(() => {}), 160);
  });
  palIn.addEventListener("keydown", e => {
    if (e.key === "ArrowDown") { e.preventDefault(); palSel = Math.min(palItems.length - 1, palSel + 1); palMark(); }
    if (e.key === "ArrowUp") { e.preventDefault(); palSel = Math.max(0, palSel - 1); palMark(); }
    if (e.key === "Enter") {
      e.preventDefault();
      const q = palIn.value.trim().toUpperCase();
      if (/^[A-Z0-9]{2,5}-\d{1,6}$/.test(q) && !palItems.length) { window.location = "/tickets/?q=" + encodeURIComponent(q); return; }
      if (palItems[palSel]) window.location = palItems[palSel];
    }
  });
  pal.addEventListener("click", e => { if (e.target === pal) pal.close(); });

  /* ---------- keyboard ---------- */
  document.addEventListener("keydown", e => {
    if ((e.key === "k" || e.key === "K") && (e.metaKey || e.ctrlKey)) { e.preventDefault(); pal.open ? pal.close() : palOpen(); return; }
    if (e.key === "Escape") {
      if (!lb.hidden) { lb.hidden = true; return; }
      if (!drawer.hidden) { closeDrawer(); return; }
    }
    if (!lb.hidden && (e.key === "ArrowLeft" || e.key === "ArrowRight")) { lbMove(e.key === "ArrowLeft" ? -1 : 1); return; }
    if (typing(e.target) || e.metaKey || e.ctrlKey || e.altKey || $("dialog[open]")) return;
    if (e.key === "/") { e.preventDefault(); palOpen(); }
    if (e.key === "n") window.location = "/tickets/new/";
    if (e.key === "m" && $("[data-composer]")) { e.preventDefault(); openComposer(); }
  });

  /* ---------- a form is sent once: a quick second press is ignored (no double tickets, no stale-token errors) ---------- */
  document.addEventListener("submit", e => {
    const f = e.target;
    if (e.defaultPrevented || !(f instanceof HTMLFormElement) || (f.method || "").toLowerCase() !== "post") return;
    if (f.dataset.sent) { e.preventDefault(); return; }
    f.dataset.sent = "1";
    setTimeout(() => { delete f.dataset.sent; }, 8000);
  });

  /* ---------- attachments: list chosen files, preview photos, drag and drop ---------- */
  const fileSize = n => n < 1024 ? n + " B" : n < 1047552 ? (n / 1024).toFixed(1) + " KB" : (n / 1048576).toFixed(1) + " MB";
  $$("[data-drop]").forEach(zone => {
    const input = $("input[type=file]", zone);
    if (!input) return;
    const form = zone.closest("form");
    const list = form && $("[data-file-list]", form);
    const show = () => {
      if (!list) return;
      list.innerHTML = "";
      Array.from(input.files).forEach(f => {
        const li = document.createElement("li");
        if (f.type.startsWith("image/")) { const img = new Image(); img.src = URL.createObjectURL(f); img.alt = ""; li.appendChild(img); }
        li.appendChild(document.createTextNode(f.name + " (" + fileSize(f.size) + ")"));
        list.appendChild(li);
      });
    };
    input.addEventListener("change", show);
    const target = zone.closest(".editor") || zone;
    ["dragenter", "dragover"].forEach(n => target.addEventListener(n, e => { e.preventDefault(); zone.classList.add("is-over"); }));
    ["dragleave", "drop"].forEach(n => target.addEventListener(n, () => zone.classList.remove("is-over")));
    target.addEventListener("drop", e => { e.preventDefault(); if (e.dataTransfer.files.length) { input.files = e.dataTransfer.files; show(); } });
  });

  /* ---------- raise a ticket: where it goes, equipment list, extra questions ---------- */
  const raise = $("[data-raise]");
  if (raise) {
    const meta = JSON.parse($("#cat-meta").textContent);
    const equip = JSON.parse($("#equip-meta").textContent);
    const posted = JSON.parse($("#posted-extra").textContent);
    const cat = $("[data-category]", raise), centre = $("[data-centre]", raise);
    const route = $("[data-route]", raise), block = $("[data-equipment-block]", raise);
    const eq = $("[data-equipment]", raise), extra = $("[data-extra]", raise);
    const refresh = () => {
      const m = meta[cat.value];
      route.hidden = !m;
      if (m) $("span", route).textContent = "Goes to " + m.department + ". Usual priority: " + m.priority + ".";
      block.hidden = !(m && m.equipment);
      const describe = $("[data-describe]", raise);
      if (describe) {
        const on = !m || m.describe !== false;
        describe.hidden = !on;
        const ta = $("textarea", describe); ta.disabled = !on; ta.required = on;
      }
      const keep = eq.value || eq.dataset.selected;
      eq.innerHTML = '<option value="">Choose the equipment</option>';
      (equip[centre.value] || []).forEach(x => {
        const o = new Option(x.name, x.id); if (String(x.id) === String(keep)) o.selected = true; eq.add(o);
      });
      extra.innerHTML = "";
      ((m && m.fields) || []).forEach(f => {
        const label = document.createElement("label"); label.className = "field" + (f.kind === "longtext" ? " field-wide" : "");
        const span = document.createElement("span"); span.textContent = f.label + (f.required ? "" : " (optional)"); label.appendChild(span);
        let input;
        if (f.kind === "choice") {
          input = document.createElement("select"); input.add(new Option("Choose", ""));
          f.choices.forEach(c => input.add(new Option(c, c)));
        } else if (f.kind === "longtext") {
          input = document.createElement("textarea"); input.rows = 5;
        } else { input = document.createElement("input"); input.type = f.kind === "number" ? "number" : "text"; }
        input.name = "field_" + f.id; input.required = f.required; input.value = posted[input.name] || "";
        label.appendChild(input); extra.appendChild(label);
      });
    };
    // Live duplicate detection
    const dupBox = $("[data-duplicates-box]", raise);
    const dupList = $("[data-duplicates-list]", raise);
    const subjInput = $("[data-subject]", raise) || $("input[name=subject]", raise);
    let dupTimer = null;

    const checkDuplicates = () => {
      if (!dupBox || !dupList) return;
      const cVal = centre.value;
      const eVal = eq.value;
      const qVal = (subjInput ? subjInput.value : "").trim();
      if (!cVal && !eVal && qVal.length < 3) {
        dupBox.hidden = true;
        dupList.innerHTML = "";
        return;
      }
      clearTimeout(dupTimer);
      dupTimer = setTimeout(() => {
        const params = new URLSearchParams();
        if (cVal) params.set("centre", cVal);
        if (eVal) params.set("equipment", eVal);
        if (qVal.length >= 3) params.set("q", qVal);
        fetch("/api/duplicates/?" + params.toString())
          .then(r => r.json())
          .then(data => {
            const dups = data.duplicates || [];
            if (!dups.length) {
              dupBox.hidden = true;
              dupList.innerHTML = "";
              return;
            }
            dupList.innerHTML = "";
            dups.forEach(d => {
              const li = document.createElement("li");
              li.className = "dup-item";
              li.innerHTML = `<a href="${d.url}" target="_blank" class="num"><b>${d.number}</b></a>: <span>${d.subject}</span> <span class="loz st-${d.status.toLowerCase().replace(/\s+/g, "-")}">${d.status}</span> <small class="muted">(${d.centre}${d.equipment ? " · " + d.equipment : ""} · ${d.assignee})</small>`;
              dupList.appendChild(li);
            });
            dupBox.hidden = false;
          })
          .catch(() => {});
      }, 350);
    };

    cat.addEventListener("change", refresh);
    centre.addEventListener("change", () => { refresh(); checkDuplicates(); });
    eq.addEventListener("change", checkDuplicates);
    if (subjInput) subjInput.addEventListener("input", checkDuplicates);
    refresh();
  }

  /* ---------- ticket page: activity, composer, formatting, @mentions ---------- */
  const composer = $("[data-composer]");
  function openComposer(withFiles) {
    if (!composer) return;
    composer.classList.add("is-open");
    const form = $(".composer-form", composer); form.hidden = false;
    const ta = $("[data-editor]", composer); ta.focus();
    if (withFiles) { const f = $("input[type=file]", form); if (f) f.click(); }
  }
  if (composer) {
    $$("[data-compose-open]").forEach(b => b.addEventListener("click", () => openComposer(b.hasAttribute("data-attach"))));
    $("[data-compose-cancel]", composer).addEventListener("click", () => {
      const form = $(".composer-form", composer); form.hidden = true; composer.classList.remove("is-open");
    });
    const internal = $("[data-internal]", composer);
    if (internal) internal.addEventListener("change", () => composer.classList.toggle("is-internal", internal.checked));
    const ta = $("[data-editor]", composer);
    const wrap = (before, after, placeholder) => {
      const s = ta.selectionStart, e = ta.selectionEnd, sel = ta.value.slice(s, e) || placeholder;
      ta.setRangeText(before + sel + after, s, e, "end");
      if (sel === placeholder) { ta.selectionStart = s + before.length; ta.selectionEnd = s + before.length + sel.length; }
      ta.focus(); ta.dispatchEvent(new Event("input"));
    };
    const lines = (prefix) => {
      const s = ta.selectionStart, e = ta.selectionEnd, start = ta.value.lastIndexOf("\n", s - 1) + 1;
      const block = ta.value.slice(start, e) || "item";
      let n = 0;
      const out = block.split("\n").map(l => (prefix === "1." ? (++n) + ". " : prefix + " ") + l).join("\n");
      ta.setRangeText(out, start, Math.max(e, start + (ta.value.slice(start, e) ? 0 : 0)), "end"); ta.focus();
    };
    $$("[data-fmt]", composer).forEach(b => b.addEventListener("click", () => {
      const f = b.dataset.fmt;
      if (f === "bold") wrap("**", "**", "bold text");
      if (f === "italic") wrap("_", "_", "italic text");
      if (f === "code") wrap("`", "`", "code");
      if (f === "ul") lines("-");
      if (f === "ol") lines("1.");
      if (f === "link") { const url = prompt("Link address (starting with http)"); if (url) wrap("[", "](" + url + ")", "link text"); }
      if (f === "mention") { wrap("@", "", ""); ta.dispatchEvent(new Event("input")); }
    }));
    ta.addEventListener("keydown", e => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "b") { e.preventDefault(); wrap("**", "**", "bold text"); }
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "i") { e.preventDefault(); wrap("_", "_", "italic text"); }
      if ((e.ctrlKey || e.metaKey) && e.key === "Enter") { e.preventDefault(); ta.form.requestSubmit(); }
    });
    mentionBox(ta, $("[data-mention-pop]", composer));
  }
  function mentionBox(ta, pop) {
    if (!ta || !pop) return;
    let people = [], sel = 0, at = -1, seq = 0;
    const close = () => { pop.hidden = true; at = -1; };
    const pick = (p) => {
      const caret = ta.selectionStart;
      ta.setRangeText("@" + p.username + " ", at, caret, "end"); close(); ta.focus();
    };
    const draw = () => {
      pop.innerHTML = people.map((p, i) => `<button type="button" role="option" aria-selected="${i === sel}" data-i="${i}"><span class="av av-s" style="--h:${p.hue}">${esc(p.initials)}</span><span>${esc(p.name)}<small>@${esc(p.username)}, ${esc(p.role)}</small></span></button>`).join("");
      $$("button", pop).forEach(b => b.addEventListener("mousedown", e => { e.preventDefault(); pick(people[+b.dataset.i]); }));
      pop.hidden = !people.length;
    };
    ta.addEventListener("input", () => {
      const caret = ta.selectionStart, before = ta.value.slice(0, caret);
      const m = before.match(/(^|[\s(])@([\w.+-]{0,30})$/);
      if (!m) { close(); return; }
      at = caret - m[2].length - 1;
      const n = ++seq;
      fetch("/api/people/?q=" + encodeURIComponent(m[2]), { credentials: "same-origin" }).then(r => r.json()).then(d => {
        if (n !== seq || at < 0) return; people = d.people; sel = 0; draw();
      }).catch(close);
    });
    ta.addEventListener("keydown", e => {
      if (pop.hidden) return;
      if (e.key === "ArrowDown") { e.preventDefault(); sel = (sel + 1) % people.length; draw(); }
      if (e.key === "ArrowUp") { e.preventDefault(); sel = (sel - 1 + people.length) % people.length; draw(); }
      if (e.key === "Enter" || e.key === "Tab") { e.preventDefault(); pick(people[sel]); }
      if (e.key === "Escape") { e.preventDefault(); close(); }
    });
    ta.addEventListener("blur", () => setTimeout(close, 150));
  }

  const activity = $("[data-activity]");
  if (activity) {
    const feed = $("[data-feed]", activity);
    $$("[data-act-filter]", activity).forEach(b => b.addEventListener("click", () => {
      $$("[data-act-filter]", activity).forEach(x => x.setAttribute("aria-selected", String(x === b)));
      const k = b.dataset.actFilter;
      $$(".feed-item", feed).forEach(li => li.classList.toggle("is-hidden", k !== "all" && li.dataset.kind !== k));
    }));
    const orderBtn = $("[data-act-order]", activity);
    const setOrder = (o) => { feed.dataset.order = o; $("span", orderBtn).textContent = o === "new" ? "Oldest first" : "Newest first"; store.set("dt-order", o); };
    setOrder(store.get("dt-order") || "old");
    orderBtn.addEventListener("click", () => setOrder(feed.dataset.order === "new" ? "old" : "new"));
    $$("[data-edit-comment]", feed).forEach(b => b.addEventListener("click", () => {
      const body = b.closest(".feed-body"), form = $(".edit-form", body);
      form.hidden = false; $("[data-comment-view]", body).hidden = true; b.parentElement.hidden = true;
      const ta = $("textarea", form); ta.focus(); ta.setSelectionRange(ta.value.length, ta.value.length);
      $("[data-edit-cancel]", form).onclick = () => { form.hidden = true; $("[data-comment-view]", body).hidden = false; b.parentElement.hidden = false; };
    }));
    if (location.hash && $(location.hash)) $(location.hash).scrollIntoView({ block: "center" });
  }

  /* ---------- board: drag a card to the next column ---------- */
  const board = $("[data-board]");
  if (board) {
    const quick = $("[data-board-form]");
    let card = null;
    const actionFor = (c, col) => (col.dataset.accepts || "").split(" ").find(a => a && c.dataset.can.split(" ").includes(a));
    $$(".card[draggable=true]", board).forEach(c => {
      c.addEventListener("dragstart", e => { card = c; c.classList.add("is-dragging"); e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", c.dataset.number);
        $$(".col", board).forEach(col => { if (col.dataset.col !== c.dataset.from && !actionFor(c, col)) col.classList.add("is-denied"); }); });
      c.addEventListener("dragend", () => { c.classList.remove("is-dragging"); $$(".col", board).forEach(col => col.classList.remove("is-target", "is-denied")); card = null; });
    });
    $$(".col", board).forEach(col => {
      col.addEventListener("dragover", e => { if (card && actionFor(card, col)) { e.preventDefault(); col.classList.add("is-target"); } });
      col.addEventListener("dragleave", e => { if (!col.contains(e.relatedTarget)) col.classList.remove("is-target"); });
      col.addEventListener("drop", e => {
        e.preventDefault();
        const action = card && actionFor(card, col); if (!action) return;
        const url = "/tickets/" + card.dataset.number + "/" + action + "/";
        if (action === "hold" || action === "resolve") {
          const d = document.getElementById("dlg-" + action), f = $("form", d);
          f.action = url; $("[data-num]", d).textContent = card.dataset.number;
          const hint = $("[data-downtime-hint]", d); if (hint) hint.hidden = !card.dataset.downtime;
          d.showModal(); $("textarea, select", d).focus();
        } else { quick.action = url; quick.submit(); }
      });
    });
  }

  /* ---------- trend chart: show the day's numbers ---------- */
  $$("[data-chart]").forEach(chart => {
    const tip = $(".tip", chart), pts = $$(".pt", chart);
    const show = p => {
      pts.forEach(x => x.classList.toggle("is-on", x === p));
      tip.innerHTML = "";
      const b = document.createElement("b"); b.textContent = p.dataset.day; tip.appendChild(b);
      [["sw-1", "Raised", p.dataset.raised], ["sw-2", "Resolved", p.dataset.resolved]].forEach(r => {
        const s = document.createElement("span"); const i = document.createElement("i"); i.className = "sw " + r[0];
        s.appendChild(i); s.appendChild(document.createTextNode(r[1] + ": " + r[2])); tip.appendChild(s);
      });
      tip.hidden = false;
      const box = chart.getBoundingClientRect(), r = $(".cross", p).getBoundingClientRect();
      let left = r.left - box.left + 12;
      if (left + tip.offsetWidth > box.width) left = r.left - box.left - tip.offsetWidth - 12;
      tip.style.left = left + "px";
    };
    pts.forEach(p => { p.addEventListener("mouseenter", () => show(p)); p.addEventListener("click", () => show(p)); });
    chart.addEventListener("mouseleave", () => { tip.hidden = true; pts.forEach(x => x.classList.remove("is-on")); });
  });

  /* ---------- live alerts and pop-ups ---------- */
  const body = document.body;
  const popups = $("#popups");
  const bellDot = $("[data-unread]");
  const alertList = $("[data-alert-list]");
  const liveDot = $(".live");
  let last = parseInt(body.dataset.lastAlert || "0", 10);
  const soundToggle = $("[data-sound-toggle]");
  if (soundToggle) {
    soundToggle.checked = store.get("dt-sound") !== "off";
    soundToggle.addEventListener("change", () => store.set("dt-sound", soundToggle.checked ? "on" : "off"));
  }
  const desktopBtn = $("[data-desktop-alerts]");
  if (desktopBtn) {
    if (!("Notification" in window) || !window.isSecureContext) desktopBtn.hidden = true;
    else {
      const label = () => { desktopBtn.textContent = Notification.permission === "granted" ? "Desktop alerts on" : "Turn on desktop alerts"; };
      label();
      desktopBtn.addEventListener("click", () => Notification.requestPermission().then(label));
    }
  }
  let audio = null;
  const chime = (urgent) => {
    if (store.get("dt-sound") === "off") return;
    try {
      audio = audio || new (window.AudioContext || window.webkitAudioContext)();
      const notes = urgent ? [880, 660, 880] : [660, 880];
      notes.forEach((f, i) => {
        const o = audio.createOscillator(), g = audio.createGain(), t = audio.currentTime + i * 0.14;
        o.type = "sine"; o.frequency.value = f; o.connect(g); g.connect(audio.destination);
        g.gain.setValueAtTime(0.0001, t); g.gain.exponentialRampToValueAtTime(0.12, t + 0.02); g.gain.exponentialRampToValueAtTime(0.0001, t + 0.32);
        o.start(t); o.stop(t + 0.34);
      });
    } catch (e) {}
  };
  const KIND = {
    raised: ["New ticket", "circle-plus"], closed: ["Ticket closed", "circle-check"], resolved: ["Resolved", "check"],
    escalation: ["Escalation", "triangle-alert"], assigned: ["Assigned to you", "user-plus"], reply: ["New reply", "message-square"],
    note: ["Internal note", "lock"], mention: ["You were mentioned", "message-square"], reopened: ["Reopened", "rotate-ccw"],
    transferred: ["Transferred", "arrow-right-left"], priority: ["Priority changed", "flag"], hold: ["On hold", "pause"],
    started: ["Work started", "play"], cancelled: ["Cancelled", "x"], amc: ["AMC renewal", "wrench"], insurance: ["Insurance", "shield-check"], vendor: ["Vendor", "wrench"],
  };
  const dismiss = (el) => { el.classList.add("is-leaving"); setTimeout(() => el.remove(), 260); };
  const popup = (n) => {
    const [label, ic] = KIND[n.kind] || ["Update", "bell"];
    const el = document.createElement("div");
    el.className = `popup k-${n.kind}${n.urgent ? " is-urgent" : ""}`;
    el.setAttribute("role", n.urgent ? "alert" : "status");
    el.innerHTML = `<span class="popup-ic">${icon(ic)}</span><div><span class="popup-kind">${esc(label)}${n.priority ? " · " + esc(n.priority) : ""}</span><b>${esc(n.title)}</b>${n.body ? `<p>${esc(n.body)}</p>` : ""}<a class="btn btn-s" href="${esc(n.url)}">Open${n.number ? " " + esc(n.number) : ""}</a></div><button class="popup-x" type="button" aria-label="Dismiss">${icon("x")}</button><span class="popup-life"></span>`;
    $(".popup-x", el).addEventListener("click", () => dismiss(el));
    const life = $(".popup-life", el);
    if (!n.urgent) life.addEventListener("animationend", () => dismiss(el));
    popups.appendChild(el);
    while (popups.children.length > 4) popups.firstElementChild.remove();
  };
  const desktop = (n) => {
    if (!("Notification" in window) || Notification.permission !== "granted" || document.visibilityState === "visible") return;
    try { const d = new Notification(n.title, { body: n.body, tag: "dt-" + n.id }); d.onclick = () => { window.focus(); window.location = n.url; }; } catch (e) {}
  };
  const addToBell = (n) => {
    if (!alertList) return;
    const empty = $(".empty-s", alertList); if (empty) empty.remove();
    const a = document.createElement("a");
    a.className = `alert-row unread${n.urgent ? " urgent" : ""}`; a.href = n.url;
    a.innerHTML = `<span class="k k-${esc(n.kind)}" aria-hidden="true"></span><span>${esc(n.title)}</span><small>now</small>`;
    alertList.prepend(a);
  };
  const POP_KINDS = ["raised", "closed", "escalation", "assigned", "mention", "reopened", "amc", "insurance", "backupfail", "backuplate", "signinlock"];
  const poll = () => {
    if (document.visibilityState !== "visible" && !("Notification" in window && Notification.permission === "granted")) return;
    fetch("/api/live/?after=" + last, { credentials: "same-origin", headers: { "X-Requested-With": "fetch" } })
      .then(r => { if (!r.ok) throw r.status; return r.json(); })
      .then(d => {
        if (liveDot) liveDot.classList.remove("is-off");
        if (bellDot) {
          const before = bellDot.textContent;
          bellDot.textContent = d.unread; bellDot.hidden = !d.unread;
          if (String(d.unread) !== before && d.unread) { bellDot.classList.remove("is-bump"); void bellDot.offsetWidth; bellDot.classList.add("is-bump"); }
        }
        let sound = false, urgent = false;
        d.items.forEach(n => {
          last = Math.max(last, n.id);
          addToBell(n);
          if (body.dataset.popups && (POP_KINDS.includes(n.kind) || n.urgent)) {
            popup(n); desktop(n);
            if (n.kind === "raised" || n.urgent) { sound = true; urgent = urgent || n.urgent; }
          }
        });
        last = Math.max(last, d.last || 0);
        if (sound) chime(urgent);
      })
      .catch(() => { if (liveDot) liveDot.classList.add("is-off"); });
  };
  // lists and boards refresh every 5 minutes so countdowns stay honest, unless someone is busy on the page
  if ($(".sla") && !$("[data-raise]") && !$("[data-composer]") && !$("[data-board-form]")) {
    setInterval(() => {
      if (drawer.hidden && lb.hidden && !$("dialog[open]") && document.visibilityState === "visible") window.location.reload();
    }, 300000);
  }
  if (body.dataset.lastAlert !== undefined && $("#popups")) {
    let sseRunning = false;
    const connectSSE = () => {
      if (!window.EventSource) return false;
      try {
        const es = new EventSource("/api/live/stream/?after=" + last);
        es.addEventListener("alert", e => {
          try {
            const d = JSON.parse(e.data);
            if (liveDot) liveDot.classList.remove("is-off");
            if (dot) { dot.textContent = d.unread; dot.hidden = !d.unread; }
            let sound = false, urgent = false;
            (d.items || []).forEach(n => {
              if (n.id > last) {
                popup(n); desktop(n);
                if (n.kind === "raised" || n.urgent) { sound = true; urgent = urgent || n.urgent; }
              }
            });
            last = Math.max(last, d.last || 0);
            if (sound) chime(urgent);
          } catch (_) {}
        });
        es.onerror = () => {
          es.close();
          setTimeout(connectSSE, 3500);
        };
        sseRunning = true;
        return true;
      } catch (_) {
        return false;
      }
    };
    if (!connectSSE()) {
      setInterval(poll, 15000);
    }
    document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") poll(); });
  }
  // ---- Message templates: channel tabs, placeholder chips, live preview -------------
  $$("[data-confirm]").forEach(b => b.addEventListener("click", e => { if (!window.confirm(b.dataset.confirm)) e.preventDefault(); }));
  const tplRoot = $("[data-tpl]");
  if (tplRoot) {
    const sample = JSON.parse(tplRoot.dataset.sample || "{}");
    const KEYS = Object.keys(sample);
    const fill = (text) => {
      const out = [];
      String(text || "").split("\n").forEach(line => {
        const keys = (line.match(/\{(\w+)\}/g) || []).map(k => k.slice(1, -1)).filter(k => KEYS.includes(k));
        if (keys.length && keys.every(k => !String(sample[k] || "").trim())) return;
        out.push(line.replace(/\{(\w+)\}/g, (m, k) => KEYS.includes(k) ? (sample[k] || "") : m));
      });
      return out.join("\n").replace(/\n{3,}/g, "\n\n").trim();
    };
    const wa = (t) => esc(t).replace(/\*([^*\n]+)\*/g, "<b>$1</b>").replace(/_([^_\n]+)_/g, "<i>$1</i>");
    let lastField = null;
    const update = (pane) => {
      const body = $('[data-tpl-field="body"]', pane), subj = $('[data-tpl-field="subject"]', pane);
      const limit = +pane.dataset.limit || 0;
      let text = fill(body.value);
      const count = $("[data-tpl-count]", pane);
      if (limit) {
        count.textContent = `${text.length} of ${limit} characters with the sample filled in${text.length > limit ? ". The end will be cut off" : ""}. SMS sends 160 characters per part.`;
        count.classList.toggle("bad-text", text.length > limit);
        text = text.slice(0, limit);
      } else { count.textContent = ""; }
      const pv = $("[data-pv-body]", pane);
      if (pv.hasAttribute("data-wa")) pv.innerHTML = wa(text); else pv.textContent = text;
      if (subj) $("[data-pv-subject]", pane).textContent = fill(subj.value).replace(/\n/g, " ");
    };
    $$("[data-tpl-pane]").forEach(pane => {
      $$("[data-tpl-field]", pane).forEach(f => {
        f.addEventListener("input", () => update(pane));
        f.addEventListener("focus", () => { lastField = f; });
      });
      update(pane);
    });
    $$("[data-tpl-tab]").forEach(tab => tab.addEventListener("click", () => {
      $$("[data-tpl-tab]").forEach(t => t.setAttribute("aria-selected", String(t === tab)));
      $$("[data-tpl-pane]").forEach(p => { p.hidden = p.dataset.tplPane !== tab.dataset.tplTab; });
      lastField = null;
    }));
    $$("[data-insert]").forEach(chip => chip.addEventListener("click", () => {
      const pane = $$("[data-tpl-pane]").find(p => !p.hidden);
      const f = (lastField && pane.contains(lastField)) ? lastField : $('[data-tpl-field="body"]', pane);
      const token = `{${chip.dataset.insert}}`;
      const a = f.selectionStart ?? f.value.length, b = f.selectionEnd ?? f.value.length;
      f.value = f.value.slice(0, a) + token + f.value.slice(b);
      f.focus(); f.selectionStart = f.selectionEnd = a + token.length;
      update(pane);
    }));
  }
  // ---- Backups page: follow the running task, show only the schedule fields that apply -------------
  const jobBox = $("[data-job]");
  if (jobBox) {
    const step = $("[data-job-step]", jobBox), pct = $("[data-job-pct]", jobBox), bar = $("[data-job-bar]", jobBox);
    const follow = () => fetch(`/settings/backups/jobs/${jobBox.dataset.job}.json`, {cache: "no-store"})
      .then(r => r.ok ? r.json() : Promise.reject())
      .then(j => {
        step.textContent = j.status === "failed" ? `Failed: ${j.message}` : (j.status === "done" ? (j.message || j.step) : j.step);
        pct.textContent = `${j.percent || 0}%`;
        bar.style.width = `${Math.max(3, j.percent || 0)}%`;
        if (j.status === "done" || j.status === "failed") {
          jobBox.classList.add(j.status === "done" ? "is-done" : "is-bad");
          setTimeout(() => location.reload(), 2500);
        } else setTimeout(follow, 1500);
      })
      .catch(() => setTimeout(follow, 4000));
    follow();
  }
  $$("[data-freq-group]").forEach(g => {
    const sel = $("select[name=frequency]", g);
    const show = () => $$("[data-freq-show]", g).forEach(el => { el.hidden = el.dataset.freqShow !== sel.value; });
    sel.addEventListener("change", show); show();
  });

  /* ---------- bulk selection & operations in ticket lists ---------- */
  const bulkBar = $("[data-bulk-bar]");
  if (bulkBar) {
    const selectAll = $("[data-bulk-select-all]");
    const checkboxes = $$("[data-bulk-ticket]");
    const countEl = $("[data-bulk-count]", bulkBar);
    const clearBtn = $("[data-bulk-clear]", bulkBar);
    const ticketsInput = $("[data-bulk-tickets-input]", bulkBar);

    const actionSel = $("[data-bulk-action]", bulkBar);
    const personSel = $("[data-bulk-assignee]", bulkBar);
    // "Assign to": show the people box, and grey out anyone who cannot take every selected ticket.
    const syncPeople = () => {
      if (!personSel) return;
      const on = actionSel.value === "assign_to";
      personSel.hidden = !on; personSel.required = on;
      if (!on) return;
      const picked = Array.from(checkboxes).filter(cb => cb.checked);
      let any = false;
      Array.from(personSel.options).forEach(o => {
        if (!o.dataset.tokens) return;
        const tokens = o.dataset.tokens.split(" ");
        const ok = picked.every(cb => tokens.includes(cb.dataset.dept + ":*") || tokens.includes(cb.dataset.dept + ":" + cb.dataset.centre));
        o.disabled = !ok;
        if (ok) any = true; else if (o.selected) personSel.value = "";
      });
      personSel.options[0].textContent = any ? "Choose person..." : "No one covers all selected";
    };
    if (actionSel) actionSel.addEventListener("change", syncPeople);

    const updateBulkBar = () => {
      const selected = Array.from(checkboxes).filter(cb => cb.checked).map(cb => cb.value);
      syncPeople();
      if (countEl) countEl.textContent = selected.length;
      if (ticketsInput) ticketsInput.value = selected.join(",");
      bulkBar.hidden = selected.length === 0;
      if (selectAll) {
        selectAll.checked = checkboxes.length > 0 && selected.length === checkboxes.length;
        selectAll.indeterminate = selected.length > 0 && selected.length < checkboxes.length;
      }
    };

    if (selectAll) {
      selectAll.addEventListener("change", () => {
        checkboxes.forEach(cb => { cb.checked = selectAll.checked; });
        updateBulkBar();
      });
    }

    checkboxes.forEach(cb => cb.addEventListener("change", updateBulkBar));

    if (clearBtn) {
      clearBtn.addEventListener("click", () => {
        checkboxes.forEach(cb => { cb.checked = false; });
        updateBulkBar();
      });
    }
  }

  /* ---------- PWA Service Worker registration ---------- */
  if ("serviceWorker" in navigator) {
    window.addEventListener("load", () => {
      navigator.serviceWorker.register("/sw.js").catch(() => {});
    });
  }
})();
