window.MadarUI = (() => {
  "use strict";
  const $ = (id) => document.getElementById(id),
    E = (v) =>
      String(v ?? "").replace(
        /[&<>"']/g,
        (c) =>
          ({
            "&": "&amp;",
            "<": "&lt;",
            ">": "&gt;",
            '"': "&quot;",
            "'": "&#39;",
          })[c],
      );
  const icon = (name, cls = "") =>
    `<svg class="icon ${E(cls)}" viewBox="0 0 24 24" aria-hidden="true" focusable="false">${window.MadarIcons?.[name] || window.MadarIcons?.circle || ""}</svg>`;
  // Tolerant Arabic/Latin search folding, mirroring text_search.py on the
  // server: أإآ→ا, ة→ه, ى→ي, diacritics/tatweel removed, Arabic-Indic
  // digits folded, Latin case folded. Matching only; display untouched.
  const normSearch = (v) =>
    String(v ?? "")
      .replace(/[\u0640\u064B-\u065F\u0670]/g, "")
      .replace(/[أإآ]/g, "ا")
      .replace(/ة/g, "ه")
      .replace(/ى/g, "ي")
      .replace(/[٠-٩]/g, (d) => String(d.charCodeAt(0) - 0x660))
      .replace(/[۰-۹]/g, (d) => String(d.charCodeAt(0) - 0x6f0))
      .toLowerCase();
  window.MadarSearchNorm = normSearch;
  const { groupInfo, groups, routeEnglish, en, compressLogo } = window.MadarUIData;
  let enKeysByLength = Object.keys(en)
    .filter((k) => k.length >= 3)
    .sort((a, b) => b.length - a.length);
  const originals = new WeakMap(),
    formatters = new Map();
  let loadingView = false;
  let bridge = null,
    locale = "ar",
    epoch = 0,
    sequence = 0,
    counters = new Map(),
    grids = new Map(),
    pendingPreference = {},
    preferenceTimer = null,
    saving = false,
    viewTimer = null,
    rendering = false,
    drafts = [],
    dialogGrid = null,
    previewView = null,
    previewInit = false;
  const loadedViews = new Map(),
    readonlyFlight = new Map();
  const text = (v) => (locale === "en" ? en[v] || v : v);
  // Speed: heavy optional bundles load on first use, not on the login
  // screen (i18n dictionaries ~285KB, help bot ~51KB, employee form
  // ~28KB raw). Each loads once; failures keep the existing fallbacks.
  const lazyScripts = new Map();
  const loadScriptOnce = (src) => {
    if (!lazyScripts.has(src))
      lazyScripts.set(src, new Promise((resolve, reject) => {
        const el = document.createElement("script");
        el.src = src; el.defer = true;
        el.onload = resolve;
        el.onerror = () => { lazyScripts.delete(src); reject(new Error(src)); };
        document.head.append(el);
      }));
    return lazyScripts.get(src);
  };
  let i18nReady = null;
  const ensureI18n = () => {
    if (window.MadarI18nLoaded) return Promise.resolve();
    if (!i18nReady)
      i18nReady = (async () => {
        for (const src of ["/static/i18n-1.js?v=hrmgr1", "/static/i18n-2.js?v=i18n1", "/static/i18n-3.js?v=i18n1"])
          await loadScriptOnce(src);
        Object.assign(en, window.MadarI18n || {});
        enKeysByLength = Object.keys(en).filter((k) => k.length >= 3).sort((a, b) => b.length - a.length);
        window.MadarI18nLoaded = true;
      })().catch((e) => { i18nReady = null; throw e; });
    return i18nReady;
  };
  const ensureHelpBot = () => window.MadarHelpBot ? Promise.resolve() : loadScriptOnce("/static/help-bot.js?v=firstuser1");
  const ensureEmployeeForm = () => window.EmployeeForm ? Promise.resolve() : loadScriptOnce("/static/employee-form.js?v=hints1");
  let idlePreloaded = false;
  const preloadIdleBundles = () => {
    if (idlePreloaded || !state()) return;
    idlePreloaded = true;
    const run = () => { ensureEmployeeForm().catch(() => {}); ensureHelpBot().catch(() => {}); };
    if (window.requestIdleCallback) requestIdleCallback(run, { timeout: 4000 });
    else setTimeout(run, 1500);
  };
  const area = (p) =>
    Object.keys(groups).find((k) => groups[k].includes(p)) || "hr";
  const state = () => bridge?.state();
  const prefs = () =>
    state()?.ui_preferences?.values || {
      locale,
      density: "comfortable",
      grids: {},
      widget_order: [],
    };
  const hash = (v) => {
    let h = 2166136261;
    for (const c of v) h = Math.imul(h ^ c.charCodeAt(0), 16777619);
    return (h >>> 0).toString(36);
  };
  const plain = (h) => {
    const el = document.createElement("div");
    el.innerHTML = String(h ?? "");
    return (el.textContent || "").trim();
  };
  const formatter = (currency = false) => {
    const key =
      locale + "/latn/" + currency;
    if (!formatters.has(key))
      formatters.set(
        key,
        new Intl.NumberFormat(
          locale === "en"
            ? "en-SA"
            : "ar-SA-u-nu-latn",
          currency
            ? { style: "currency", currency: "SAR", maximumFractionDigits: 2 }
            : {},
        ),
      );
    return formatters.get(key);
  };
  const number = (v) => formatter().format(v);
  const money = (v) => formatter(true).format(v / 100);
  function title(p) {
    return locale === "en"
      ? routeEnglish[p] || bridge?.titles()?.[p] || p
      : bridge?.titles()?.[p] || p;
  }
  function notify(message, error = false) {
    bridge?.message(text(message));
    $("message")?.setAttribute("data-kind", error ? "error" : "success");
  }
  function announce(message) {
    let n = $("uiAnnounce");
    if (!n) {
      n = document.createElement("div");
      n.id = "uiAnnounce";
      n.className = "sr-only";
      n.setAttribute("role", "status");
      n.setAttribute("aria-live", "polite");
      document.body.append(n);
    }
    n.textContent = message;
  }
  function badge(value) {
    const labels = {
      pending: "قيد المراجعة",
      approved: "معتمد",
      rejected: "مرفوض",
      draft: "مسودة",
      reviewed: "تمت المراجعة",
      open: "مفتوحة",
      progress: "قيد التنفيذ",
      submitted: "مرسلة للمراجعة",
      closed: "مغلقة",
      completed: "مكتمل",
      cancelled: "ملغاة",
      superseded: "نسخة سابقة",
      active: "نشط",
      overdue: "متأخر",
    };
    const symbols = {
      approved: "check",
      active: "check",
      rejected: "x",
      cancelled: "x",
      pending: "clock",
      draft: "file-text",
      completed: "circle-check",
      closed: "circle-check",
      overdue: "circle-alert",
    };
    return `<span class="status-badge" data-status="${E(value)}">${icon(symbols[value] || "circle")}${E(text(labels[value] || value))}</span>`;
  }
  function skeleton() {
    return `<div class="skeleton-panel" role="status" aria-label="${locale === "en" ? "Loading" : "جارٍ التحميل"}"><span class="skeleton"></span><span class="skeleton"></span><span class="skeleton"></span></div>`;
  }
  function empty(
    label = "لا توجد سجلات",
    detail = "غيّر الفلاتر أو أضف أول سجل من النموذج المتاح.",
  ) {
    return `<div class="empty">${icon("inbox")}<strong>${E(text(label))}</strong><span>${E(text(detail))}</span></div>`;
  }
  /* --- Owner directive 2026-12-29: explanations live ONLY behind a
     small "!" hint button next to the heading/field. hintify() is the
     single mechanism: it moves every long descriptive paragraph in a
     rendered root into a hint on its section heading (merging several
     paragraphs of one section into one hint) and removes the visible
     paragraph. Kept visible by design: headings, fields, error/success
     messages, short status/empty lines, data (grids, record cards,
     workbench figures, calendars, user content), essential short
     steps (MFA setup, welcome/help guides the user opens), and the
     payroll next-step status line. --- */
  const hintLabel = () => (locale === "en" ? "Explanation" : "شرح");
  function hintHTML(body) {
    return `<button type="button" class="hint-btn" data-hint="${E(body)}" aria-label="${hintLabel()}" aria-expanded="false">!</button>`;
  }
  function translateHint(body) {
    if (locale !== "en" || !/[\u0600-\u06FF]/.test(body)) return body;
    if (en[body]) return en[body];
    let out = body;
    for (const key of enKeysByLength)
      if (out.includes(key)) out = out.split(key).join(en[key]);
    return out;
  }
  let hintPop = null,
    hintAnchorBtn = null,
    hintListenersReady = false,
    hintifying = false;
  function closeHint(refocus = false) {
    hintPop?.remove();
    hintPop = null;
    if (hintAnchorBtn) {
      hintAnchorBtn.setAttribute("aria-expanded", "false");
      if (refocus && hintAnchorBtn.isConnected) hintAnchorBtn.focus();
      hintAnchorBtn = null;
    }
  }
  function toggleHint(btn) {
    if (hintAnchorBtn === btn) return closeHint();
    closeHint();
    const pop = document.createElement("div");
    pop.className = "hint-pop";
    pop.setAttribute("role", "note");
    pop.setAttribute("aria-label", hintLabel());
    pop.textContent = translateHint(btn.dataset.hint || "");
    document.body.append(pop);
    hintPop = pop;
    hintAnchorBtn = btn;
    btn.setAttribute("aria-expanded", "true");
    const r = btn.getBoundingClientRect(),
      w = Math.min(320, window.innerWidth - 24);
    pop.style.width = w + "px";
    const rtl = document.documentElement.dir !== "ltr";
    let left = rtl ? r.right - w : r.left;
    left = Math.max(12, Math.min(left, window.innerWidth - w - 12));
    pop.style.left = left + "px";
    const below = r.bottom + 8,
      popH = pop.offsetHeight;
    pop.style.top =
      (below + popH > window.innerHeight - 12 && r.top - popH - 8 > 12
        ? r.top - popH - 8
        : below) + "px";
  }
  function ensureHintListeners() {
    if (hintListenersReady) return;
    hintListenersReady = true;
    document.addEventListener(
      "click",
      (e) => {
        const btn = e.target.closest?.(".hint-btn");
        if (btn) {
          e.preventDefault();
          e.stopPropagation();
          toggleHint(btn);
          return;
        }
        if (hintPop && !e.target.closest?.(".hint-pop")) closeHint();
      },
      true,
    );
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && hintPop) {
        e.preventDefault();
        closeHint(true);
      }
    });
    window.addEventListener("resize", () => closeHint());
  }
  const HINT_SKIP =
    "[data-user-content],.data-grid,.record-card,.activity-list,.grid-cell,table,.print-letterhead,#message,.field-error,[role=alert],[role=status],.demo-banner,.preview-banner,.employee-card,.metric-tile,.workbench-item,.calendar-strip,.workflow-board,.workflow-item,.welcome-guide,.help-guide,.mfa-steps,.payroll-warnings,.login-quote,.hint-pop,.hint-btn";
  const HINT_STATUS =
    /^(لا توجد|لا يوجد|لا اعتمادات|لا كشوف|لم يُحدد|لم يتم|آخر فحص|المستلم:|حالة |No |Nothing|Last check)/;
  function hintAnchorFor(el) {
    const label = el.closest("label");
    if (label) return label;
    let node = el;
    while (node && node !== document.body) {
      const panel = node.closest?.(
        ".workspace-panel,section,form,details,article,li,.empty,.grid-empty,.login-panel,.login-intro,.first-step",
      );
      if (!panel) return null;
      const heading = panel.querySelector(
        ":scope > .panel-heading h3,:scope > h1,:scope > h2,:scope > h3,:scope > h4,:scope > summary,:scope > strong,:scope > .record-title,:scope > div > strong",
      );
      if (heading && !heading.contains(el)) return heading;
      node = panel.parentElement;
    }
    return null;
  }
  function attachHint(anchor, body) {
    if (!anchor || !body) return false;
    const existing = anchor.querySelector(":scope > .hint-btn[data-hint-auto]");
    if (existing) {
      if (!existing.dataset.hint.includes(body))
        existing.dataset.hint += "\n\n" + body;
      return true;
    }
    const tpl = document.createElement("template");
    tpl.innerHTML = hintHTML(body);
    const btn = tpl.content.firstElementChild;
    btn.dataset.hintAuto = "true";
    if (anchor.tagName === "LABEL") {
      const field = anchor.querySelector("input,select,textarea");
      if (field) field.before(btn);
      else anchor.append(btn);
    } else anchor.append(" ", btn);
    return true;
  }
  function hintify(root) {
    if (!root || hintifying) return 0;
    ensureHintListeners();
    hintifying = true;
    let moved = 0;
    try {
      const candidates = root.querySelectorAll(
        "p,div.muted,span.muted,small.muted,.empty > span,.grid-empty > span,.payroll-steps small,details.payroll-optional > summary small,.login-features small,.login-intro > p,.login-panel-heading > p,.login-security,.mfa-options > p,small[data-role-hint]",
      );
      for (const el of [...candidates]) {
        if (!el.isConnected || el.closest(HINT_SKIP)) continue;
        if (
          el.classList.contains("employee-number") ||
          el.classList.contains("employee-title") ||
          el.classList.contains("payroll-next") ||
          el.classList.contains("field-error")
        )
          continue;
        if (el.querySelector("a[href],button,input,select,textarea")) continue;
        const body = (el.textContent || "").trim().replace(/\s+/g, " ");
        const isDetail =
          el.matches(".empty > span,.grid-empty > span") ||
          el.classList.contains("muted") ||
          el.tagName === "SMALL";
        if (body.length <= (isDetail ? 30 : 45)) continue;
        if (!isDetail && HINT_STATUS.test(body)) continue;
        const anchor = hintAnchorFor(el);
        if (anchor && attachHint(anchor, body)) {
          el.remove();
          moved++;
        } else if (!anchor) {
          const tpl = document.createElement("template");
          tpl.innerHTML = hintHTML(body);
          el.replaceWith(tpl.content.firstElementChild);
          moved++;
        }
      }
    } finally {
      hintifying = false;
    }
    return moved;
  }
  function translatedDOM(root) {
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    const nodes = [];
    while (walker.nextNode()) nodes.push(walker.currentNode);
    for (const n of nodes) {
      if (n.parentElement?.closest("script,style,code,[data-user-content]"))
        continue;
      const option = n.parentElement?.closest("option");
      if (
        option &&
        option.value &&
        option.closest("select")?.name === "employee"
      )
        continue;
      if (locale !== "en") {
        if (originals.has(n)) n.textContent = originals.get(n);
        continue;
      }
      const raw = n.textContent,
        trim = raw.trim();
      if (en[trim]) {
        originals.set(n, raw);
        n.textContent = raw.replace(trim, en[trim]);
      } else if (/[\u0600-\u06FF]/.test(raw)) {
        // Composed strings (labels with numbers/names interpolated):
        // translate the known Arabic parts, leave names/numbers as-is.
        let out = raw;
        for (const key of enKeysByLength)
          if (out.includes(key)) out = out.split(key).join(en[key]);
        if (out !== raw) {
          originals.set(n, raw);
          n.textContent = out;
        }
      }
    }
    for (const el of root.querySelectorAll(
      "[placeholder],[aria-label],[title]",
    ))
      for (const attr of ["placeholder", "aria-label", "title"]) {
        const current = el.getAttribute(attr);
        if (locale === "en" && en[current]) {
          if (!el.dataset["original" + attr.replace(/-/g, "")])
            el.dataset["original" + attr.replace(/-/g, "")] = current;
          el.setAttribute(attr, en[current]);
        } else if (
          locale !== "en" &&
          el.dataset["original" + attr.replace(/-/g, "")]
        )
          el.setAttribute(
            attr,
            el.dataset["original" + attr.replace(/-/g, "")],
          );
      }
  }
  function draftCapture() {
    return [...document.querySelectorAll("#content form[id]")].map((f) => ({
      id: f.id,
      dirty: f.dataset.dirty === "true",
      fields: [...f.elements]
        .filter((e) => e.name && !["submit", "button"].includes(e.type))
        .map((e) => ({
          name: e.name,
          value: e.value,
          checked: e.checked,
          type: e.type,
          files: e.type === "file" ? [...e.files] : null,
        })),
    }));
  }
  function restoreDrafts() {
    for (const d of drafts) {
      const f = $(d.id);
      if (!f) continue;
      for (const v of d.fields) {
        const e = f.elements.namedItem(v.name);
        if (!e || typeof e.value === "undefined") continue;
        try {
          if (v.type === "file" && v.files?.length) {
            const dt = new DataTransfer();
            v.files.forEach((x) => dt.items.add(x));
            e.files = dt.files;
          } else if (v.type === "checkbox" || v.type === "radio")
            e.checked = v.checked;
          else e.value = v.value;
        } catch {}
      }
      if (d.dirty) f.dataset.dirty = "true";
    }
    drafts = [];
  }
  function hasUnsaved() {
    return !!document.querySelector("#content form[data-dirty=true]");
  }
  function mayNavigate() {
    return (
      !hasUnsaved() ||
      confirm(
        locale === "en"
          ? "You have unsaved changes. Leave this page?"
          : "لديك تعديلات غير محفوظة. هل تريد مغادرة الصفحة؟",
      )
    );
  }
  function navigate(p) {
    // A page hidden from the menu (e.g. saas while subscriptions are
    // disabled) stays reachable when it is in allowed_pages; the
    // server still guards every route/section behind it.
    const found =
      (state()?.allowed_pages || []).includes(p) ||
      [...$("nav").querySelectorAll("button")].some(
        (b) => (b.dataset.page || b.dataset.restricted) === p,
      );
    if (!found || !mayNavigate()) return;
    drafts = [];
    bridge.navigate(p);
  }
  // Role preview (admin only, view-only): swapping allowed_pages/persona
  // rebuilds the sidebar, workspace services, search and shortcuts from
  // that role's effective pages. Real permissions never change; the
  // server still sees the admin. Executive board = full admin view.
  function previewInfo() {
    const s = state();
    if (!previewView || !s?.preview_roles?.[previewView]) return null;
    return s.preview_roles[previewView];
  }
  function applyPreview() {
    if (!previewInit && state()?.preview_roles) {
      previewInit = true;
      const saved = state().ui_preferences?.values?.dashboard;
      if (saved && saved !== "executive" && state().preview_roles[saved])
        previewView = saved;
    }
    const info = previewInfo();
    if (!info) return;
    state().allowed_pages = [...info.pages];
    state().menu_pages = [...(info.menu_pages || info.pages)];
    state().persona = info.role;
    state().persona_label = info.label;
  }
  function ensurePreviewBanner() {
    let banner = $("previewBanner");
    const info = previewInfo();
    if (!info) {
      banner?.remove();
      document.body.classList.remove("role-preview");
      return;
    }
    if (!banner) {
      banner = document.createElement("div");
      banner.id = "previewBanner";
      banner.className = "preview-banner";
      banner.setAttribute("role", "status");
      document.body.append(banner);
    }
    document.body.classList.add("role-preview");
    const label =
      locale === "en"
        ? { employee: "Employee", supervisor: "Supervisor", manager: "Manager", hr: "Human resources", finance: "Finance", it: "IT administration" }[info.role] || info.label
        : info.label;
    banner.innerHTML = `${icon("user-round")}<span>${locale === "en" ? "You are previewing as" : "أنت تعاين كـ"} <strong>${E(label)}</strong> · ${number((info.menu_pages || info.pages).length)} ${locale === "en" ? "pages — view only, your permissions are unchanged" : "صفحة — معاينة فقط، صلاحياتك لم تتغير"}</span><button type="button" data-exit-preview>${locale === "en" ? "Exit preview" : "خروج من المعاينة"}</button>`;
    banner.querySelector("[data-exit-preview]").onclick = exitPreview;
  }
  async function exitPreview() {
    if (!previewView) return;
    previewView = null;
    const s = state();
    if (s?.preview_roles?.executive) {
      s.allowed_pages = [...s.preview_roles.executive.pages];
      s.menu_pages = [...(s.preview_roles.executive.menu_pages || s.preview_roles.executive.pages)];
      s.persona = "admin";
    }
    ensurePreviewBanner();
    try {
      const r = await bridge.api("ui/dashboard", { view: "executive" });
      if (state()) {
        state().ui_dashboard = r.id;
        state().ui_preferences.values.dashboard = "executive";
        queuePreference({ dashboard: "executive" });
      }
    } catch (err) {
      notify(err.message, true);
    }
    dashboardKey = "";
    bridge.navigate("home");
    bridge.render();
  }
  function requestRender() {
    if (!state()) return;
    if (bridge.page() === "employees" && $("employeeCards")) {
      loadDirectory();
      return;
    }
    drafts = draftCapture();
    const active = document.activeElement;
    const focus = active?.dataset.gridSearch
      ? {
          key: active.dataset.gridSearch,
          start: active.selectionStart,
          end: active.selectionEnd,
        }
      : null;
    bridge.render();
    queueMicrotask(() => {
      restoreDrafts();
      if (focus) {
        const el = [...document.querySelectorAll("[data-grid-search]")].find(
          (e) => e.dataset.gridSearch === focus.key,
        );
        if (el) {
          el.focus({ preventScroll: true });
          try {
            el.setSelectionRange(focus.start, focus.end);
          } catch {}
        }
      }
    });
  }
  function queuePreference(patch) {
    pendingPreference = { ...pendingPreference, ...patch };
    clearTimeout(preferenceTimer);
    preferenceTimer = setTimeout(flushPreferences, 450);
  }
  async function flushPreferences() {
    if (saving || !state() || !Object.keys(pendingPreference).length) return;
    saving = true;
    const patch = pendingPreference;
    pendingPreference = {};
    const version = bridge.version();
    try {
      const r = await bridge.api("ui/preferences", {
        revision: state().ui_preferences.revision,
        patch,
      });
      if (version === bridge.version() && state()) {
        state().ui_preferences.revision = r.id.revision;
        state().ui_preferences.values = {
          ...r.id.values,
          ...pendingPreference,
        };
        announce(
          locale === "en" ? "Display preferences saved" : "حُفظت تفضيلات العرض",
        );
      }
    } catch (e) {
      if (version === bridge.version() && state()) notify(e.message, true);
    } finally {
      saving = false;
      if (Object.keys(pendingPreference).length)
        preferenceTimer = setTimeout(flushPreferences, 100);
    }
  }
  function gridPreference(key) {
    return {
      size: 25,
      page: 0,
      sort: -1,
      direction: "asc",
      hidden: [],
      search: "",
      ...(prefs().grids?.[key] || {}),
    };
  }
  function saveGrid(key, patch) {
    const all = { ...(prefs().grids || {}) };
    all[key] = { ...gridPreference(key), ...patch };
    if (Object.keys(all).length > 80) delete all[Object.keys(all)[0]];
    state().ui_preferences.values.grids = all;
    queuePreference({ grids: all });
  }
  function records(headers, rows, opts = {}) {
    const p = bridge.page(),
      signature = hash(headers.join("|")),
      count = counters.get(signature) || 0;
    counters.set(signature, count + 1);
    const slot = p === "employees" || p === "reports" ? 0 : count,
      key = opts.key || `${p}/${signature}/${slot}`,
      id = "mg" + ++sequence;
    const entry = { id, key, headers, rows, opts };
    grids.set(id, entry);
    return gridHTML(entry);
  }
  function gridHTML(g) {
    const { headers, rows, opts, key, id } = g,
      p = gridPreference(key),
      visible = headers.map((_, i) => i).filter((i) => !p.hidden.includes(i));
    if (!visible.length) visible.push(0);
    const actionIndex = headers.indexOf("الإجراء"),
      titleIndex =
        opts.titleIndex ??
        (headers.includes("الاسم") ? headers.indexOf("الاسم") : 0);
    let data = rows.map((r, index) => ({ row: r, index }));
    if (p.search && !opts.server) {
      const q = normSearch(p.search);
      data = data.filter((x) =>
        x.row.some(
          (v, i) => i !== actionIndex && normSearch(plain(v)).includes(q),
        ),
      );
    }
    if (
      !opts.server &&
      p.sort >= 0 &&
      p.sort < headers.length &&
      p.sort !== actionIndex
    ) {
      const collator = new Intl.Collator(locale, {
        numeric: true,
        sensitivity: "base",
      });
      data.sort(
        (a, b) =>
          collator.compare(plain(a.row[p.sort]), plain(b.row[p.sort])) *
          (p.direction === "desc" ? -1 : 1),
      );
    }
    const total = opts.server ? opts.total : data.length;
    const pages = Math.max(1, Math.ceil(total / p.size)),
      current = Math.max(0, Math.min(p.page, pages - 1)),
      slice = opts.server
        ? data
        : data.slice(current * p.size, (current + 1) * p.size);
    g.shown = slice.map((x) => x.index);
    g.filtered = data.map((x) => x.index);
    const columns = `2.25rem repeat(${visible.length},minmax(7.5rem,1fr))`,
      resource = resourceForGrid(g);
    return `<div class="data-grid" data-grid-id="${id}" data-grid-key="${E(key)}" style="--grid-columns:${columns}"><div class="grid-toolbar">${opts.server ? "" : `<input class="grid-search" data-grid-search="${E(key)}" aria-label="${E(text("ابحث في السجلات"))}" placeholder="${E(text("ابحث في السجلات"))}" value="${E(p.search)}">`}<span class="grid-count">${number(total)} ${locale === "en" ? "records" : "سجل"}<span data-selected-count></span></span><button data-grid-density type="button" title="${E(text("كثافة العرض"))}">${icon("list-filter")}<span class="tool-label">${text(prefs().density === "compact" ? "مضغوط" : "مريح")}</span></button><details class="grid-column-menu"><summary aria-label="${E(text("الأعمدة"))}" title="${E(text("الأعمدة"))}">${icon("columns-3")}</summary><div>${headers.map((h, i) => `<label><input type="checkbox" data-grid-column="${i}" ${visible.includes(i) ? "checked" : ""}>${E(text(h))}</label>`).join("")}</div></details>${resource ? `<button data-grid-export type="button" aria-label="${E(text("تصدير Excel"))}">${icon("file-spreadsheet")}<span class="tool-label">${text("تصدير Excel")}</span></button>` : ""}<button data-grid-print type="button" aria-label="${E(text("طباعة المعروض"))}">${icon("printer")}<span class="tool-label">${text("طباعة المعروض")}</span></button></div><div class="grid-table" role="table" aria-label="${E(
      headers
        .filter((_, i) => i !== actionIndex)
        .slice(0, 2)
        .map(text)
        .join(" / "),
    )}" aria-rowcount="${total + 1}" aria-colcount="${visible.length + 1}"><div class="grid-row grid-header" role="row"><div class="grid-selector" role="columnheader"><input type="checkbox" data-grid-all aria-label="${E(text("تحديد الكل"))}"></div>${visible.map((i) => `<div class="grid-cell" role="columnheader" aria-sort="${p.sort === i ? (p.direction === "asc" ? "ascending" : "descending") : "none"}">${i === actionIndex ? E(text(headers[i])) : `<button type="button" data-grid-sort="${i}">${E(text(headers[i]))}${icon("arrow-up-down")}</button>`}</div>`).join("")}</div>${slice.map(({ row, index }, n) => `<div class="grid-row" role="row" aria-rowindex="${current * p.size + n + 2}" data-row-index="${index}"><div class="grid-selector" role="cell"><input type="checkbox" data-grid-select="${index}" aria-label="${E((locale === "en" ? "Select " : "تحديد ") + plain(row[titleIndex]))}"></div>${visible.map((i) => `<div class="grid-cell ${/الأساسي|البدلات|الصافي|المبلغ|الإجمالي|التكلفة/.test(headers[i]) ? "grid-money" : ""}" role="cell" data-title="${i === titleIndex}" data-actions="${i === actionIndex}"><span class="mobile-label">${E(text(headers[i]))}</span><div>${cellHTML(row[i], headers[i])}${(i === actionIndex || (actionIndex < 0 && i === titleIndex)) && opts.actions ? `<div class="record-actions">${opts.actions(index)}</div>` : ""}</div></div>`).join("")}</div>`).join("")}</div>${!slice.length ? `<div class="grid-empty">${icon("inbox")}<strong>${text("لا توجد بيانات مطابقة")}</strong><span>${text(p.search ? "غيّر الفلاتر أو أضف أول سجل من النموذج المتاح." : "لا توجد سجلات بعد. أضف أول سجل من النموذج المتاح في هذه الصفحة.")}</span>${p.search ? `<button class="secondary" data-grid-reset>${text("إزالة الفلاتر")}</button>` : ""}</div>` : ""}<div class="grid-footer"><span>${total ? number(current * p.size + 1) : "0"}–${number(Math.min(total, (current + 1) * p.size))} ${locale === "en" ? "of" : "من"} ${number(total)}</span><label class="sr-only" for="${id}size">${locale === "en" ? "Rows per page" : "السجلات في الصفحة"}</label><select id="${id}size" data-grid-size>${[10, 25, 50, 100].map((n) => `<option ${n === p.size ? "selected" : ""} value="${n}">${number(n)} / ${locale === "en" ? "page" : "صفحة"}</option>`).join("")}</select><div class="grid-pagination"><button type="button" data-grid-page="${current - 1}" ${current === 0 ? "disabled" : ""} aria-label="${text("السابق")}">${icon(locale === "en" ? "chevron-left" : "chevron-right")}</button><span>${number(current + 1)} / ${number(pages)}</span><button type="button" data-grid-page="${current + 1}" ${current === pages - 1 ? "disabled" : ""} aria-label="${text("التالي")}">${icon(locale === "en" ? "chevron-right" : "chevron-left")}</button></div></div></div>`;
  }
  function cellHTML(value, label) {
    if (typeof value === "number")
      return `<span data-user-content>${E(number(value))}</span>`;
    const raw = String(value ?? "—");
    if (
      /التاريخ|البداية|النهاية|الموعد|تاريخ|^(من|إلى)$/.test(label) &&
      /^\d{4}-\d{2}-\d{2}$/.test(raw)
    ) {
      const date =
        prefs().date_style === "dmy" ? raw.split("-").reverse().join("/") : raw;
      return `<time datetime="${raw}" dir="ltr" data-user-content>${E(date)}</time>`;
    }
    return `<span data-user-content>${raw}</span>`;
  }
  function resourceForGrid(g) {
    const page = bridge.page();
    if (page === "employees" && g.headers.includes("الرقم الوظيفي"))
      return "employees";
    if (page === "contracts" && g.headers.includes("البداية"))
      return "contracts";
    if (page === "attendance" && g.headers.includes("الحضور"))
      return "attendance";
    if (page === "leave" && g.headers.includes("الأيام")) return "leave";
    if (page === "payroll" && g.headers.includes("الإجمالي الأولي"))
      return "payroll";
    return null;
  }
  function exportFields(resource, g) {
    if (g.opts.fields) return g.opts.fields;
    const common = {
      المعرف: "id",
      الموظف: "name",
      الاسم: "name",
      التاريخ: "day",
      الحضور: "arrival",
      الانصراف: "departure",
      النوع: "kind",
      البداية: "start",
      من: "start",
      النهاية: "end",
      إلى: "end",
      "رقم العقد": "reference",
      المرجع: "reference",
      الأيام: "days",
      الحالة: "status",
      الفترة: "period",
      الموظفون: "employees",
      "الإجمالي الأولي": "net",
      "الرقم الوظيفي": "number",
      القسم: "department",
      "الراتب الأساسي": "base",
      البدلات: "allowance",
    };
    return g.headers.map((label) => common[label] || null);
  }
  async function exportGrid(g) {
    const resource = resourceForGrid(g);
    if (!resource) return;
    const version = bridge.version(),
      p = gridPreference(g.key),
      fields = exportFields(resource, g),
      columns = fields.filter((key, i) => key && !p.hidden.includes(i));
    if (!columns.length) {
      notify(
        locale === "en"
          ? "Show at least one data column before exporting"
          : "أظهر عمود بيانات واحدًا على الأقل قبل التصدير",
        true,
      );
      return;
    }
    try {
      const ctl = new AbortController();
      const timer = setTimeout(() => ctl.abort(), 60000);
      let response;
      try {
        response = await fetch("/api/ui/export", {
        signal: ctl.signal,
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": state().csrf,
        },
        body: JSON.stringify({
          ...(g.opts.query || {}),
          columns,
          sort: fields[p.sort] || (resource === "payroll" ? "period" : "name"),
          direction: p.direction,
          resource,
          search: g.opts.server
            ? p.search
            : $("employeeSearch")?.value || p.search,
          status: resource === "employees" ? "active" : "all",
          department: $("departmentFilter")?.value || "",
        }),
        });
      } catch (e) {
        throw Error(text("تعذر تصدير Excel؛ تحقق من الاتصال ثم أعد المحاولة"));
      } finally { clearTimeout(timer); }
      if (response.status === 401) {
        bridge.clear();
        return;
      }
      if (!response.ok) throw Error((await response.json()).error);
      const blob = await response.blob();
      if (version !== bridge.version() || !state()) return;
      const url = URL.createObjectURL(blob),
        a = document.createElement("a");
      a.href = url;
      a.download = `madar-${resource}.xlsx`;
      a.click();
      notify(text("تم تصدير البيانات إلى Excel"));
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (e) {
      if (version === bridge.version()) notify(e.message, true);
    }
  }
  function printGrid(g) {
    const selection = [
        ...document.querySelectorAll(
          `[data-grid-id="${g.id}"] [data-grid-select]:checked`,
        ),
      ].map((e) => +e.dataset.gridSelect),
      indices = selection.length ? selection : g.shown,
      b = state().ui_brand;
    const p = gridPreference(g.key),
      visible = g.headers
        .map((_, i) => i)
        .filter((i) => !p.hidden.includes(i) && g.headers[i] !== "الإجراء");
    let el = $("uiPrintSurface");
    el?.remove();
    el = document.createElement("section");
    el.id = "uiPrintSurface";
    el.className = "print-surface";
    el.innerHTML = `<div class="print-letterhead">${b.has_logo ? `<img alt="" src="${E(b.logo_url)}">` : ""}<div><h1>${E(b.display_name)}</h1><p>${E(b.letterhead)}</p><h2>${E(title(bridge.page()))}</h2></div></div><p>${number(indices.length)} ${locale === "en" ? "visible / selected records" : "سجلًا معروضًا / محددًا"}</p><div class="grid-table" role="table"><div class="grid-row grid-header" style="--grid-columns:repeat(${visible.length},minmax(0,1fr))">${visible.map((i) => `<div class="grid-cell">${E(text(g.headers[i]))}</div>`).join("")}</div>${indices.map((index) => `<div class="grid-row" style="--grid-columns:repeat(${visible.length},minmax(0,1fr))">${visible.map((i) => `<div class="grid-cell">${E(plain(g.rows[index][i]))}</div>`).join("")}</div>`).join("")}</div>`;
    document.body.append(el);
    document.body.classList.add("print-grid");
    const clear = () => {
      el.remove();
      document.body.classList.remove("print-grid");
      window.removeEventListener("afterprint", clear);
    };
    window.addEventListener("afterprint", clear);
    try {
      window.print();
    } catch {
      clear();
    }
  }
  function gridAction(event) {
    const root = event.target.closest("[data-grid-id]");
    if (!root) return;
    const g = grids.get(root.dataset.gridId);
    if (!g) return;
    const target = event.target.closest("button,input,select");
    if (!target) return;
    const p = gridPreference(g.key);
    if (target.hasAttribute("data-grid-sort")) {
      const sort = +target.dataset.gridSort;
      saveGrid(g.key, {
        sort,
        direction: p.sort === sort && p.direction === "asc" ? "desc" : "asc",
        page: 0,
      });
      requestRender();
    } else if (target.hasAttribute("data-grid-page")) {
      saveGrid(g.key, { page: +target.dataset.gridPage });
      requestRender();
    } else if (target.hasAttribute("data-grid-density")) {
      state().ui_preferences.values.density =
        prefs().density === "compact" ? "comfortable" : "compact";
      queuePreference({ density: prefs().density });
      applyIdentity();
      // Update every density button label immediately; the grid itself
      // is not re-rendered for a density toggle.
      document
        .querySelectorAll("[data-grid-density] .tool-label")
        .forEach(
          (label) =>
            (label.textContent = text(
              prefs().density === "compact" ? "مضغوط" : "مريح",
            )),
        );
    } else if (target.hasAttribute("data-grid-reset")) {
      saveGrid(g.key, { search: "", page: 0 });
      requestRender();
    } else if (target.hasAttribute("data-grid-export")) exportGrid(g);
    else if (target.hasAttribute("data-grid-print")) printGrid(g);
    else if (target.hasAttribute("data-grid-all")) {
      root.querySelectorAll("[data-grid-select]").forEach((e) => {
        e.checked = target.checked;
        e.closest("[data-row-index]").dataset.selected = String(e.checked);
        const bulk = e
          .closest("[data-row-index]")
          .querySelector("[data-bulk-case]");
        if (bulk) bulk.checked = e.checked;
      });
      selectedCount(root);
    } else if (target.hasAttribute("data-grid-select")) {
      target.closest("[data-row-index]").dataset.selected = String(
        target.checked,
      );
      const bulk = target
        .closest("[data-row-index]")
        .querySelector("[data-bulk-case]");
      if (bulk) bulk.checked = target.checked;
      selectedCount(root);
    }
  }
  function selectedCount(root) {
    const n = root.querySelectorAll("[data-grid-select]:checked").length;
    root.querySelector("[data-selected-count]").textContent = n
      ? ` · ${number(n)} ${text("المحدد")}`
      : "";
  }
  function gridChange(event) {
    const root = event.target.closest("[data-grid-id]");
    if (!root) return;
    const g = grids.get(root.dataset.gridId);
    if (!g) return;
    const target = event.target;
    if (target.hasAttribute("data-bulk-case")) {
      const row = target.closest("[data-row-index]"),
        box = row?.querySelector("[data-grid-select]");
      if (box) {
        box.checked = target.checked;
        row.dataset.selected = String(target.checked);
        selectedCount(root);
      }
    } else if (target.hasAttribute("data-grid-size")) {
      saveGrid(g.key, { size: +target.value, page: 0 });
      requestRender();
    } else if (target.hasAttribute("data-grid-column")) {
      const hidden = gridPreference(g.key).hidden.filter(
        (n) => n !== +target.dataset.gridColumn,
      );
      if (!target.checked) hidden.push(+target.dataset.gridColumn);
      if (
        g.headers.every(
          (header, i) => header === "الإجراء" || hidden.includes(i),
        )
      ) {
        target.checked = true;
        return;
      }
      saveGrid(g.key, { hidden });
      requestRender();
    }
  }
  function gridInput(event) {
    const key = event.target.dataset.gridSearch;
    if (!key) return;
    const value = event.target.value;
    clearTimeout(viewTimer);
    viewTimer = setTimeout(() => {
      saveGrid(key, { search: value, page: 0 });
      if (key === "employees/directory" && $("employeeSearch"))
        $("employeeSearch").value = value;
      requestRender();
    }, 220);
  }

  let directoryRequest = 0,
    directoryTimer;
  function loadDirectory({ debounce = false } = {}) {
    clearTimeout(directoryTimer);
    if (debounce) {
      directoryTimer = setTimeout(() => loadDirectory(), 220);
      return;
    }
    if (!state() || bridge.page() !== "employees" || !$("employeeCards"))
      return;
    const key = "employees/directory",
      p = gridPreference(key),
      outer = $("employeeSearch"),
      dep = $("departmentFilter");
    if (!outer.dataset.restored) {
      outer.value = p.search || "";
      dep.value = p.department || "";
      outer.dataset.restored = "true";
    }
    const search = outer.value,
      department = dep.value,
      residency = $("residencyFilter")?.value || "",
      hospital = $("hospitalFilter")?.value || "";
    if (search !== p.search || department !== (p.department || "")) {
      saveGrid(key, { search, department, page: 0 });
    }
    const pref = gridPreference(key),
      current = ++directoryRequest,
      version = bridge.version();
    const fields = [
      "name",
      "number",
      "department",
      "active",
      ...(!state().restricted_access &&
      ["admin", "finance"].includes(state().role)
        ? ["base", "allowance"]
        : []),
    ];
    const query = {
      resource: "employees",
      search,
      department,
      residency,
      hospital: hospital ? +hospital : "",
      status: "active",
      page: pref.page,
      size: pref.size,
      sort: fields[pref.sort] || "name",
      direction: pref.direction,
    };
    $("employeeCards").setAttribute("aria-busy", "true");
    bridge
      .api("ui/data", query)
      .then((r) => {
        if (
          !state() ||
          version !== bridge.version() ||
          current !== directoryRequest ||
          bridge.page() !== "employees" ||
          !$("employeeCards")
        )
          return;
        const data = r.id,
          rows = data.rows,
          pref2 = gridPreference(key),
          total = data.total,
          pages = Math.max(1, Math.ceil(total / pref2.size)),
          pageIndex = Math.max(0, Math.min(pref2.page, pages - 1)),
          headers = ["الاسم", "الرقم الوظيفي", "القسم", "المسمى الوظيفي", "الفرع", "بداية العقد", "الحالة"],
          entry = {
            id: "mg" + ++sequence,
            key,
            headers,
            rows: rows.map((row) => [
              row.name,
              row.number,
              row.department,
              row.title || "—",
              row.branch || "—",
              row.contract_start || "—",
              row.active ? "نشط" : "مؤرشف",
            ]),
            opts: { server: true, total, fields: ["name", "number", "department", "title", "branch", "contract_start", "active"], query },
            shown: rows.map((_, i) => i),
          };
        grids.set(entry.id, entry);
        const initials = (name) =>
          String(name || "؟")
            .trim()
            .split(/\s+/)
            .slice(0, 2)
            .map((w) => w[0])
            .join("");
        const line = (icn, value) =>
          value
            ? `<li>${icon(icn)}<span data-user-content>${E(value)}</span></li>`
            : "";
        const card = (row) => `<article class="employee-card" data-profile="${row.id}" title="${text("الملف الكامل")}">
          <header>${["admin", "hr"].includes(state().role) ? `<label class="employee-select"><input type="checkbox" data-emp-select="${row.id}"${window.__empSelection?.has(row.id)?" checked":""} data-emp-name="${E(row.name)}" aria-label="${E(text("تحديد"))} ${E(row.name)}"></label>` : ""}<span class="employee-avatar" aria-hidden="true">${row.photo ? `<img class="employee-avatar-img" src="${E(row.photo)}" alt="" loading="lazy" decoding="async">` : E(initials(row.name))}</span>${badge(row.active ? "active" : "cancelled")}</header>
          <h3 data-user-content>${E(row.name)}</h3>
          <p class="employee-number">${text("رقم الموظف")} <span dir="ltr" data-user-content>${E(row.number)}</span></p>
          ${row.title ? `<p class="employee-title" data-user-content>${E(row.title)}</p>` : ""}
          <ul class="employee-meta">
            ${line("briefcase-business", row.department)}
            ${row.id_expiry_date ? `<li>${icon("calendar-days")}<span>${text("انتهاء الإقامة")} <time datetime="${E(row.id_expiry_date)}" dir="ltr" data-user-content>${E(row.id_expiry_date)}</time></span></li>` : ""}
            ${line("network", row.branch)}
            ${row.contract_start ? `<li>${icon("calendar-days")}<span>${text("بداية العقد")} <time datetime="${E(row.contract_start)}" dir="ltr" data-user-content>${E(row.contract_start)}</time></span></li>` : ""}
          </ul>
          <footer>
            <button type="button" data-profile="${row.id}">${icon("user-round")}${text("الملف الكامل")}</button>
            ${["admin", "hr"].includes(state().role) ? `<button type="button" data-employee-documents="${row.id}">${icon("file-text")}${text("مستندات")}</button><button type="button" class="employee-archive" data-archive="${row.id}" data-active="false">${icon("inbox")}${text("أرشفة")}</button>` : ""}
          </footer>
        </article>`;
        $("employeeCards").innerHTML = `<div class="data-grid employee-directory" data-grid-id="${entry.id}" data-grid-key="${E(key)}">
          <div class="grid-toolbar">${["admin", "hr"].includes(state().role) ? `<button type="button" class="employee-select-toggle" data-emp-select-toggle aria-pressed="false">${icon("circle-check")}<span>${text("تحديد")}</span></button><label class="employee-select-all"><input type="checkbox" data-emp-select-all> ${text("تحديد الكل في هذه الصفحة")}</label>` : ""}<span class="grid-count">${number(total)} ${locale === "en" ? "records" : "سجل"}<span data-selected-count></span></span>
          <button data-grid-export type="button" aria-label="${E(text("تصدير Excel"))}">${icon("file-spreadsheet")}<span class="tool-label">${text("تصدير Excel")}</span></button>
          <button data-grid-print type="button" aria-label="${E(text("طباعة المعروض"))}">${icon("printer")}<span class="tool-label">${text("طباعة المعروض")}</span></button></div>
          ${rows.length ? `<div class="employee-card-grid">${rows.map(card).join("")}</div>` : `<div class="grid-empty">${icon("inbox")}<strong>${text("لا توجد بيانات مطابقة")}</strong><span>${text("لا توجد سجلات بعد، أو غيّر كلمة البحث والفلاتر.")}</span></div>`}
          <div class="grid-footer"><span>${total ? number(pageIndex * pref2.size + 1) : "0"}–${number(Math.min(total, (pageIndex + 1) * pref2.size))} ${locale === "en" ? "of" : "من"} ${number(total)}</span>
          <label class="sr-only" for="${entry.id}size">${locale === "en" ? "Rows per page" : "السجلات في الصفحة"}</label>
          <select id="${entry.id}size" data-grid-size>${[10, 25, 50, 100].map((n) => `<option ${n === pref2.size ? "selected" : ""} value="${n}">${number(n)} / ${locale === "en" ? "page" : "صفحة"}</option>`).join("")}</select>
          <div class="grid-pagination"><button type="button" data-grid-page="${pageIndex - 1}" ${pageIndex === 0 ? "disabled" : ""} aria-label="${text("السابق")}">${icon(locale === "en" ? "chevron-left" : "chevron-right")}</button><span>${number(pageIndex + 1)} / ${number(pages)}</span><button type="button" data-grid-page="${pageIndex + 1}" ${pageIndex === pages - 1 ? "disabled" : ""} aria-label="${text("التالي")}">${icon(locale === "en" ? "chevron-right" : "chevron-left")}</button></div></div>
        </div>`;
        $("employeeCards").querySelectorAll("[data-employee-documents]").forEach(
          (b) => (b.onclick = () => navigate("documents")),
        );
        $("employeeCards").removeAttribute("aria-busy");
      })
      .catch((e) => {
        if (
          current === directoryRequest &&
          state() &&
          bridge.page() === "employees" &&
          $("employeeCards")
        ) {
          $("employeeCards").removeAttribute("aria-busy");
          $("employeeCards").textContent = e.message;
          notify(e.message, true);
        }
      });
  }

  /* --- Employee documents (profile section) --- */
  const documentKinds = {
    identity: "الهوية",
    residency: "الإقامة",
    passport: "جواز السفر",
    certificate: "شهادة",
    license: "رخصة",
    other: "أخرى",
  };
  function employeeDocumentsList(documents, canManage) {
    if (!documents?.length)
      return `<div class="employee-doc-empty">${icon("inbox")}<span>${text("لا توجد مستندات لهذا الموظف بعد")}</span></div>`;
    return `<ul class="employee-doc-list">${documents
      .map(
        (d) => `<li class="employee-doc">
          <span class="employee-doc-icon">${icon("file-text")}</span>
          <span class="employee-doc-main">
            <strong data-user-content>${E(d.reference)}</strong>
            <span class="employee-doc-meta">${text(documentKinds[d.kind] || d.kind)} · ${d.expires ? `${text("الانتهاء")} <time dir="ltr" datetime="${E(d.expires)}">${E(d.expires)}</time>` : text("بدون تاريخ انتهاء")}</span>
          </span>
          ${badge(d.status)}
          <span class="employee-doc-actions">
            <button type="button" class="secondary" data-doc-preview="${d.id}" data-doc-mime="${E(d.mime || "")}" data-doc-reference="${E(d.reference)}">${text("معاينة")}</button>
            <a class="employee-doc-download" href="/api/documents/download/${d.id}" download>${icon("download")}${text("تنزيل")}</a>
            ${canManage ? `<button type="button" class="secondary employee-doc-delete" data-doc-delete="${d.id}" data-doc-reference="${E(d.reference)}">${text("حذف")}</button>` : ""}
          </span>
        </li>`,
      )
      .join("")}</ul><div class="employee-doc-preview" data-doc-preview-area hidden></div>`;
  }
  function employeeDocumentsSection(documents, canManage) {
    return section(
      text("مستندات الموظف"),
      `<p class="muted">${text("مستندات هذا الموظف فقط: أضف ملف PDF أو صورة JPG أو PNG أو WebP حتى 1 ميغابايت، وتاريخ الانتهاء اختياري، ويمكنك معاينة كل مستند داخل النظام أو تنزيله أو حذفه.")}</p>` +
        `<div data-employee-documents>${employeeDocumentsList(documents, canManage)}</div>` +
        (canManage
          ? `<form method="post" class="employee-doc-form" data-employee-doc-form>
              <label>${text("اسم/مرجع المستند")}<input name="reference" maxlength="100" required></label>
              <label>${text("نوع المستند")}<select name="kind">${Object.entries(documentKinds).map(([v, l]) => `<option value="${v}">${text(l)}</option>`).join("")}</select></label>
              <label>${text("تاريخ الانتهاء (اختياري)")}<input name="expires" type="date"></label>
              <label>${text("الملف (PDF أو صورة حتى 1 ميغابايت)")}<input name="file" type="file" accept=".pdf,.jpg,.jpeg,.png,.webp,application/pdf,image/jpeg,image/png,image/webp" required></label>
              <button type="submit">${icon("plus")}${text("إضافة مستند")}</button>
            </form>`
          : ""),
    );
  }
  function bindEmployeeDocuments(employeeId) {
    const root = $("profileBody");
    const container = root?.querySelector("[data-employee-documents]");
    if (!container) return;
    const refresh = async () => {
      // Re-read only the profile payload and swap the list in place:
      // the dialog stays open on the same employee file.
      const response = await bridge.api("ui/profile", { id: employeeId });
      container.innerHTML = employeeDocumentsList(
        response.id.documents,
        response.id.can_manage_documents,
      );
      bindList();
    };
    const bindList = () => {
      container.querySelectorAll("[data-doc-preview]").forEach((btn) => {
        btn.onclick = () => {
          const area = container.querySelector("[data-doc-preview-area]");
          if (!area) return;
          if (!area.hidden && area.dataset.docId === btn.dataset.docPreview) {
            area.hidden = true;
            area.innerHTML = "";
            area.dataset.docId = "";
            return;
          }
          const src = `/api/documents/download/${btn.dataset.docPreview}?preview=1`;
          const title = btn.dataset.docReference || "";
          area.dataset.docId = btn.dataset.docPreview;
          area.innerHTML =
            `<div class="employee-doc-preview-head"><strong data-user-content>${E(title)}</strong><button type="button" class="secondary" data-doc-preview-close>${text("إغلاق المعاينة")}</button></div>` +
            (String(btn.dataset.docMime || "").startsWith("image/")
              ? `<img src="${src}" alt="${E(title)}">`
              : `<iframe src="${src}" title="${E(title)}"></iframe>`);
          area.hidden = false;
          area.querySelector("[data-doc-preview-close]").onclick = () => {
            area.hidden = true;
            area.innerHTML = "";
            area.dataset.docId = "";
          };
          area.scrollIntoView({ behavior: "smooth", block: "nearest" });
        };
      });
      container.querySelectorAll("[data-doc-delete]").forEach((btn) => {
        btn.onclick = async () => {
          const reference = btn.dataset.docReference || "";
          const question =
            locale === "en"
              ? `Delete the document "${reference}" from this employee's file? This cannot be undone.`
              : `حذف المستند «${reference}» من ملف هذا الموظف؟ لا يمكن التراجع عن الحذف.`;
          if (!confirm(question)) return;
          btn.disabled = true;
          try {
            await bridge.api("documents/delete", {
              id: +btn.dataset.docDelete,
            });
            notify("تم حذف مستند الموظف من ملفه");
            await refresh();
          } catch (err) {
            btn.disabled = false;
            notify(err.message, true);
          }
        };
      });
    };
    bindList();
    const form = root.querySelector("[data-employee-doc-form]");
    if (!form) return;
    const showFieldError = (field, message) => {
      form.querySelectorAll(".field-error").forEach((el) => el.remove());
      const input = field && form.elements[field];
      if (input) {
        input.setAttribute("aria-invalid", "true");
        const note = document.createElement("span");
        note.className = "field-error";
        note.textContent = message;
        input.after(note);
        input.focus({ preventScroll: true });
      }
    };
    form.onsubmit = async (ev) => {
      ev.preventDefault();
      const data = Object.fromEntries(new FormData(form));
      const file = data.file;
      const fileError = text(
        "الملف: اختر ملف PDF أو صورة JPG أو PNG أو WebP بحد أقصى 1 ميغابايت",
      );
      if (!file || !file.size || file.size > 1048576) {
        showFieldError("file", fileError);
        notify(fileError, true);
        return;
      }
      const submit = form.querySelector('button[type="submit"]');
      submit.disabled = true;
      try {
        const bytes = new Uint8Array(await file.arrayBuffer());
        let bin = "";
        for (let i = 0; i < bytes.length; i += 32768)
          bin += String.fromCharCode(...bytes.subarray(i, i + 32768));
        await bridge.api("documents/upload", {
          employee: employeeId,
          kind: data.kind,
          reference: data.reference,
          expires: data.expires || "",
          content: btoa(bin),
        });
        form.reset();
        showFieldError(null, "");
        notify("تمت إضافة المستند إلى ملف الموظف");
        await refresh();
      } catch (err) {
        showFieldError(err.field, err.message);
        notify(err.message, true);
      } finally {
        submit.disabled = false;
      }
    };
  }
  async function openProfile(identity) {
    const version = bridge.version(),
      key = ++directoryRequest;
    $("profileBody").innerHTML = skeleton();
    if (!$("profileDialog").open) {
      $("profileDialog").showModal();
      history.pushState({ madarDialog: "profile" }, "", location.pathname);
    }
    try {
      const [response] = await Promise.all([
        bridge.api("ui/profile", { id: identity }),
        ensureEmployeeForm().catch(() => {}),
      ]);
      if (
        !state() ||
        version !== bridge.version() ||
        key !== directoryRequest ||
        !$("profileDialog").open
      )
        return;
      const { employee: e, assignment: a, contracts, documents, can_manage_documents, full } = response.id;
      const fields = [
        [text("الرقم الوظيفي"), e.number],
        [text("القسم"), e.department],
        [text("الحالة"), text(e.active ? "نشط" : "مؤرشف")],
      ];
      if (a)
        fields.push(
          [text("الفرع"), a.branch],
          [text("المسمى الوظيفي"), a.title],
          [text("المدير المباشر"), a.manager_name || "—"],
        );
      if (e.base !== undefined)
        fields.push(
          [text("الأساسي"), money(e.base)],
          [text("البدلات"), money(e.allowance)],
        );
      $("profileBody").innerHTML =
        `<header class="employee-profile-heading">${full?.details?.photo ? `<img class="employee-profile-photo" src="${E(full.details.photo)}" alt="">` : icon("user-round")}<div><small>${text("الملف الوظيفي")}</small><h2 data-user-content>${E(e.name)}</h2><p class="employee-profile-chips"><span dir="ltr">${E(e.number)}</span>${(full?.details?.job_title || a?.title) ? `<span data-user-content>${E(full?.details?.job_title || a.title)}</span>` : ""}<span data-user-content>${E(e.department)}</span><span>${text(e.active ? "نشط" : "مؤرشف")}</span></p></div><span class="profile-head-actions">${full?.can_view_payslip ? `<button type="button" class="secondary" data-profile-payslip="${e.id}">${text("كشف الراتب")}</button>` : ""}${full?.can_edit ? `<button type="button" data-edit-employee="${e.id}">${text("تعديل الملف")}</button>` : ""}</span></header>` +
        (full?.account ? section(text("بيانات الحساب"), full.account.exists ? `<dl class="record-fields"><div><dt>${text("اسم الحساب")}</dt><dd dir="ltr">${E(full.account.username)}</dd></div><div><dt>${text("حالة كلمة السر")}</dt><dd>${text(full.account.must_change_password ? "مؤقتة — سيغيّرها أول دخول" : "غيّرها الموظف بنفسه")}</dd></div><div><dt>${text("حالة الحساب")}</dt><dd>${text(full.account.disabled ? "معطّل (مؤرشف)" : "نشط")}</dd></div></dl><p class="muted">${text("كلمة المرور الحالية محفوظة مشفرة ولا يمكن عرضها؛ يمكنك عرض رمز التفعيل الأولي أو تعيين كلمة مرور جديدة.")}</p><div class="row-actions"><button type="button" class="secondary" data-account-code="${e.id}">${text("رمز التفعيل")}</button><button type="button" class="secondary" data-account-regen="${e.id}">${text("إصدار رمز جديد")}</button></div><span data-account-out></span><form method="post" data-account-password="${e.id}"><label>${text("كلمة مرور جديدة للموظف")}<input name="new_password" type="password" minlength="12" required autocomplete="new-password"></label><label>${text("أعد تأكيد كلمة سرك")}<input name="confirm_password" type="password" required autocomplete="current-password"></label><label>${text("رمز المصادقة إن فعّلتها")}<input name="code" autocomplete="one-time-code"></label><button>${text("تعيين كلمة المرور")}</button></form>` : `<p class="muted">${text("لا يوجد حساب دخول بعد؛ أدخل رقم هويته في ملفه لإنشاء حسابه.")}</p>`) : "") +
        (full && window.EmployeeForm ? EmployeeForm.profileSections(full.details) : "") +
        section(
          text("العقود"),
          contracts.length
            ? `<ul class="profile-history">${contracts.map((c) => `<li data-user-content><strong>${E(c.reference)}</strong><span dir="ltr">${E(c.start)} — ${E(c.end || "—")}</span></li>`).join("")}</ul>`
            : empty(),
        ) +
        employeeDocumentsSection(documents, can_manage_documents);
      window.EmployeeForm?.bindProfile($("profileBody"));
      bindEmployeeDocuments(e.id);
      hintify($("profileDialog"));
      const out = document.querySelector("[data-account-out]");
      const showCode = async (path, id) => {
        const confirm_password = prompt(text("أعد تأكيد كلمة سرك الحالية لعرض رمز التفعيل أو إصداره"));
        if (!confirm_password) return;
        const code = prompt(text("رمز المصادقة إن فعّلتها")) || "";
        try {
          const r = (await bridge.api(path, { id, confirm_password, code })).result;
          if (out)
            out.innerHTML = r.code
              ? ` <strong dir="ltr">${E(r.code)}</strong> <span class="muted">${text("سلّمه سرًا لصاحبه وحده؛ ينتهي بعد تغييره كلمة السر أول دخول.")}</span>`
              : ` <span class="muted">${E(r.note || "")}</span>`;
        } catch (err) { notify(err.message, true); }
      };
      document.querySelectorAll("[data-profile-payslip]").forEach((btn) =>
        btn.onclick = () => {
          try { sessionStorage.setItem("madar-slip-employee", btn.dataset.profilePayslip); } catch (_) {}
          if ($("profileDialog").open) $("profileDialog").close();
          navigate("payroll");
        });
      document.querySelectorAll("[data-account-code]").forEach((btn) =>
        btn.onclick = () => showCode("activation/reveal", +btn.dataset.accountCode));
      document.querySelectorAll("[data-account-regen]").forEach((btn) =>
        btn.onclick = () => { if (confirm(text("إصدار رمز جديد يلغي كلمة السر الحالية ويطلب تغييرها أول دخول. متابعة؟"))) showCode("activation/regenerate", +btn.dataset.accountRegen); });
      document.querySelectorAll("[data-account-password]").forEach((form) =>
        form.onsubmit = async (ev) => {
          ev.preventDefault();
          const d = Object.fromEntries(new FormData(form));
          try {
            await bridge.api("account-admin/set-password", { id: +form.dataset.accountPassword, ...d });
            form.reset();
            notify(text("تم تعيين كلمة المرور؛ سيغيّرها الموظف أول دخول"));
          } catch (err) { notify(err.message, true); }
        });
    } catch (e) {
      if (state() && version === bridge.version() && $("profileDialog").open)
        $("profileBody").textContent = e.message;
    }
  }
  function applyIdentity() {
    const s = state();
    locale = s?.ui_preferences?.values?.locale || locale;
    document.documentElement.lang = locale;
    document.documentElement.dir = locale === "en" ? "ltr" : "rtl";
    const lt = $("languageToggle"); if (lt) lt.textContent = locale === "en" ? "العربية" : "English";
    if (locale === "en" && !window.MadarI18nLoaded)
      ensureI18n().then(() => { translatedDOM($("login")); if (state()) requestRender(); }).catch(() => {});
    document.documentElement.dataset.density = prefs().density || "comfortable";
    document.body.classList.toggle(
      "sidebar-collapsed",
      !!s && !!prefs().sidebar_collapsed,
    );
    const b = s?.ui_brand;
    document.documentElement.style.setProperty(
      "--brand",
      b?.primary_color || "#c2510a",
    );
    document.documentElement.style.setProperty(
      "--secondary",
      b?.secondary_color || "#16283c",
    );
    if (!s) return;
    $("companyLabel").textContent = b.display_name;
    const ws = $("workspaceName");
    if (ws) ws.hidden = !ws.textContent.trim() || ws.textContent.trim() === b.display_name;
    $("companyLabel").title = b.display_name;
    $("companyLabel").dataset.userContent = "true";
    $("footerCompany").textContent = b.display_name;
    $("footerCompany").dataset.userContent = "true";
    $("companyAvatar").innerHTML = b.has_logo
      ? `<img src="${E(b.logo_url)}" alt="">`
      : E((b.short_name || b.display_name || "ت").slice(0, 1));
    const labels = {
      admin: "مدير النظام",
      hr: "الموارد البشرية",
      finance: "المالية",
      employee: "الموظف",
    };
    $("userRole").textContent =
      locale === "en"
        ? {
            admin: "Administrator",
            hr: "Human resources",
            finance: "Finance",
            employee: "Employee",
          }[s.role] || "Account"
        : labels[s.role];
    $("workspaceEnvironment").textContent = s.demo_mode
      ? locale === "en"
        ? "DEMO"
        : "عرض تجريبي"
      : "رسمي";
    $("footerContext").textContent =
      locale === "en"
        ? "Data within your account permissions"
        : "بيانات حسب صلاحيات الحساب";
    $("collapseNav").innerHTML = icon(
      prefs().sidebar_collapsed ? "panel-right-open" : "panel-right-close",
    );
    $("collapseNav").setAttribute(
      "aria-label",
      locale === "en" ? "Toggle sidebar" : "طي أو توسيع القائمة",
    );
    $("mobileMenu").innerHTML = icon("list-filter");
    $("notificationsButton").innerHTML = icon("bell");
    const problemButton = $("problemReportButton");
    if (problemButton) {
      problemButton.innerHTML =
        icon("circle-alert") +
        `<span class="problem-report-label">${text("بلّغ عن مشكلة")}</span>`;
      problemButton.setAttribute("aria-label", text("بلّغ عن مشكلة"));
      problemButton.title = text("بلّغ عن مشكلة");
    }
    $("personalSettings").innerHTML = icon("sliders-horizontal");
    $("logout").innerHTML = icon("log-out");
    $("openSearch").querySelector(".search-icon").innerHTML = icon("search");
    $("workspaceDialogClose").innerHTML = icon("x");
    $("userAvatar").textContent =
      s.role === "admin"
        ? locale === "en"
          ? "AD"
          : "مد"
        : locale === "en"
          ? "HR"
          : "م";
    const mobile = matchMedia("(max-width:1023px)").matches;
    const open = document
      .querySelector("#app>aside")
      .classList.contains("expanded");
    $("navBackdrop").hidden = !(mobile && open);
  }
  const groupOpen = new Map();
  function decorateNav() {
    const nav = $("nav");
    if (!nav || !state()) return;
    const buttons = [
      ...nav.querySelectorAll("button[data-page],button[data-restricted]"),
    ];
    if (!buttons.length) return;
    if (buttons.every((b) => b.dataset.madarNav) &&
        nav.dataset.madarLocale !== locale) {
      for (const b of buttons) {
        const p = b.dataset.page || b.dataset.restricted;
        const label = locale === "en" ? routeEnglish[p] || b.dataset.madarSource : b.dataset.madarSource;
        const span = b.querySelector(".nav-label");
        if (span && label) span.textContent = label;
        if (label) { b.setAttribute("aria-label", label); b.title = label; }
      }
      for (const d of nav.querySelectorAll(".nav-group")) {
        const info = groupInfo[d.dataset.group];
        const span = d.querySelector(".nav-group-title span");
        if (info && span) span.textContent = locale === "en" ? info[1] : info[0];
      }
      nav.dataset.madarLocale = locale;
    }
    if (buttons.some((b) => !b.dataset.madarNav)) {
      const fragment = document.createDocumentFragment();
      for (const [key, info] of Object.entries(groupInfo)) {
        const nodes = buttons.filter(
          (b) => area(b.dataset.page || b.dataset.restricted) === key,
        );
        if (!nodes.length) continue;
        const d = document.createElement("details");
        d.className = "nav-group";
        d.dataset.group = key;
        d.open =
          !!prefs().sidebar_collapsed ||
          (groupOpen.has(key)
            ? groupOpen.get(key)
            : key === "home" || area(bridge.page()) === key);
        const summary = document.createElement("summary");
        summary.className = "nav-group-title";
        summary.innerHTML = `<span>${E(locale === "en" ? info[1] : info[0])}</span>${icon("chevron-down")}`;
        d.append(summary);
        for (const b of nodes) {
          const p = b.dataset.page || b.dataset.restricted,
            source = b.textContent;
          b.dataset.madarNav = "true"; b.dataset.madarSource = source; nav.dataset.madarLocale = locale;
          b.setAttribute(
            "aria-label",
            locale === "en" ? routeEnglish[p] || source : source,
          );
          b.title = b.getAttribute("aria-label");
          b.innerHTML = `${icon(routeIcon(p))}<span class="nav-label">${E(locale === "en" ? routeEnglish[p] || source : source)}</span>`;
          if (p === bridge.page()) b.setAttribute("aria-current", "page");
          d.append(b);
        }
        d.addEventListener("toggle", () => {
          if (!prefs().sidebar_collapsed) groupOpen.set(key, d.open);
        });
        fragment.append(d);
      }
      nav.replaceChildren(fragment);
    }
  }
  function routeIcon(p) {
    return (
      {
        home: "layout-dashboard",
        employees: "users",
        archive: "history",
        structure: "network",
        hospitals: "building-2",
        contracts: "file-text",
        documents: "file-text",
        payroll: "banknote",
        payslips: "file-spreadsheet",
        banking: "wallet",
        insurance: "shield-check",
        employerCosts: "chart-pie",
        ledger: "clipboard-list",
        costing: "building-2",
        planning: "chart-no-axes-combined",
        grades: "briefcase",
        attendance: "clock",
        shifts: "calendar-days",
        leave: "calendar-days",
        leavePolicy: "calendar-clock",
        reviewInbox: "inbox",
        approvals: "git-pull-request",
        tasks: "clipboard-list",
        flex: "file-text",
        assets: "package",
        recruitment: "briefcase-business",
        performance: "chart-no-axes-combined",
        training: "graduation-cap",
        itAdmin: "server",
        organization: "building-2",
        branding: "sliders-horizontal",
        users: "user-round",
        access: "key-round",
        security: "lock-keyhole",
        automation: "settings-2",
        integrations: "network",
        notices: "bell",
      }[p] || groupInfo[area(p)][2]
    );
  }
  function pageHeader() {
    const p = bridge.page(),
      group = groupInfo[area(p)];
    document.body.dataset.area = area(p);
    $("sectionLabel").textContent = locale === "en" ? group[1] : group[0];
    if (routeEnglish[p]) $("heading").textContent = title(p);
    $("breadcrumbs").innerHTML =
      `<button type="button" data-ui-nav="home">${locale === "en" ? "Workspace" : "مساحة العمل"}</button>${icon(locale === "en" ? "chevron-right" : "chevron-left")}<span>${E(locale === "en" ? group[1] : group[0])}</span>${p !== "home" ? `${icon(locale === "en" ? "chevron-right" : "chevron-left")}<span aria-current="page">${E(title(p))}</span>` : ""}`;
    const descriptions = {
      home: "البيانات من قاعدة النظام حسب صلاحياتك.",
      employees: "دليل موحد لبيانات الموظفين وملفاتهم الوظيفية.",
      payroll: "مسيرات الرواتب ومراجعاتها وتفاصيل البنود المالية.",
      attendance: "سجل الوقت والحضور حسب نطاق الحساب.",
      reviewInbox: "القرارات المنتظرة ومسارات المراجعة المصرح بها.",
      recruitment: "من الاحتياج الوظيفي إلى العرض والتهيئة.",
      structure: "الفروع والأقسام والوظائف والتعيينات الإدارية.",
      hospitals: "المستشفيات كفروع ومنشآت بموظفيها وأقسامها، ضمن نطاق صلاحيتك.",
      performance: "دورات التقييم والأهداف والنتائج المسجلة.",
      itAdmin: "حالة الخدمات والتدقيق والنسخ وإدارة الحسابات.",
      branding: "هوية خاصة بالمنشأة مع ضوابط الوضوح وعزل الإعدادات.",
      reports: "فلاتر وتقارير من قاعدة النظام ضمن الصلاحيات.",
    };
    const english = {
      home: "Live system data within your permissions.",
      employees: "A focused directory for employee records and profiles.",
      payroll: "Payroll runs, reviews and financial line items.",
      attendance: "Time records within your authorized scope.",
      reviewInbox: "Pending decisions and authorized review stages.",
      recruitment: "From headcount needs to offers and onboarding.",
      structure: "Branches, departments, positions and reporting lines.",
      hospitals: "Hospitals as facilities with their staff and departments, within your scope.",
      performance: "Recorded review cycles, goals and outcomes.",
      itAdmin: "Service status, audit, backups and account controls.",
      branding: "Company-specific identity with contrast and tenant controls.",
      reports: "Scoped filters and exports from the system database.",
    };
    // Page description is a "!" hint beside the heading, never a
    // visible paragraph (owner directive 2026-12-29).
    $("pageDescription").textContent = "";
    const desc = (locale === "en" ? english : descriptions)[p] || "";
    const heading = $("heading");
    const oldHint = heading.querySelector(":scope > .hint-btn[data-hint-auto]");
    if (desc && oldHint?.dataset.hint !== desc) {
      oldHint?.remove();
      attachHint(heading, desc);
    } else if (!desc) oldHint?.remove();
    const form = document.querySelector(
      "#content form:not(#reportForm):not(#dashPrefs)",
    );
    $("pageActions").innerHTML =
      `${p !== "home" ? `<button type="button" class="secondary" data-ui-back>${icon(locale === "en" ? "chevron-left" : "chevron-right")}<span>${locale === "en" ? "Back" : "رجوع"}</span></button>` : ""}${form && p !== "home" ? `<button type="button" data-ui-new>${icon("plus")}<span>${locale === "en" ? "New / edit" : "إضافة / تعديل"}</span></button>` : ""}<button type="button" class="icon-button" data-ui-refresh aria-label="${text("تحديث البيانات")}" title="${text("تحديث البيانات")}">${icon("rotate-ccw")}</button>`;
  }
  function dashboardHTML(d) {
    const s = state(),
      order = [...(prefs().widget_order || []), "residency"],
      metrics = d.metrics
        .filter(
          (m) =>
            order.includes(m.key) &&
            (state().allowed_pages || []).includes(m.page),
        )
        .sort((a, b) => order.indexOf(a.key) - order.indexOf(b.key));
    const views = {
      executive: "لوحة الإدارة العليا",
      hr: "لوحة الموارد البشرية",
      hr_manager: "لوحة مدير الموارد البشرية",
      finance: "لوحة المالية",
      managers: "لوحة المدراء",
      supervisors: "لوحة المشرفين",
      employees: "لوحة الموظفين",
      manager: "لوحة المشرفين",
      employee: "لوحة الموظفين",
      it: "لوحة الإدارة التقنية",
      restricted: "لوحة الصلاحيات المخصصة",
    };
    const sum = d.departments.reduce((a, x) => a + x.value, 0);
    const allowed = new Set(state().allowed_pages || []);
    const services = [
      "leave",
      "attendanceRequests",
      "payslips",
      "banking",
      "tasks",
      "documents",
      "benefits",
      "training",
    ].filter((p) => allowed.has(p));
    const list = (rows, type) =>
      rows.length
        ? `<ul class="activity-list">${rows
            .slice(0, 5)
            .map(
              (r) =>
                `<li><span class="activity-symbol">${icon(type === "task" ? "clipboard-list" : "git-pull-request")}</span><div class="activity-content"><strong data-user-content>${E(r.title || r.name || r.assignee_name || r.period || r.subject || r.message || "#" + r.id)}</strong><small data-user-content>${E(r.due || r.start || r.at || r.period || "")}${r.end ? " — " + E(r.end) : ""}</small></div>${r.status ? badge(r.status) : ""}</li>`,
            )
            .join("")}</ul>`
        : empty(
            "لا توجد عناصر للمتابعة",
            "البيانات من قاعدة النظام حسب صلاحياتك.",
          );
    const peopleMetric = d.metrics.find((m) => m.key === "people");
    const firstStep = peopleMetric && peopleMetric.value === 0 && allowed.has("employees") && ["admin", "hr"].includes(s.role)
      ? `<section class="workspace-panel first-step"><h3>${text("ابدأ من هنا")}</h3><p>${text("لا يوجد موظفون بعد. أضف أول موظف لتبدأ الحضور والإجازات والرواتب.")}</p><button type="button" data-ui-nav="employees">${text("أضف أول موظف")}</button></section>`
      : "";
    return `${firstStep}${s.demo_mode ? `<div class="demo-banner">${icon("circle-alert")}${text("عرض توضيحي ببيانات اصطناعية؛ الإرسال الخارجي معطل.")}</div>` : ""}<div class="dashboard-view-controls"><label class="sr-only" for="dashboardView">${locale === "en" ? "Workspace view" : "لوحة الدور"}</label><select id="dashboardView">${d.allowed_views.map((v) => `<option value="${v}" ${d.view === v ? "selected" : ""}>${E(text(views[v] || v))}</option>`).join("")}</select><button type="button" class="secondary" data-ui-personal>${icon("sliders-horizontal")}${text("ترتيب المؤشرات")}</button><span class="dashboard-period">${new Intl.DateTimeFormat(locale === "en" ? "en-GB" : "ar-SA-u-nu-latn", { dateStyle: "full", calendar: "gregory", timeZone: "Asia/Riyadh" }).format(new Date())}</span></div><div class="dashboard-metrics">${metrics.map((m) => `<article class="metric-tile" data-area="${area(m.page)}"><div class="metric-top"><span>${E(text(m.label))}</span>${icon(routeIcon(m.page))}</div><div class="metric-value ${m.unit === "money" ? "money-value" : ""}">${E(m.unit === "money" ? money(m.value) : number(m.value))}</div><div class="metric-foot"><span>${E(m.period || text("حسب نطاق الحساب الحالي"))}</span>${allowed.has(m.page) && m.page !== "home" ? `<button type="button" data-ui-nav="${m.page}">${locale === "en" ? "View" : "عرض"}</button>` : ""}</div></article>`).join("")}</div><div class="dashboard-main-grid"><section class="workspace-panel"><div class="panel-heading"><h3>${text("المتابعة اليومية")}</h3>${allowed.has("reviewInbox") ? `<button type="button" class="text-button" data-ui-nav="reviewInbox">${locale === "en" ? "Approval inbox" : "صندوق الموافقات"}</button>` : ""}</div>${list(d.tasks, "task")}${!d.tasks.length ? list(d.requests, "request") : ""}</section><section class="workspace-panel"><div class="panel-heading"><h3>${text("توزيع الموظفين حسب القسم")}</h3>${icon("chart-pie")}</div>${
      d.departments.length
        ? `<div class="chart-bars" role="img" aria-label="${E(d.departments.map((x) => x.name + ": " + number(x.value)).join("، "))}">${d.departments
            .slice(0, 8)
            .map(
              (x) =>
                `<div><div class="chart-bar-label"><span data-user-content>${E(x.name)}</span><span>${number(x.value)}</span></div><div class="chart-bar-track"><div class="chart-bar-fill" style="width:${sum ? Math.round((x.value / sum) * 100) : 0}%"></div></div></div>`,
            )
            .join(
              "",
            )}</div><div class="chart-key"><i></i>${text("الموظفون النشطون")} · ${number(sum)}</div>`
        : empty("لا توجد سجلات", "حسب نطاق الحساب الحالي")
    }</section></div><div class="dashboard-bottom-grid"><section class="workspace-panel"><div class="panel-heading"><h3>${d.view === "finance" ? text("مسيرات الرواتب") : text("آخر الطلبات")}</h3></div>${list(d.view === "finance" ? d.payroll : d.requests, "request")}</section><section class="workspace-panel"><div class="panel-heading"><h3>${locale === "en" ? "Workspace services" : "خدمات مساحة العمل"}</h3></div><div class="service-grid">${services.map((p) => `<button type="button" class="service-card" data-ui-nav="${p}">${icon(routeIcon(p))}<strong>${E(title(p))}</strong></button>`).join("")}</div></section></div>${
      d.team.length
        ? section(
            locale === "en" ? "Direct reports" : "فريق العمل المباشر",
            records(
              ["الاسم", "الرقم الوظيفي", "القسم", "الحالة"],
              d.team.map((r) => [
                E(r.name),
                E(r.number),
                E(r.department),
                badge(r.active ? "active" : "cancelled"),
              ]),
            ),
          )
        : ""
    }${
      (d.residency_alerts || []).length
        ? section(
            locale === "en" ? "Residency expiry alerts" : "تنبيهات انتهاء الإقامات",
            `<ul class="activity-list">${d.residency_alerts
              .map(
                (a) =>
                  `<li><span class="activity-symbol">${icon("circle-alert")}</span><div class="activity-content"><strong data-user-content>${E(a.name)} (${E(a.number)})</strong><small data-user-content>${E(a.label)} — ${E(a.expiry)}</small></div></li>`,
              )
              .join("")}</ul>${allowed.has("employees") ? `<button type="button" class="secondary" data-ui-nav="employees">${text("عرض الموظفين")}</button>` : ""}`,
          )
        : ""
    }${d.technical ? technicalDashboard(d.technical) : ""}`;
  }
  function evidencePanel(value) {
    const headings = {
      modified:
        locale === "en"
          ? "Runtime files differ from the shipped source manifest"
          : "ملفات التشغيل لا تطابق بيان المصدر المسجل",
      unconfigured:
        locale === "en"
          ? "No recorded verification evidence configured"
          : "لم يُهيأ سجل نتائج اختبار لهذا البناء",
      stale:
        locale === "en"
          ? "Recorded evidence belongs to another source build"
          : "سجل الاختبارات لا يطابق مصدر هذا البناء",
      invalid:
        locale === "en"
          ? "Recorded verification evidence could not be read"
          : "تعذر قراءة سجل نتائج الاختبارات",
    };
    if (value?.state !== "recorded")
      return section(
        locale === "en" ? "Verification evidence" : "أدلة الاختبارات",
        `<p class="muted">${E(headings[value?.state] || headings.unconfigured)}</p>`,
      );
    const labels = {
      announce: "Workflow started",
      unit: "Unit tests",
      postgres: "PostgreSQL and recovery",
      security: "Security checks",
      browser: "Browser and accessibility",
      container: "Container verification",
      infrastructure: "Infrastructure verification",
    };
    return section(
      locale === "en"
        ? "Recorded verification evidence"
        : "نتائج التحقق المحفوظة",
      `<p class="muted">${locale === "en" ? "Recorded CI job outcomes for this source manifest. This is not a live check or production approval." : "نتائج وظائف CI المحفوظة لهذا المصدر. تُعرض كسجل سابق ولا تمنح اعتماد الإنتاج."}</p><p dir="ltr"><time>${E(value.recorded_at)}</time> · ${E(value.source_commit.slice(0, 12))}</p><ul class="evidence-checks">${value.checks.map((c) => `<li><span>${E(locale === "en" ? labels[c.name] || c.name : { announce: "بدء التحقق", unit: "الاختبارات البرمجية", postgres: "PostgreSQL والاستعادة", security: "الفحص الأمني", browser: "المتصفح والإتاحة", container: "التحقق من الحاوية", infrastructure: "التحقق من البنية" }[c.name] || c.name)}</span>${badge(c.outcome === "success" ? "completed" : c.outcome === "failure" ? "rejected" : "pending")}<small>${E(c.outcome)}</small></li>`).join("")}</ul><a href="${E(value.reference)}" target="_blank" rel="noreferrer">${locale === "en" ? "Open recorded GitHub Actions run" : "فتح تشغيل GitHub Actions المسجل"}</a>`,
    );
  }
  function technicalDashboard(x) {
    return `<div class="section-workbench" style="margin-top:1.25rem"><div class="workbench-item"><small>${text("قاعدة البيانات")}</small><strong>${E(x.database.backend)}</strong></div><div class="workbench-item"><small>${text("فحص الاتصال")}</small><strong>${E(x.database.probe_ms)} <em>ms</em></strong></div><div class="workbench-item"><small>${locale === "en" ? "Peak process memory" : "الذاكرة القصوى للعملية"}</small><strong>${number(Math.round(x.process.max_rss_kib / 1024))} <em>MiB</em></strong></div><div class="workbench-item"><small>${text("اعتماد الإنتاج")}</small><strong>${text(x.production_approved ? "معتمد" : "غير معتمد")}</strong></div></div>`;
  }
  function section(label, body) {
    return `<section class="workspace-panel"><div class="panel-heading"><h3>${E(label)}</h3></div>${body}</section>`;
  }
  let dashboardKey = "",
    dashboardPending = false;
  function renderDashboard() {
    const s = state();
    if (!s) return;
    if (s.account_security?.must_change_password) return;
    const key =
      bridge.version() +
      "/" +
      (s.ui_dashboard?.view || "default") +
      "/" +
      locale;
    if (dashboardKey === key && $("content").querySelector("[data-dashboard]"))
      return;
    const d = s.ui_dashboard;
    if (!d) {
      if (dashboardPending) return;
      dashboardPending = true;
      const v = bridge.version();
      bridge
        .api("ui/dashboard", {})
        .then((r) => {
          if (v === bridge.version() && state()) {
            state().ui_dashboard = r.id;
            renderDashboard();
          }
        })
        .catch((e) => notify(e.message, true))
        .finally(() => (dashboardPending = false));
      return;
    }
    dashboardKey = key;
    $("content").innerHTML = `<div data-dashboard>${dashboardHTML(d)}</div>`;
    const main = $("content").querySelector(".dashboard-main-grid"),
      bottom = $("content").querySelector(".dashboard-bottom-grid");
    if (main && bottom) {
      const top = [...main.children],
        lower = [...bottom.children],
        one = document.createElement("div"),
        two = document.createElement("div");
      one.className = two.className = "dashboard-column";
      one.append(top[0], lower[0]);
      two.append(top[1], lower[1]);
      main.replaceChildren(one, two);
      bottom.remove();
    }
    $("dashboardView").onchange = async (e) => {
      const v = bridge.version(),
        view = e.target.value;
      e.target.disabled = true;
      try {
        const r = await bridge.api("ui/dashboard", { view });
        if (v !== bridge.version() || !state()) return;
        state().ui_dashboard = r.id;
        state().ui_preferences.values.dashboard = view;
        queuePreference({ dashboard: view });
        dashboardKey = "";
        counters = new Map();
        // Admin picking a role board enters a real role preview: the
        // sidebar/services/search rebuild from that role's pages.
        // The executive board is the full admin view (exit preview).
        if (state().preview_roles?.[view]) {
          previewView = view === "executive" ? null : view;
          if (!previewView) {
            state().allowed_pages = [
              ...state().preview_roles.executive.pages,
            ];
            state().menu_pages = [
              ...(state().preview_roles.executive.menu_pages ||
                state().preview_roles.executive.pages),
            ];
            state().persona = "admin";
          }
          applyPreview();
          ensurePreviewBanner();
          bridge.render();
        } else {
          renderDashboard();
          translatedDOM($("content"));
        }
      } catch (err) {
        notify(err.message, true);
      } finally {
        if (e.target.isConnected) e.target.disabled = false;
      }
    };
  }
  function scopedExtras() {
    const s = state(),
      p = bridge.page(),
      root = $("content");
    if (!s || p === "home" || root.querySelector("[data-ui-extra]")) return;
    let html = "";
    if (
      [
        "payroll",
        "ledger",
        "employerCosts",
        "costing",
        "banking",
        "insurance",
        "grades",
        "planning",
      ].includes(p) &&
      !s.restricted_access
    ) {
      const runs = s.payroll || [],
        last = runs[0];
      html = `<div class="section-workbench"><div class="workbench-item"><small>${locale === "en" ? "Recorded payroll runs" : "المسيرات المسجلة"}</small><strong>${number(runs.length)}</strong></div><div class="workbench-item"><small>${locale === "en" ? "Latest period" : "أحدث فترة"}</small><strong>${E(last?.period || "—")}</strong></div><div class="workbench-item"><small>${locale === "en" ? "Latest provisional net" : "أحدث صافي أولي"}</small><strong>${last ? E(money(last.net)) : "—"}</strong></div><div class="workbench-item"><small>${locale === "en" ? "Review required" : "حالة المراجعة"}</small>${last ? badge(last.status) : E(text("لا توجد سجلات"))}</div></div>`;
    }
    if (
      [
        "attendance",
        "shifts",
        "attendanceRequests",
        "worktime",
        "leave",
        "leavePolicy",
      ].includes(p)
    ) {
      const day = new Date(),
        riyadh = new Intl.DateTimeFormat("en-CA", {
          timeZone: "Asia/Riyadh",
        }).formatToParts(day),
        v = (k) => riyadh.find((x) => x.type === k).value,
        today = `${v("year")}-${v("month")}-${v("day")}`;
      const start = new Date(today + "T12:00:00Z");
      start.setUTCDate(start.getUTCDate() - ((start.getUTCDay() + 1) % 7));
      const records = s.attendance || [];
      const leaveCalendar = p === "leave" || p === "leavePolicy";
      html += `<div class="calendar-strip">${Array.from(
        { length: 7 },
        (_, i) => {
          const date = new Date(start);
          date.setUTCDate(start.getUTCDate() + i);
          const iso = date.toISOString().slice(0, 10),
            count = leaveCalendar
              ? (s.requests || []).filter(
                  (r) =>
                    ["pending", "approved"].includes(r.status) &&
                    r.start <= iso &&
                    r.end >= iso,
                ).length
              : records.filter((r) => r.day === iso).length;
          return `<div class="calendar-day" data-today="${iso === today}"><small>${new Intl.DateTimeFormat(locale === "en" ? "en" : "ar-SA-u-nu-latn", { weekday: "short", timeZone: "UTC" }).format(date)}</small><strong>${number(date.getUTCDate())}</strong><span class="day-activity">${number(count)} ${locale === "en" ? (leaveCalendar ? "leave requests" : "records") : leaveCalendar ? "طلب إجازة" : "سجل"}</span></div>`;
        },
      ).join("")}</div>`;
    }
    if (p === "tasks") {
      const rows = s.work_tasks || [];
      html += workflow(
        rows,
        [
          ["open", "مفتوحة"],
          ["progress", "قيد التنفيذ"],
          ["submitted", "مرسلة للمراجعة"],
          ["closed", "مغلقة"],
        ],
        (r) => r.title,
        (r) => r.assignee_name || r.due,
        "مراحل إنجاز المهام",
      );
    }
    if (p === "recruitment") {
      const rows = s.recruitment_candidates || s.candidates || [];
      html += workflow(
        rows,
        [
          ["applied", "جديد"],
          ["screening", "قيد المراجعة"],
          ["interview", "المقابلات"],
          ["offer", "العروض"],
          ["hired", "تم التوظيف"],
          ["rejected", "مرفوض"],
        ],
        (r) => r.name,
        (r) => r.vacancy_title || r.vacancy_name || "",
        "مراحل التوظيف",
        (r) => r.stage || r.status,
      );
    }
    if (p === "structure") html += treeHTML(s);
    if (p === "performance") {
      const reviews = s.performance_reviews || s.reviews || [],
        scored = reviews.filter(
          (r) => r.score !== null && r.score !== undefined,
        );
      html += `<div class="section-workbench"><div class="workbench-item"><small>${locale === "en" ? "Recorded reviews" : "التقييمات المسجلة"}</small><strong>${number(reviews.length)}</strong></div><div class="workbench-item"><small>${locale === "en" ? "Scored reviews" : "التقييمات المحتسبة"}</small><strong>${number(scored.length)}</strong></div><div class="workbench-item"><small>${locale === "en" ? "Completed reviews" : "التقييمات المكتملة"}</small><strong>${number(reviews.filter((r) => r.status === "finalized" || r.status === "closed").length)}</strong></div></div>`;
    }
    if (p === "performance") {
      const scored = (s.performance_reviews || []).filter(
        (r) => r.score !== null && r.score !== undefined,
      );
      html += section(
        locale === "en"
          ? "Recorded assessment results"
          : "نتائج التقييم المسجلة",
        scored.length
          ? `<div class="assessment-comparison">${scored
              .map((r) => {
                const value = Math.max(0, Math.min(100, r.score / 100));
                return `<div class="assessment-row"><span data-user-content>${E(r.name)}</span><div role="meter" aria-label="${E(r.name)}" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${value}"><i style="width:${value}%"></i></div><strong>${number(value)}%</strong>${badge(r.status === "finalized" ? "completed" : "pending")}</div>`;
              })
              .join("")}</div>`
          : empty(
              locale === "en"
                ? "No scored assessments yet"
                : "لا توجد تقييمات محتسبة بعد",
              locale === "en"
                ? "Scores appear after the recorded manager assessment."
                : "تظهر النتائج بعد تسجيل تقييم المدير وفق مسار المراجعة.",
            ),
      );
    }
    if (p === "itAdmin")
      html += `<div class="section-workbench"><div class="workbench-item"><small>${text("الإصدار")}</small><strong>لانا HR</strong></div><div class="workbench-item"><small>${locale === "en" ? "Production readiness" : "جاهزية الإنتاج"}</small><strong>${text("غير معتمد")}</strong></div><div class="workbench-item"><small>${locale === "en" ? "Monitoring source" : "مصدر المراقبة"}</small><strong>${locale === "en" ? "Live service probe" : "فحص الخدمات الفعلي"}</strong></div></div>`;
    if (html) {
      const el = document.createElement("div");
      el.dataset.uiExtra = "true";
      el.innerHTML = html;
      root.prepend(el);
    }
  }
  function workflow(
    rows,
    stages,
    label,
    detail,
    heading,
    status = (r) => r.status,
  ) {
    const found = new Set(stages.map((x) => x[0]));
    const extra = [
      ...new Set(rows.map(status).filter((x) => x && !found.has(x))),
    ].map((x) => [x, x]);
    const all = [...stages, ...extra];
    return `<section class="workspace-panel"><div class="panel-heading"><h3>${E(text(heading))}</h3><span class="muted">${number(rows.length)} ${locale === "en" ? "records" : "سجل"}</span></div><div class="workflow-board">${all
      .map(([key, title]) => {
        const subset = rows.filter((r) => status(r) === key);
        return `<div class="workflow-lane"><h3>${E(text(title))}<span>${number(subset.length)}</span></h3>${subset
          .slice(0, 4)
          .map(
            (r) =>
              `<article class="workflow-item"><strong data-user-content>${E(label(r))}</strong><small data-user-content>${E(detail(r))}</small>${badge(key)}</article>`,
          )
          .join(
            "",
          )}${subset.length > 4 ? `<small>${locale === "en" ? "More records in the list below" : "بقية السجلات في القائمة أدناه"}</small>` : ""}${!subset.length ? `<small>${text("لا توجد سجلات")}</small>` : ""}</div>`;
      })
      .join("")}</div></section>`;
  }
  function treeHTML(s) {
    const branches = s.branches || [],
      departments = s.departments || [],
      positions = s.positions || [],
      assignments = s.org_assignments || [];
    if (!branches.length) return "";
    return section(
      text("هيكل المنشأة"),
      `<div class="org-tree"><details open><summary>${icon("building-2")}<strong data-user-content>${E(s.ui_brand.display_name)}</strong><small>${number(branches.length)} ${locale === "en" ? "branches" : "فروع"}</small></summary>${branches
        .map(
          (b) =>
            `<details open><summary>${icon("building-2")}<strong data-user-content>${E(b.name)}</strong><small>${number(departments.filter((d) => d.branch === b.id).length)}</small></summary>${departments
              .filter((d) => d.branch === b.id)
              .map(
                (d) =>
                  `<details><summary>${icon("network")}<strong data-user-content>${E(d.name)}</strong><small>${number(positions.filter((p) => p.department === d.id).length)}</small></summary>${positions
                    .filter((p) => p.department === d.id)
                    .map(
                      (p) =>
                        `<details><summary>${icon("briefcase-business")}<strong data-user-content>${E(p.title || p.name)}</strong><small>${number(assignments.filter((a) => a.position === p.id).length)}</small></summary>${assignments
                          .filter((a) => a.position === p.id)
                          .map(
                            (a) =>
                              `<div class="tree-person">${icon("user-round")}<span data-user-content>${E(a.name || a.employee_name || "#" + a.employee)}</span></div>`,
                          )
                          .join("")}</details>`,
                    )
                    .join("")}</details>`,
              )
              .join("")}</details>`,
        )
        .join("")}</details></div>`,
    );
  }
  function openDialog(label, html) {
    const d = $("workspaceDialog");
    if (d.open) d.close();
    $("workspaceDialogTitle").textContent = label;
    $("workspaceDialogBody").innerHTML = html;
    d.showModal();
    history.pushState({ madarDialog: true }, "", location.pathname);
    translatedDOM(d);
    hintify(d);
    return d;
  }
  function personalSettings() {
    if (!state()) return;
    const p = prefs(),
      metrics = state().ui_dashboard?.metrics || [],
      ordered = [
        ...p.widget_order.filter((k) => metrics.some((m) => m.key === k)),
        ...metrics
          .filter((m) => !p.widget_order.includes(m.key))
          .map((m) => m.key),
      ];
    openDialog(
      text("تفضيلات العرض"),
      `<p class="muted">${text("تفضيلاتك محفوظة لهذا الحساب فقط.")}</p><form method="post" id="displayPreferences"><label>${text("اللغة")}<select name="locale"><option value="ar" ${locale === "ar" ? "selected" : ""}>العربية</option><option value="en" ${locale === "en" ? "selected" : ""}>English</option></select></label><label>${text("كثافة العرض")}<select name="density"><option value="comfortable" ${p.density === "comfortable" ? "selected" : ""}>${text("مريح")}</option><option value="compact" ${p.density === "compact" ? "selected" : ""}>${text("مضغوط")}</option></select></label><label>${text("تنسيق الأرقام")}<select name="number_style"><option value="latn" ${p.number_style === "latn" ? "selected" : ""}>0123456789</option></select></label><label>${text("تنسيق التاريخ")}<select name="date_style"><option value="iso" ${p.date_style === "iso" ? "selected" : ""}>YYYY-MM-DD</option><option value="dmy" ${p.date_style === "dmy" ? "selected" : ""}>DD/MM/YYYY</option></select></label><label class="full-width"><input type="checkbox" name="sidebar_collapsed" ${p.sidebar_collapsed ? "checked" : ""}>${text("القائمة الجانبية المطوية")}</label><fieldset><legend>${text("ترتيب المؤشرات")}</legend><ul class="preference-order">${ordered
        .map((k) => {
          const m = metrics.find((x) => x.key === k);
          return `<li data-widget-key="${k}"><label><input type="checkbox" data-widget-visible ${p.widget_order.includes(k) ? "checked" : ""}><span>${E(text(m.label))}</span></label><span></span><button type="button" class="secondary" data-widget-move="-1" aria-label="${text("إلى أعلى")}">${icon("chevron-right")}</button><button type="button" class="secondary" data-widget-move="1" aria-label="${text("إلى أسفل")}">${icon("chevron-left")}</button></li>`;
        })
        .join(
          "",
        )}</ul></fieldset><button>${text("حفظ التفضيلات")}</button></form>`,
    );
    $("displayPreferences")
      .querySelectorAll("[data-widget-move]")
      .forEach(
        (b) =>
          (b.onclick = () => {
            const li = b.closest("li"),
              direction = +b.dataset.widgetMove,
              other =
                direction < 0
                  ? li.previousElementSibling
                  : li.nextElementSibling;
            if (other) direction < 0 ? li.before(other) : li.after(other);
          }),
      );
    $("displayPreferences").onsubmit = async (e) => {
      e.preventDefault();
      const f = e.currentTarget,
        data = Object.fromEntries(new FormData(f)),
        patch = {
          locale: data.locale,
          density: data.density,
          number_style: data.number_style,
          date_style: data.date_style,
          sidebar_collapsed: f.elements.sidebar_collapsed.checked,
          widget_order: [...f.querySelectorAll("[data-widget-key]")]
            .filter((li) => li.querySelector("input").checked)
            .map((li) => li.dataset.widgetKey),
        },
        v = bridge.version();
      const button = f.querySelector("button:not([type=button])");
      button.disabled = true;
      try {
        await flushPreferences();
        const r = await bridge.api("ui/preferences", {
          revision: state().ui_preferences.revision,
          patch,
        });
        if (v !== bridge.version() || !state()) return;
        state().ui_preferences = r.id;
        $("workspaceDialog").close();
        dashboardKey = "";
        applyIdentity();
        translatedDOM($("login"));
        requestRender();
        notify(text("تم حفظ تفضيلات العرض"));
      } catch (err) {
        notify(err.message, true);
        button.disabled = false;
      }
    };
  }
  function problemReport() {
    if (!state()) return;
    openDialog(
      text("بلّغ عن مشكلة"),
      `<p class="muted">${text("يصل بلاغك إلى مدير النظام داخل النظام، مع الصفحة الحالية ودورك ووقت الإرسال.")}</p><form method="post" id="problemReportForm" novalidate><label class="full-width">${text("نوع المشكلة (اختياري)")}<select name="category"><option value="">${text("بدون تحديد")}</option><option value="bug">${text("عطل")}</option><option value="slow">${text("بطء")}</option><option value="data">${text("بيانات")}</option><option value="suggestion">${text("اقتراح")}</option><option value="other">${text("أخرى")}</option></select></label><label class="full-width">${text("وصف المشكلة")}<textarea name="description" required maxlength="2000" rows="4" placeholder="${text("صف المشكلة باختصار: ماذا حدث؟")}"></textarea></label><p class="field-error full-width" id="problemReportError" role="alert" hidden></p><button>${text("إرسال البلاغ")}</button></form>`,
    );
    const form = $("problemReportForm");
    form.elements.description.focus();
    form.onsubmit = async (e) => {
      e.preventDefault();
      const error = $("problemReportError"),
        description = form.elements.description.value.trim(),
        button = form.querySelector("button");
      const fail = (message) => {
        error.textContent = text(message);
        error.hidden = false;
        button.disabled = false;
      };
      if (!description) {
        fail("وصف المشكلة إلزامي: اكتب وصفًا قصيرًا للمشكلة في حقل الوصف قبل الإرسال");
        form.elements.description.focus();
        return;
      }
      error.hidden = true;
      button.disabled = true;
      try {
        await bridge.api("problem-reports/submit", {
          description,
          category: form.elements.category.value,
          page: bridge.page(),
        });
        $("workspaceDialog").close();
        notify(text("تم إرسال بلاغك"));
      } catch (err) {
        fail(err.message);
      }
    };
  }
  async function notifications() {
    if (!state()) return;
    await bridge.ensure?.("notices");
    const s = state();
    if (!s) return;
    const rows = [
      ...(s.residency_alerts || []).map((a) => ({
        message: a.message,
        at: a.expiry,
        read_at: null,
      })),
      ...(s.approval_notices || []),
      ...(s.automation_notices || []),
    ];
    openDialog(
      text("مركز الإشعارات"),
      rows.length
        ? `<ul class="activity-list">${rows
            .slice(0, 30)
            .map(
              (r) =>
                `<li><span class="activity-symbol">${icon(r.read_at ? "circle-check" : "bell")}</span><div class="activity-content"><strong data-user-content>${E(r.title || r.message || r.subject || r.body || "#" + r.id)}</strong><small data-user-content>${E(r.at || r.created_at || "")}</small></div>${r.read_at ? "" : badge("pending")}</li>`,
            )
            .join(
              "",
            )}</ul>${(s.allowed_pages || []).includes("notices") ? `<button type="button" class="secondary" data-ui-nav="notices">${text("عرض جميع السجلات")}</button>` : ""}`
        : empty("لا توجد إشعارات", "تمت قراءة جميع الإشعارات"),
    );
  }
  // Page shortcuts for global search: only the current role's allowed
  // pages, matched on the Arabic and English titles. Pure navigation —
  // no data scope is widened (server search results stay as they were).
  function pageSearchResults(value) {
    const norm = (x) => normSearch(x).trim();
    const q = norm(value);
    if (q.length < 2) return [];
    const s = state();
    const allowed = s?.allowed_pages || [];
    let rows = allowed
      .filter((p) =>
        [bridge?.titles()?.[p], routeEnglish[p], p].some((t) =>
          norm(t).includes(q),
        ),
      )
      .map((p) => ({
        type: "page",
        page: p,
        title: title(p),
        detail: locale === "en" ? "Page" : "صفحة",
      }));
    // The employee's own file/services: by their own name (bootstrap
    // employee_name) or by ملفي/خدماتي/my profile wording.
    const ownPage = allowed.includes("selfService")
      ? "selfService"
      : allowed.includes("home")
        ? "home"
        : null;
    const ownWords = ["ملفي", "خدماتي", "my profile", "my services"];
    if (
      ownPage &&
      s?.employee_id &&
      (ownWords.some((w) => norm(w).includes(q) || q.includes(norm(w))) ||
        (s.employee_name && norm(s.employee_name).includes(q))) &&
      !rows.some((r) => r.page === ownPage && r.type === "own")
    ) {
      rows = rows.filter((r) => r.page !== ownPage);
      rows.unshift({
        type: "own",
        page: ownPage,
        title:
          locale === "en"
            ? "My profile & services"
            : "ملفي وخدماتي الذاتية",
        detail: s.employee_name || "",
      });
    }
    return rows.slice(0, 8);
  }
  function searchDialog() {
    if (!state()) return;
    openDialog(
      text("البحث"),
      `<label>${text("ابحث في مساحة العمل")}<input id="globalQuery" type="search" autocomplete="off" placeholder="${text("اكتب حرفين على الأقل")}" minlength="2"></label><div id="globalResults" role="status">${E(text("اكتب حرفين على الأقل"))}</div>`,
    );
    const input = $("globalQuery");
    let timer,
      request = 0;
    input.oninput = () => {
      clearTimeout(timer);
      const value = input.value.trim(),
        counter = ++request,
        v = bridge.version();
      if (value.length < 2) {
        $("globalResults").textContent = text("اكتب حرفين على الأقل");
        return;
      }
      timer = setTimeout(async () => {
        if (!$("workspaceDialog").open) return;
        const pageRows = pageSearchResults(value);
        const renderRows = (rows) => {
          $("globalResults").innerHTML = rows.length
            ? `<ul class="search-results">${rows.map((x, i) => `<li><button type="button" data-search-result="${i}">${icon(x.type === "employee" || x.type === "own" ? "user-round" : x.type === "department" ? "building-2" : x.type === "page" ? routeIcon(x.page) : "briefcase-business")}<span><strong data-user-content>${E(x.title)}</strong><small data-user-content>${E(x.detail)}</small></span></button></li>`).join("")}</ul>`
            : empty("لا توجد نتائج متاحة", "حسب نطاق الحساب الحالي");
          $("globalResults")
            .querySelectorAll("[data-search-result]")
            .forEach(
              (b) =>
                (b.onclick = () => {
                  const item = rows[+b.dataset.searchResult];
                  $("workspaceDialog").close();
                  navigate(item.page);
                  if (item.type === "employee") {
                    setTimeout(() => {
                      const field = $("employeeSearch");
                      if (field) {
                        field.value = item.title;
                        field.dispatchEvent(
                          new Event("input", { bubbles: true }),
                        );
                      }
                    }, 50);
                  }
                }),
            );
        };
        if (!pageRows.length) $("globalResults").innerHTML = skeleton();
        try {
          const r = await bridge.api("ui/search", { query: value });
          if (
            counter !== request ||
            v !== bridge.version() ||
            !state() ||
            !$("workspaceDialog").open
          )
            return;
          const rows = [
            ...pageRows,
            ...(r.id.results || []).filter((x) =>
              (state().allowed_pages || []).includes(x.page),
            ),
          ];
          renderRows(rows);
        } catch (e) {
          if (v !== bridge.version() || !$("globalResults")) return;
          // Page shortcuts are local; keep them usable if the server
          // search fails instead of replacing them with the error.
          if (pageRows.length) renderRows(pageRows);
          else $("globalResults").textContent = e.message;
        }
      }, 260);
    };
    input.focus();
  }

  function renderBranding() {
    const b = state().ui_brand;
    if (!b.can_manage) {
      $("content").innerHTML = empty(
        locale === "en"
          ? "This section requires an unrestricted administrator"
          : "هذا القسم متاح لمسؤول المنشأة غير المقيد فقط",
        "",
      );
      return;
    }
    $("content").innerHTML =
      `<div class="brand-preview"><div class="brand-preview-header"><span class="company-avatar">${b.has_logo ? `<img src="${E(b.logo_url)}" alt="">` : E(b.short_name.slice(0, 1))}</span><div><small>${text("معاينة الهوية")}</small><h2 data-user-content>${E(b.display_name)}</h2><p class="muted" data-user-content>${E(b.letterhead)}</p></div></div></div>${section(text("هوية المنشأة"), `<p>${locale === "en" ? "Identity is stored for this organization only. Colors must pass 4.5:1 white-text contrast. Any logo size is accepted and resized automatically; metadata is removed." : "تُحفظ الهوية لهذه المنشأة فقط. يجب أن تحقق الألوان تباين 4.5:1 مع النص الأبيض. يُقبل الشعار بأي حجم ويُصغّر تلقائيًا وتُزال بياناته الإضافية."}</p><form method="post" id="brandForm" class="brand-editor"><label>${text("الاسم المعروض")}<input name="display_name" value="${E(b.display_name)}" maxlength="120" required></label><label>${text("الاسم المختصر")}<input name="short_name" value="${E(b.short_name)}" maxlength="24" required></label><label>${text("اللون الأساسي")}<div class="brand-color-row"><input type="color" id="brandPrimaryPicker" value="${E(b.primary_color)}" aria-label="${text("اللون الأساسي")}"><input name="primary_color" value="${E(b.primary_color)}" pattern="#[0-9a-fA-F]{6}" required></div></label><label>${text("اللون الثانوي")}<div class="brand-color-row"><input type="color" id="brandSecondaryPicker" value="${E(b.secondary_color)}" aria-label="${text("اللون الثانوي")}"><input name="secondary_color" value="${E(b.secondary_color)}" pattern="#[0-9a-fA-F]{6}" required></div></label><label>${text("شعار المنشأة")}<input type="file" name="logo" accept="image/png,image/jpeg,image/webp,image/gif"><small>${locale === "en" ? "PNG / JPG / WebP — any size, resized automatically" : "PNG أو JPG أو WebP — أي حجم، يُصغّر تلقائيًا"}</small></label><label><input type="checkbox" name="remove_logo">${text("إزالة الشعار الحالي")}</label><label>${text("اللغة الافتراضية")}<select name="default_language"><option value="ar" ${b.default_language === "ar" ? "selected" : ""}>العربية</option><option value="en" ${b.default_language === "en" ? "selected" : ""}>English</option></select></label><label>${text("تنسيق الأرقام")}<select name="number_style"><option value="latn" ${b.number_style === "latn" ? "selected" : ""}>0123456789</option></select></label><label>${text("تنسيق التاريخ")}<select name="date_style"><option value="iso" ${b.date_style === "iso" ? "selected" : ""}>YYYY-MM-DD</option><option value="dmy" ${b.date_style === "dmy" ? "selected" : ""}>DD/MM/YYYY</option></select></label><label>${text("معرف صفحة الدخول")}<input name="public_slug" value="${E(b.public_slug || "")}" maxlength="60" pattern="[a-z0-9][a-z0-9-]{2,59}" dir="ltr"></label><label class="full-width"><input name="public_enabled" type="checkbox" ${b.public_enabled ? "checked" : ""}>${text("نشر هوية صفحة الدخول للعامة")}</label><p class="brand-note muted">${locale === "en" ? "Publishing makes the name, logo, login colors and support text public at /?workspace=identifier. Employee data and internal letterheads remain private." : "النشر يجعل الاسم والشعار وألوان الدخول ونص المساعدة عامة عبر /?workspace=المعرف. لا تُنشر بيانات الموظفين أو الترويسات الداخلية."}</p><label class="full-width">${text("ترويسة المستندات")}<textarea name="letterhead" maxlength="400">${E(b.letterhead)}</textarea></label><label class="full-width">${text("نص المساعدة في صفحة الدخول")}<textarea name="support_text" maxlength="300">${E(b.support_text)}</textarea></label><button>${text("حفظ تخصيص المنشأة")}</button></form>`)}`;
    const f = $("brandForm");
    const preview = document.querySelector(".brand-preview");
    const updatePreview = () => {
      preview.querySelector("h2").textContent = f.elements.display_name.value;
      preview.querySelector("p").textContent = f.elements.letterhead.value;
      const color = f.elements.secondary_color.value;
      if (/^#[0-9a-fA-F]{6}$/.test(color)) {
        const channels = [1, 3, 5]
          .map((i) => parseInt(color.slice(i, i + 2), 16) / 255)
          .map((x) =>
            x <= 0.04045 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4,
          );
        if (
          1.05 /
            (channels.reduce(
              (n, x, i) => n + x * [0.2126, 0.7152, 0.0722][i],
              0,
            ) +
              0.05) >=
          4.5
        )
          preview.querySelector("h2").style.color = color;
      }
    };
    f.addEventListener("input", updatePreview);

    for (const [picker, name] of [
      ["brandPrimaryPicker", "primary_color"],
      ["brandSecondaryPicker", "secondary_color"],
    ])
      $(picker).oninput = (e) => {
        f.elements[name].value = e.target.value;
        f.dataset.dirty = "true";
      };
    f.onsubmit = async (e) => {
      e.preventDefault();
      const d = Object.fromEntries(new FormData(f));
      d.revision = b.revision;
      d.public_enabled = f.elements.public_enabled.checked;
      d.remove_logo = f.elements.remove_logo.checked;
      const file = f.elements.logo.files[0];
      delete d.logo;
      if (file) {
        try {
          d.logo = await compressLogo(file);
        } catch {
          notify(
            locale === "en"
              ? "Unsupported logo format; use PNG, JPG or WebP"
              : "صيغة الشعار غير مدعومة؛ استخدم PNG أو JPG أو WebP",
            true,
          );
          return;
        }
      }
      const v = bridge.version();
      try {
        const r = await bridge.api("ui/brand", d);
        if (v !== bridge.version() || !state()) return;
        state().ui_brand = r.id;
        f.dataset.dirty = "false";
        drafts = [];
        applyIdentity();
        bridge.render();
        notify(text("تم حفظ هوية المنشأة"));
      } catch (err) {
        const el = err.field && f.elements[err.field];
        if (el) {
          f.querySelectorAll(".field-error").forEach((n) => n.remove());
          const note = document.createElement("small");
          note.className = "field-error";
          note.setAttribute("role", "alert");
          note.textContent = text(err.message);
          el.insertAdjacentElement("afterend", note);
          el.focus({ preventScroll: false });
        } else notify(err.message, true);
      }
    };
  }
  // ---- Welcome message + first-use guide (items 8+9) ----
  // Shown once, only after full entry (activation password changed and
  // MFA enrolled): the server flag ui_preferences.welcome_seen is stored
  // per user, and established users are exempted server-side. Reopenable
  // any time from the user guide. Steps are per persona group; the nav
  // button renders only when the page is within the user's scope.
  const WELCOME_STEPS = {
    employee: [
      ["selfService", "ملفي وطلباتي", "من «خدماتي الذاتية» ترى ملفك وإجازاتك وطلباتك ومستنداتك، وتقدّم طلب إجازة أو طلبًا مخصصًا وتتابع حالته.", "My profile and requests", "Under Self-service you see your profile, leave, requests and documents, submit leave or custom requests, and track their status."],
      ["payslips", "راتبي وحضوري", "كشوف راتبك في «كشوف وتعريفات الرواتب»، وتصحيح بصمة أو طلب دوام من «طلبات الدوام وتصحيح البصمة».", "My pay and attendance", "Your payslips are under Payslips, and fingerprint corrections or work-time requests under Attendance requests."],
      ["tasks", "مهامي وإشعاراتي", "مهامك المسندة إليك في «المهام والإنابات»، وكل جديد يصلك في الإشعارات أعلى الشاشة.", "My tasks and notices", "Your assigned work is under Tasks, and everything new reaches you in the notifications at the top."],
    ],
    supervisor: [
      ["employees", "فريقي", "من «الموظفون» ترى فريقك المباشر وحضورهم وملفاتهم ضمن نطاقك فقط.", "My team", "Under Employees you see your direct team, their attendance and files, within your scope only."],
      ["reviewInbox", "الموافقات", "طلبات فريقك بانتظار قرارك في «صندوق الموافقات الموحد»: راجع واعتمد أو ارفض بتعليق.", "Approvals", "Your team's requests awaiting your decision are in the unified Approval inbox: review, approve, or reject with a comment."],
      ["tasks", "المهام والأداء", "أسند مهام لفريقك وتابعها من «المهام والإنابات»، وقيّم أداءهم من صفحة الأداء.", "Tasks and performance", "Assign and track team tasks under Tasks, and assess performance from the Performance page."],
    ],
    manager: [
      ["employees", "فريقي", "من «الموظفون» ترى المشرفين والموظفين تحتك بتسلسل كامل ضمن نطاقك.", "My team", "Under Employees you see the supervisors and employees under you, in full hierarchy within your scope."],
      ["reviewInbox", "الموافقات", "ما بانتظار قرارك في «صندوق الموافقات الموحد»، وسلاسل الطلبات كاملة في «مركز الموافقات».", "Approvals", "What awaits your decision is in the unified Approval inbox, and full request chains in the Approvals center."],
      ["tasks", "المهام والتقارير", "مهام فريقك في «المهام والإنابات»، ومؤشرات نطاقك في «التقارير والتحليلات».", "Tasks and reports", "Team tasks are under Tasks, and your scope's indicators under Reports and analytics."],
    ],
    hr: [
      ["employees", "الموظفون", "ملفات الموظفين وبطاقاتهم والبحث والتصدير من «الموظفون»، وإضافة موظف تنشئ حساب دخوله ورمز تفعيله.", "Employees", "Employee files, cards, search and export are under Employees; adding an employee creates their login account and activation code."],
      ["reviewInbox", "الطلبات والموافقات", "طلبات الإجازات والدوام والطلبات المخصصة بانتظارك في «صندوق الموافقات الموحد».", "Requests and approvals", "Leave, attendance and custom requests awaiting you are in the unified Approval inbox."],
      ["reports", "التقارير", "تقارير الحضور والإجازات والموظفين من «التقارير والتحليلات»، ضمن نطاق صلاحيتك.", "Reports", "Attendance, leave and employee reports are under Reports and analytics, within your permission scope."],
    ],
    hr_manager: [
      ["employees", "الموظفون", "ملفات الموظفين وبطاقاتهم من «الموظفون»، ومنح الصلاحيات الإضافية من «الأدوار والصلاحيات المخصصة».", "Employees", "Employee files and cards are under Employees, and extra permission grants under Roles and custom permissions."],
      ["reviewInbox", "الطلبات والموافقات", "كل الطلبات بانتظار قرارك في «صندوق الموافقات الموحد»، بما فيها اعتماد الرواتب.", "Requests and approvals", "All requests awaiting your decision are in the unified Approval inbox, including payroll approval."],
      ["reports", "التقارير والرواتب", "تقاريرك في «التقارير والتحليلات»، ومسيرات الرواتب واعتمادها في «مسيرات الرواتب».", "Reports and payroll", "Your reports are under Reports and analytics, and payroll runs and their approval under Payroll runs."],
    ],
    finance: [
      ["payroll", "مسيرات الرواتب", "أنشئ مسودة المسير من «مسيرات الرواتب»، راجعها، ثم الاعتماد النهائي للصرف خطوة مستقلة.", "Payroll runs", "Create the run draft under Payroll runs, review it, then final approval for payment is a separate step."],
      ["payslips", "الكشوف والبنوك", "كشوف الرواتب وتعريفاتها في «كشوف وتعريفات الرواتب»، وحسابات التحويل في «الحسابات البنكية».", "Payslips and banking", "Payslips and salary certificates are under Payslips, and transfer accounts under Bank accounts."],
      ["loans", "السلف والأقساط", "طلبات السلف وأقساطها في «السلف والأقساط»، والمستحق منها يُقترح في مسودة مسير شهره.", "Loans and installments", "Loan requests and installments are under Loans; due installments are proposed in that month's payroll draft."],
    ],
    payroll: [
      ["payroll", "مسيرات الرواتب", "أنشئ مسودة المسير من «مسيرات الرواتب»، راجعها، ثم الاعتماد النهائي للصرف خطوة مستقلة.", "Payroll runs", "Create the run draft under Payroll runs, review it, then final approval for payment is a separate step."],
      ["payslips", "الكشوف والبنوك", "كشوف الرواتب وتعريفاتها في «كشوف وتعريفات الرواتب»، وحسابات التحويل في «الحسابات البنكية».", "Payslips and banking", "Payslips and salary certificates are under Payslips, and transfer accounts under Bank accounts."],
      ["loans", "السلف والأقساط", "أقساط السلف المستحقة تُقترح تلقائيًا في مسودة مسير رواتب شهرها قبل المراجعة.", "Loans and installments", "Due loan installments are proposed automatically in that month's payroll draft before review."],
    ],
    admin: [
      ["organization", "إعدادات المنشأة", "بيانات المنشأة وسياساتها في «إعدادات المنشأة»، والشعار والألوان في «هوية المنشأة».", "Organization settings", "Organization data and policies are under Organization settings, and logo and colors under Organization identity."],
      ["access", "الأدوار والصلاحيات", "أدوار الموظفين ومنح الصلاحيات وإظهار الصفحات وإخفاؤها من «الأدوار والصلاحيات المخصصة».", "Roles and permissions", "Employee roles, permission grants, and page show/hide are under Roles and custom permissions."],
      ["security", "الأمان والتدقيق", "العمليات الحساسة ومن قام بها ومتى في «الأمان وسجل التدقيق»، والمصادقة الثنائية إلزامية للجميع.", "Security and audit", "Sensitive operations, who did them and when, are under Security and audit log; two-factor authentication is mandatory for everyone."],
    ],
  };
  let welcomeShown = false;
  function markWelcomeSeen() {
    const s = state();
    if (!s || s.ui_preferences?.values?.welcome_seen) return;
    s.ui_preferences.values.welcome_seen = true;
    queuePreference({ welcome_seen: true });
    flushPreferences();
  }
  function welcomeDialog() {
    const s = state() || {},
      persona = WELCOME_STEPS[s.persona] ? s.persona : "employee",
      steps = WELCOME_STEPS[persona],
      allowed = new Set(s.allowed_pages || []),
      name = (s.employee_name || "").trim(),
      en = locale === "en",
      greeting = en
        ? name
          ? `Welcome, <span data-user-content>${E(name)}</span>`
          : "Welcome to Lana HR"
        : name
          ? `أهلًا بك، <span data-user-content>${E(name)}</span>`
          : "أهلًا بك في لانا HR";
    const d = openDialog(
      en ? "Welcome to Lana HR" : "أهلًا بك في لانا HR",
      `<div class="welcome-guide">
        <p class="welcome-greeting">${greeting}</p>
        <p class="muted">${en
          ? "Your account is ready. These three steps are the fastest way into your daily work:"
          : "حسابك جاهز. هذه ثلاث خطوات تختصر عليك بداية العمل اليومي:"}</p>
        <ol class="welcome-steps">${steps
          .map(
            ([page, arTitle, arBody, enTitle, enBody], i) =>
              `<li><span class="welcome-step-number" aria-hidden="true">${i + 1}</span><div><strong>${E(en ? enTitle : arTitle)}</strong><p>${E(en ? enBody : arBody)}</p>${
                allowed.has(page)
                  ? `<button type="button" class="secondary" data-ui-nav="${page}">${en ? "Take me there" : "خذني هناك"}: ${E(title(page))}</button>`
                  : ""
              }</div></li>`,
          )
          .join("")}</ol>
        <p class="muted">${en
          ? "Need help with anything? Open the user guide at the bottom of the sidebar and ask in your own words. You can reopen this guide from there any time."
          : "تحتاج مساعدة في أي شيء؟ افتح «دليل الاستخدام» أسفل القائمة الجانبية واسأل بصيغتك، ومنه تعيد فتح هذا الشرح متى شئت."}</p>
        <div class="record-actions"><button type="button" id="welcomeStart">${en ? "Get started" : "ابدأ الآن"}</button></div>
      </div>`,
    );
    const onClose = () => {
      d.removeEventListener("close", onClose);
      markWelcomeSeen();
    };
    d.addEventListener("close", onClose);
    $("welcomeStart").onclick = () => history.back();
    $("welcomeStart").focus();
  }
  function maybeWelcome() {
    const s = state();
    if (!s || welcomeShown || previewView) return;
    if (s.ui_preferences?.values?.welcome_seen) return;
    const sec = s.account_security || {};
    // Never during the forced password change or MFA enrolment gates,
    // and never on top of another dialog (e.g. recovery codes).
    if (sec.must_change_password || (sec.required && !sec.enabled)) return;
    if ($("app").hidden) return;
    for (const id of ["workspaceDialog", "profileDialog", "accountDialog"])
      if ($(id)?.open) return;
    welcomeShown = true;
    welcomeDialog();
  }
  function help(recovery = false) {
    const label = recovery
      ? text("المساعدة في استعادة الحساب")
      : text("دليل الاستخدام");
    if (!recovery && !window.MadarHelpBot) {
      openDialog(label, `<p class="muted">${text("جارٍ التحميل…")}</p>`);
      ensureHelpBot().then(() => help(false)).catch(() =>
        openDialog(label, `<p>تعرض القائمة الخدمات المتاحة لحسابك فقط.</p>`));
      return;
    }
    if (recovery) {
      openDialog(
        label,
        recovery
          ? `<p>${locale === "en" ? "Use a saved MFA recovery code in the authentication-code field. If the password or recovery codes are unavailable, contact an authorized organization administrator. There is no unauthenticated password-reset email endpoint." : "استخدم رمز استرداد MFA محفوظًا في حقل رمز المصادقة. إذا تعذر الوصول إلى كلمة المرور أو رموز الاسترداد فتواصل مع مسؤول المنشأة المخوّل. لا تُرسل كلمات مرور أو رموز مصادقة في رسائل الدعم."}</p><p class="muted">${locale === "en" ? "An authorized server operator can use the documented reset procedure, which revokes sessions." : "يمكن لمشغل خادم مخوّل تنفيذ آلية الاستعادة الموثقة التي تلغي الجلسات."}</p>`
          : `<p>تعرض القائمة الخدمات المتاحة لحسابك فقط.</p>`,
      );
      return;
    }
    const bot = window.MadarHelpBot,
      s = state() || {},
      persona = s.persona || s.role || "employee",
      suggestions = bot.SUGGESTIONS[persona] || bot.SUGGESTIONS.employee;
    openDialog(
      label,
      `<div class="help-bot">
        <div class="help-bot-log" id="helpBotLog" aria-live="polite">
          <div class="help-msg bot"><strong>مساعد لانا HR</strong><p>أهلًا! اسألني عن أي شيء في النظام: كيف يعمل، كيف تضيف، أو أين تروح. مثال: «كيف أضيف موظف؟» أو «وين الرواتب؟»</p></div>
        </div>
        <div class="help-bot-chips" id="helpBotChips"><button type="button" class="secondary" id="welcomeReopen">${locale === "en" ? "First-use guide" : "شرح أول استخدام"}</button>${suggestions
          .map((q) => `<button type="button" class="secondary" data-help-q="${E(q)}">${E(q)}</button>`)
          .join("")}</div>
        <form method="post" class="help-bot-form" id="helpBotForm">
          <label class="sr-only" for="helpBotInput">سؤالك عن النظام</label>
          <input id="helpBotInput" autocomplete="off" maxlength="300" placeholder="اكتب سؤالك عن النظام…">
          <button type="submit">اسأل</button>
        </form>
      </div>`,
    );
    const log = $("helpBotLog"),
      input = $("helpBotInput");
    $("welcomeReopen").onclick = () => welcomeDialog();
    const scroll = () => { log.scrollTop = log.scrollHeight; };
    const ask = (question) => {
      const q = String(question || "").trim();
      if (!q) return;
      log.insertAdjacentHTML("beforeend",
        `<div class="help-msg user"><p>${E(q)}</p></div>`);
      const a = bot.answer(q, s.allowed_pages || []);
      let html;
      if (a.kind === "offtopic") {
        html = `<p>أنا مساعد دليل نظام لانا HR فقط، أرد على أسئلة استخدام النظام. جرّب تسألني: «كيف أطلب إجازة؟» أو «وين كشف راتبي؟»</p>`;
      } else if (a.kind === "unknown") {
        html = `<p>ما وجدت جوابًا دقيقًا لسؤالك في الدليل. جرّب صياغة أقصر مثل «إضافة موظف» أو «اعتماد طلب»${a.related.length ? "، أو اختر من المواضيع القريبة:" : "."}</p>`;
      } else {
        const e = a.entry;
        html = `<strong>${E(e.title)}</strong><ol>${e.steps.map((x) => `<li>${E(x)}</li>`).join("")}</ol>` +
          (e.note ? `<p class="muted">${E(e.note)}</p>` : "") +
          (a.canOpen
            ? `<button type="button" data-ui-nav="${e.page}">خذني هناك: ${E(title(e.page))}</button>`
            : `<p class="muted">هذه الصفحة خارج صلاحية حسابك حاليًا؛ يملكها: ${E(e.owner)}. اطلبها من مدير الموارد البشرية أو مدير النظام إن احتجتها.</p>`);
      }
      const related = (a.related || []).filter(Boolean);
      if (related.length)
        html += `<div class="help-bot-related"><span>مواضيع قريبة:</span>${related
          .map((r) => `<button type="button" class="secondary" data-help-q="كيف ${E(r.title)}؟">${E(r.title)}</button>`)
          .join("")}</div>`;
      log.insertAdjacentHTML("beforeend",
        `<div class="help-msg bot">${html}</div>`);
      scroll();
    };
    $("helpBotForm").onsubmit = (ev) => {
      ev.preventDefault();
      ask(input.value);
      input.value = "";
      input.focus();
    };
    $("workspaceDialogBody").addEventListener("click", (ev) => {
      const b = ev.target.closest("[data-help-q]");
      if (b) ask(b.dataset.helpQ);
    });
    input.focus();
  }
  function defer(p, rerender) {
    const url = window.MadarViewManifest?.[p];
    if (!url) return false;
    const entry = loadedViews.get(url);
    if (entry?.loaded) return false;
    loadingView = true;
    if (!entry) {
      const script = document.createElement("script"),
        v = bridge.version();
      script.src = url;
      loadedViews.set(url, { script, loaded: false });
      script.onload = () => {
        loadingView = false;
        loadedViews.set(url, { script, loaded: true });
        if (state() && bridge.version() === v && bridge.page() === p)
          rerender();
      };
      script.onerror = () => {
        loadingView = false;
        loadedViews.delete(url);
        if (state() && bridge.page() === p) {
          $("content").innerHTML = section(
            locale === "en" ? "Section unavailable" : "تعذر تحميل القسم",
            `<p role="alert">${locale === "en" ? "The section could not be loaded. Your data was not changed." : "تعذر تحميل القسم. لم تتغير بياناتك."}</p><button id="retryView">${text("إعادة المحاولة")}</button>`,
          );
          $("retryView").onclick = rerender;
        }
      };
      document.head.append(script);
    }
    $("content").innerHTML = skeleton();
    return true;
  }
  function begin() {
    if (!bridge) return;
    applyPreview();
    loadingView = false;
    $("content").setAttribute("aria-busy", "true");
    counters = new Map();
    rendering = true;
    document.body.dataset.area = area(bridge.page());
    dashboardKey = "";
    queueMicrotask(() => {
      rendering = false;
      refresh();
      preloadIdleBundles();
    });
  }
  function decorateStatus() {
    const codes = {
      نشط: "active",
      نشطة: "active",
      معتمد: "approved",
      معتمدة: "approved",
      مرفوض: "rejected",
      مرفوضة: "rejected",
      "قيد المراجعة": "pending",
      مسودة: "draft",
      "تمت المراجعة": "reviewed",
      مكتمل: "completed",
      مكتملة: "completed",
      مغلقة: "closed",
      متأخر: "overdue",
      ملغاة: "cancelled",
      مؤرشف: "cancelled",
    };
    for (const el of $("content").querySelectorAll(
      ".pill:not([data-status])",
    )) {
      const code = codes[el.textContent.trim()];
      if (code) {
        el.dataset.status = code;
        el.classList.add("status-badge");
        el.innerHTML =
          icon(
            code === "pending" ? "clock" : code === "rejected" ? "x" : "check",
          ) + E(text(el.textContent.trim()));
      }
    }
  }
  function wrapForms() {
    for (const f of document.querySelectorAll(
      "#content form,#workspaceDialog form",
    )) {
      if (f.dataset.madarWrapped || !f.onsubmit) continue;
      const original = f.onsubmit;
      f.dataset.madarWrapped = "true";
      f.onsubmit = async function (e) {
        e.preventDefault();
        if (f.dataset.submitting === "true") return;
        f.dataset.submitting = "true";
        f.setAttribute("aria-busy", "true");
        const buttons = [...f.querySelectorAll("button:not([type=button])")],
          disabled = buttons.map((b) => b.disabled);
        buttons.forEach((b) => (b.disabled = true));
        try {
          await original.call(f, e);
        } finally {
          if (f.isConnected) {
            f.dataset.submitting = "false";
            f.removeAttribute("aria-busy");
            buttons.forEach((b, i) => (b.disabled = disabled[i]));
          }
        }
      };
    }
  }
  function refresh() {
    if (rendering || !state()) return;
    applyPreview();
    ensurePreviewBanner();
    applyIdentity();
    decorateNav();
    if (loadingView) {
      $("content").setAttribute("aria-busy", "true");
      pageHeader();
      return;
    }
    if (bridge.page() === "home") renderDashboard();
    else scopedExtras();
    pageHeader();
    $("content").setAttribute(
      "aria-busy",
      String(
        !!$("content").querySelector(".skeleton-panel") ||
          $("content").textContent.includes("جارٍ فحص الخدمات"),
      ),
    );
    if (bridge.page() === "employees") {
      const form = $("employeeForm"),
        panel = form?.closest(".workspace-panel"),
        directory = $("employeeCards")?.closest(".workspace-panel");
      if (
        panel &&
        directory &&
        panel.parentElement === directory.parentElement &&
        panel.nextElementSibling === directory
      )
        directory.after(panel);
      if (panel && !panel.dataset.addPanel) {
        panel.dataset.addPanel = "true";
        panel.classList.add("employee-add-panel");
        panel.hidden = true;
        const cancel = document.createElement("button");
        cancel.type = "button";
        cancel.className = "secondary employee-add-cancel";
        cancel.textContent = locale === "en" ? "Cancel" : "إلغاء وإخفاء النموذج";
        cancel.onclick = () => { panel.hidden = true; };
        form.append(cancel);
      }
    }
    decorateStatus();
    wrapForms();
    translatedDOM($("content"));
    translatedDOM($("workspaceDialog"));
    hintify($("content"));
    hintify($("workspaceDialog"));
    hintify($("profileDialog"));
    hintify($("accountDialog"));
    const topbar = document.querySelector(".topbar");
    if (topbar) translatedDOM(topbar);
    const aside = document.querySelector("#app>aside");
    if (aside) translatedDOM(aside);
    for (const [id] of grids)
      if (!document.querySelector(`[data-grid-id="${id}"]`)) grids.delete(id);
    const content = $("content");
    if (drafts.length && content.querySelector("form")) restoreDrafts();
    maybeWelcome();
  }
  function clear(hadSession = true) {
    if (!hadSession) return;
    epoch++;
    clearTimeout(preferenceTimer);
    clearTimeout(viewTimer);
    pendingPreference = {};
    grids.clear();
    counters.clear();
    readonlyFlight.clear();
    groupOpen.clear();
    drafts = [];
    previewView = null;
    previewInit = false;
    welcomeShown = false;
    $("previewBanner")?.remove();
    document.body.classList.remove("role-preview");
    dashboardKey = "";
    dashboardPending = false;
    for (const id of ["workspaceDialog", "profileDialog"]) {
      const d = $(id);
      if (d?.open) d.close();
    }
    $("workspaceDialogBody").replaceChildren();
    $("profileBody").replaceChildren();
    $("companyAvatar").textContent = "ت";
    $("companyLabel").textContent = "لانا HR";
    $("footerCompany").textContent = "";
    $("userRole").textContent = "";
    $("uiPrintSurface")?.remove();
    document.body.classList.remove("print-grid", "sidebar-collapsed");
    document.documentElement.style.setProperty("--brand", "#c2510a");
    document.documentElement.style.setProperty("--secondary", "#16283c");
    queueMicrotask(loadPublicIdentity);
  }
  async function loadPublicIdentity() {
    if (state()) return;
    loadLoginProviders();
    const key = epoch,
      slug = new URL(location.href).searchParams.get("workspace") || "";
    try {
      const r = await fetch(
        "/api/ui/public-brand?workspace=" + encodeURIComponent(slug),
        { cache: "no-store" },
      );
      if (!r.ok) return;
      const b = await r.json();
      if (key !== epoch || state()) return;
      if (b.public_enabled) {
        $("loginCompany").hidden = false;
        $("loginCompany").innerHTML =
          `${b.logo_url ? `<img src="${E(b.logo_url)}" alt="">` : ""}<span data-user-content>${E(b.display_name)}</span>`;
        if (b.logo_url && $("loginMarkLogo")) $("loginMarkLogo").src = b.logo_url;
        document.documentElement.style.setProperty("--brand", b.primary_color);
        if (b.support_text) {
          let el = $("loginSupport");
          if (!el) {
            el = document.createElement("p");
            el.id = "loginSupport";
            el.className = "muted";
            $("loginCompany").after(el);
          }
          el.textContent = b.support_text;
        }
        locale = b.default_language || locale;
        document.documentElement.lang = locale;
        document.documentElement.dir = locale === "en" ? "ltr" : "rtl";
        translatedDOM($("login"));
      } else {
        $("loginCompany").hidden = true;
        $("loginCompany").replaceChildren();
        $("loginSupport")?.remove();
      }
    } catch {}
  }
  async function loadLoginProviders() {
    const v = epoch,
      slug = new URL(location.href).searchParams.get("workspace") || "";
    try {
      const r = await fetch(
        "/api/sso/providers" +
          (slug ? "?workspace=" + encodeURIComponent(slug) : ""),
        { cache: "no-store" },
      );
      if (!r.ok) return;
      const data = await r.json();
      if (v !== epoch || state()) return;
      const root = $("ssoOptions");
      root.replaceChildren();
      for (const provider of data.providers || []) {
        const a = document.createElement("a");
        a.href = "/api/sso/start?provider=" + encodeURIComponent(provider.id);
        a.textContent =
          (locale === "en" ? "Sign in with " : "الدخول عبر ") + provider.label;
        root.append(a);
      }
    } catch {}
  }
  function mount(api) {
    bridge = api;
    $("content").addEventListener(
      "click",
      (e) => {
        if (e.target.closest(".employee-select")) return;
        const b = e.target.closest("[data-profile]");
        const inner = e.target.closest("button");
        if (b && !(inner && !inner.hasAttribute("data-profile"))) {
          e.preventDefault();
          e.stopImmediatePropagation();
          openProfile(+b.dataset.profile);
        }
      },
      true,
    );
    $("profileDialog").addEventListener("click", (e) => {
      if (e.target === $("profileDialog")) { history.back(); return; }
      const b = e.target.closest("[data-edit-employee]");
      if (b && bridge.editEmployee) bridge.editEmployee(+b.dataset.editEmployee);
    });
    $("profileDialog").addEventListener("cancel", (e) => {
      e.preventDefault();
      history.back();
    });
    for (const id of ["closeProfile", "closeProfileX"]) {
      const btn = $(id);
      if (btn) btn.onclick = () => history.back();
    }
    $("workspaceDialog").setAttribute(
      "aria-labelledby",
      "workspaceDialogTitle",
    );
    $("profileDialog").setAttribute("aria-label", text("الملف الوظيفي"));
    $("accountDialog").setAttribute("aria-label", text("أمان الحساب"));
    $("workspaceDialogClose").onclick = () => history.back();
    $("workspaceDialogBack").onclick = () => history.back();
    $("collapseNav").onclick = () => {
      if (!state()) return;
      if (matchMedia("(max-width:1023px)").matches) {
        document.querySelector("#app>aside").classList.remove("expanded");
        $("mobileMenu").setAttribute("aria-expanded", "false");
        $("navBackdrop").hidden = true;
        return;
      }
      state().ui_preferences.values.sidebar_collapsed =
        !prefs().sidebar_collapsed;
      queuePreference({ sidebar_collapsed: prefs().sidebar_collapsed });
      applyIdentity();
      for (const d of $("nav").querySelectorAll("details"))
        d.open =
          prefs().sidebar_collapsed ||
          (groupOpen.get(d.dataset.group) ??
            area(bridge.page()) === d.dataset.group);
    };
    $("personalSettings").onclick = personalSettings;
    $("languageToggle").onclick = async () => {
      if (!state()) return;
      const next = locale === "ar" ? "en" : "ar";
      try {
        await flushPreferences();
        const r = await bridge.api("ui/preferences", {
          revision: state().ui_preferences.revision,
          patch: { locale: next },
        });
        state().ui_preferences = r.id;
        if (next === "en") await ensureI18n().catch(() => {});
        dashboardKey = "";
        applyIdentity();
        translatedDOM($("login"));
        requestRender();
        notify(text("تم تغيير اللغة"));
      } catch (err) { notify(err.message, true); }
    };
    $("openSearch").onclick = searchDialog;
    $("notificationsButton").onclick = notifications;
    $("problemReportButton").onclick = problemReport;
    $("workspaceHelp").onclick = () => help(false);
    $("loginRecovery").onclick = () => help(true);
    $("loginLanguage").onclick = async () => {
      if (locale === "ar") await ensureI18n().catch(() => {});
      locale = locale === "ar" ? "en" : "ar";
      document.documentElement.lang = locale;
      document.documentElement.dir = locale === "en" ? "ltr" : "rtl";
      $("loginLanguage").textContent = locale === "en" ? "العربية" : "English";
      translatedDOM($("login"));
    };
    $("navBackdrop").onclick = () => {
      document.querySelector("#app>aside").classList.remove("expanded");
      $("mobileMenu").setAttribute("aria-expanded", "false");
      $("navBackdrop").hidden = true;
    };
    $("nav").addEventListener(
      "click",
      (e) => {
        const b = e.target.closest("button");
        if (
          b &&
          (b.dataset.page || b.dataset.restricted) !== bridge.page() &&
          !mayNavigate()
        ) {
          e.preventDefault();
          e.stopImmediatePropagation();
        }
      },
      true,
    );
    document.addEventListener("click", (e) => {
      const nav = e.target.closest("[data-ui-nav]");
      if (nav) {
        if ($("workspaceDialog").open) $("workspaceDialog").close();
        navigate(nav.dataset.uiNav);
        return;
      }
      if (e.target.closest("[data-ui-back]")) {
        if (mayNavigate()) bridge.back();
        return;
      }
      if (e.target.closest("[data-ui-personal]")) personalSettings();
      if (e.target.closest("[data-ui-refresh]")) {
        if (mayNavigate()) {
          drafts = [];
          bridge.load().catch((err) => notify(err.message, true));
        }
      }
      if (e.target.closest("[data-ui-new]")) {
        const addPanel = document.querySelector(".employee-add-panel");
        if (addPanel) {
          addPanel.hidden = false;
          addPanel.scrollIntoView({ block: "start", behavior: "smooth" });
          addPanel.querySelector("input,select,textarea")?.focus({ preventScroll: true });
          return;
        }
        const f = document.querySelector("#content form");
        f?.scrollIntoView({ block: "center", behavior: "smooth" });
        f?.querySelector("input,select,textarea")?.focus({
          preventScroll: true,
        });
      }
      gridAction(e);
    });
    document.addEventListener("change", (e) => {
      gridChange(e);
      if (["hospitalFilter", "departmentFilter", "residencyFilter"].includes(e.target.id)) loadDirectory();
      if (
        e.target.closest("#content form") &&
        !e.target.closest(".grid-toolbar")
      )
        e.target.closest("form").dataset.dirty = "true";
    });
    document.addEventListener("input", (e) => {
      gridInput(e);
      const f = e.target.closest("#content form");
      if (f && !e.target.closest(".grid-toolbar")) f.dataset.dirty = "true";
    });
    document.addEventListener("keydown", (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k" && state()) {
        e.preventDefault();
        searchDialog();
      }
    });
    window.addEventListener("beforeunload", (e) => {
      if (state() && hasUnsaved()) {
        e.preventDefault();
        e.returnValue = "";
      }
    });
    window.addEventListener("resize", () => state() && applyIdentity());
    new MutationObserver(() => refresh()).observe($("content"), {
      childList: true,
      subtree: true,
    });
    new MutationObserver(() => {
      if (state()) applyIdentity();
    }).observe($("nav"), { childList: true });
    for (const id of ["profileDialog", "accountDialog", "workspaceDialog"])
      new MutationObserver(() => hintify($(id))).observe($(id), {
        childList: true,
        subtree: true,
      });
    hintify($("login"));
    loadPublicIdentity();
  }
  return {
    mount,
    loadDirectory,
    openProfile,
    begin,
    defer,
    renderHome: () => {
      dashboardKey = "";
      renderDashboard();
    },
    records,
    section,
    renderBranding,
    evidencePanel,
    clear,
    refresh,
    maybeWelcome,
    icon,
    text,
    number,
    money,
    empty,
    hint: hintHTML,
    hintify,
    closeHint,
    navigate,
    skeleton,
    ensureEmployeeForm,
    navPreview: (pages) => {
      const allowed = new Set(pages || []);
      const parts = [];
      for (const [key, info] of Object.entries(groupInfo)) {
        const nodes = (groups[key] || []).filter((p) => allowed.has(p));
        if (!nodes.length) continue;
        parts.push(
          `<details class="nav-group" open><summary class="nav-group-title"><span>${E(info[0])}</span></summary>${nodes
            .map(
              (p) =>
                `<button type="button" disabled data-preview-page="${p}">${icon(routeIcon(p))}<span class="nav-label">${E(title(p))}</span></button>`,
            )
            .join("")}</details>`,
        );
      }
      return `<nav class="nav-preview" aria-label="معاينة الشريط الجانبي">${parts.join("") || "<p>لا صفحات ظاهرة</p>"}</nav>`;
    },
  };
})();
