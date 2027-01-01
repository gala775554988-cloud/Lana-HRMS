"use strict";
/* Full employee file form + profile sections (schema v60).
   Money fields are in Saudi riyals in the UI; the server converts to
   halalas. Sensitive numbers (identity/passport/IBAN) are only ever sent
   to the server, which seals them; leaving them blank on edit keeps the
   stored value. */
window.EmployeeForm = (() => {
  const esc = (x) =>
    String(x ?? "").replace(/[&<>"']/g, (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const CHOICES = {
    gender: [["male", "ذكر"], ["female", "أنثى"]],
    marital_status: [["single", "أعزب"], ["married", "متزوج"],
                     ["divorced", "مطلق"], ["widowed", "أرمل"]],
    id_type: [["national", "هوية وطنية"], ["residency", "إقامة"]],
    job_type: [["full_time", "دوام كامل"], ["part_time", "دوام جزئي"],
               ["contract", "متعاقد"], ["temporary", "مؤقت"]],
    contract_type: [["fixed", "محدد المدة"], ["unlimited", "غير محدد المدة"]],
    contract_qiwa_documented: [["yes", "موثق في قوى"], ["no", "غير موثق"]],
    gosi_new_system: [["yes", "نعم — نظام 1445 الجديد"], ["no", "لا — نظام سابق"]],
    role: [["employee", "موظف"], ["supervisor", "مشرف"],
           ["manager", "مدير"], ["hr", "موارد بشرية"],
           ["hr_manager", "مدير الموارد البشرية"],
           ["finance", "مالية"], ["payroll", "مسؤول رواتب"],
           ["admin", "مدير النظام"]],
  };
  const ROLE_HINTS = {
    employee: "سيظهر له: خدماته الذاتية فقط (ملفه، إجازاته، كشوفه، طلباته). لن يرى دليل الموظفين ولا رواتب غيره.",
    supervisor: "سيظهر له: خدماته الذاتية + موظفو فريقه المباشر وحضورهم وموافقاتهم. لن يرى الرواتب ولا إدارة النظام.",
    manager: "سيظهر له: خدماته + فريقه والمشرفون تحته والهيكل والعقود والتقارير. لن يرى الرواتب ولا إدارة النظام.",
    hr: "سيظهر له: الموظفون والعقود والهيكل والحضور والإجازات والتوظيف والأداء والتدريب. لن يرى الرواتب ولا إدارة النظام.",
    hr_manager: "سيظهر له: كل الموظفين والموارد البشرية ومنح الصلاحيات + الرواتب كاملة واعتمادها، مع مصادقة ثنائية إلزامية. لن يرى إدارة النظام ولا الاشتراكات.",
    finance: "سيظهر له: الرواتب والكشوف والبنوك والتأمينات والقيود والتكاليف والسلف. لن يرى التوظيف والحضور ولا إدارة النظام.",
    payroll: "سيظهر له: مسيرات الرواتب والكشوف والبنوك والتأمينات وحماية الأجور وتقارير الرواتب وملفه الذاتي، مع مصادقة ثنائية إلزامية. لن يدير الموظفين ولا الحضور ولا الإجازات.",
    admin: "سيظهر له: كل شيء، بما فيه إدارة المستخدمين والأدوار وإعدادات النظام، مع مصادقة ثنائية إلزامية.",
  };
  const labelOf = (key, value) =>
    (CHOICES[key] || []).find(([v]) => v === value)?.[1] || value || "—";
  // [key, label, type] — type: text|date|email|tel|money|int|select|manager
  const SECTIONS = [
    ["المعلومات الشخصية", [
      ["name_ar", "الاسم بالعربية *", "text"],
      ["name_en", "الاسم بالإنجليزية", "text"],
      ["gender", "الجنس", "select"],
      ["marital_status", "الحالة الاجتماعية", "select"],
      ["religion", "الديانة", "text"],
      ["birth_date", "تاريخ الميلاد", "date"],
      ["nationality", "الجنسية", "text"],
      ["work_email", "بريد العمل", "email"],
      ["personal_email", "البريد الشخصي", "email"],
      ["mobile", "رقم الجوال", "tel"],
    ]],
    ["الهوية / الإقامة", [
      ["id_type", "نوع الوثيقة", "select"],
      ["identity_number", "رقم الهوية / الإقامة (10 أرقام)", "text"],
      ["id_expiry_date", "تاريخ انتهاء الإقامة", "date"],
    ]],
    ["جواز السفر", [
      ["passport_number", "رقم الجواز", "text"],
      ["passport_issue_place", "مكان الإصدار", "text"],
      ["passport_issue_date", "تاريخ الإصدار", "date"],
      ["passport_expiry_date", "تاريخ الانتهاء", "date"],
    ]],
    ["العنوان الوطني", [
      ["national_address", "العنوان الوطني", "text"],
      ["city", "المدينة", "text"],
    ]],
    ["جهة اتصال الطوارئ", [
      ["emergency_name", "الاسم", "text"],
      ["emergency_relation", "صلة القرابة", "text"],
      ["emergency_address", "العنوان", "text"],
      ["emergency_mobile", "رقم الجوال", "tel"],
    ]],
    ["المعلومات الوظيفية", [
      ["join_date", "تاريخ المباشرة", "date"],
      ["job_title", "المسمى الوظيفي", "text"],
      ["job_type", "نوع الوظيفة", "select"],
      ["department", "القسم *", "text"],
      ["branch", "الموقع / الفرع", "text"],
      ["unit", "الوحدة", "text"],
      ["grade", "الدرجة", "text"],
      ["manager_id", "المدير المباشر", "manager"],
      ["role", "دور النظام (ما يظهر له عند الدخول)", "select"],
    ]],
    ["العقد", [
      ["contract_type", "نوع العقد", "select"],
      ["contract_duration_months", "مدة العقد (شهر)", "int"],
      ["probation_months", "فترة التجربة (شهر)", "int"],
      ["contract_qiwa_documented", "توثيق العقد في قوى", "select"],
    ]],
    ["الاعتمادات الصحية", [
      ["scfhs_license_expiry", "انتهاء الرخصة المهنية (هيئة التخصصات)", "date"],
      ["bls_expiry", "انتهاء اعتماد BLS", "date"],
      ["acls_expiry", "انتهاء اعتماد ACLS", "date"],
      ["gosi_new_system", "مشترك تأمينات جديد أول مرة من 3 يوليو 2024؟", "select"],
    ]],
    ["الراتب والبدلات (ريال)", [
      ["base_sar", "الراتب الأساسي (ريال)", "money"],
      ["housing_sar", "بدل سكن (ريال)", "money"],
      ["transport_sar", "بدل نقل (ريال)", "money"],
      ["other_allowance_sar", "بدلات أخرى (ريال)", "money"],
      ["allowance_sar", "إجمالي البدلات إن لم تُفصّل (ريال)", "money"],
      ["social_insurance_cost_sar", "تكلفة التأمينات الاجتماعية شهريًا (ريال)", "money"],
    ]],
    ["الحساب البنكي", [
      ["bank_name", "اسم البنك", "text"],
      ["iban", "الآيبان", "text"],
    ]],
    ["التأمين الصحي", [
      ["insurance_company", "شركة التأمين", "text"],
      ["insurance_class", "الفئة", "text"],
      ["insurance_member_no", "رقم العضوية", "text"],
      ["insurance_expiry", "تاريخ الانتهاء", "date"],
    ]],
    ["السياسات والأرصدة", [
      ["leave_policy", "سياسة الإجازة", "text"],
      ["attendance_policy", "سياسة الحضور", "text"],
      ["opening_balance_days", "رصيد الإجازة الافتتاحي (يوم)", "int"],
    ]],
  ];
  const NUMERIC = new Set(["base_sar", "housing_sar", "transport_sar",
    "other_allowance_sar", "allowance_sar", "social_insurance_cost_sar",
    "contract_duration_months",
    "probation_months", "opening_balance_days", "manager_id"]);

  function field([key, label, type], values, employees) {
    const v = values?.[key] ?? "";
    if (type === "select") {
      const opts = (key === "role" ? [] : [["", "—"]]).concat(CHOICES[key] || []);
      const hint = key === "role"
        ? `<small class="muted" data-role-hint>${esc((ROLE_HINTS[v || "employee"] || "") + " المصادقة الثنائية إلزامية له كالجميع عند أول دخول.")}</small>` : "";
      return `<label>${label}<select name="${key}">${opts.map(([val, text]) =>
        `<option value="${val}"${String(v) === val ? " selected" : ""}>${text}</option>`).join("")}</select>${hint}</label>`;
    }
    if (type === "manager") {
      return `<label>${label}<select name="manager_id"><option value="">— بدون مدير مباشر —</option>${(employees || []).filter((e) => e.active).map((e) =>
        `<option value="${e.id}"${String(v) === String(e.id) ? " selected" : ""}>${esc(e.name)} (${esc(e.number)})</option>`).join("")}</select></label>`;
    }
    const attrs = {
      date: 'type="date"',
      email: 'type="email" dir="ltr" autocomplete="off"',
      tel: 'type="tel" dir="ltr" inputmode="tel" autocomplete="off"',
      money: 'type="number" min="0" step="0.01" inputmode="decimal"',
      int: 'type="number" min="0" step="1" inputmode="numeric"',
      text: 'type="text" autocomplete="off"',
    }[type] || 'type="text"';
    const required = label.endsWith("*") ? " required" : "";
    const ltr = ["identity_number", "passport_number", "iban", "name_en"]
      .includes(key) ? ' dir="ltr"' : "";
    return `<label>${label}<input name="${key}" ${attrs}${ltr}${required} value="${esc(v)}"></label>`;
  }

  const SALARY_KEYS = ["base_sar", "housing_sar", "transport_sar",
    "other_allowance_sar", "allowance_sar", "social_insurance_cost_sar"];
  const moneyText = (v) => Number(v || 0).toLocaleString("ar-SA-u-nu-latn",
    { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + " ريال";
  // Mirrors the server (employee_details._clean): detailed allowances win
  // when any is non-zero, otherwise the lump-sum allowance is used.
  function salaryTotals(get) {
    const num = (k) => Math.max(0, Number(get(k)) || 0);
    const detailed = num("housing_sar") + num("transport_sar") +
      num("other_allowance_sar");
    const allowances = detailed > 0 ? detailed : num("allowance_sar");
    const salary = num("base_sar") + allowances;
    return { allowances, salary };
  }
  function salaryTotalsHtml(values = {}) {
    const t = salaryTotals((k) => values[k]);
    return `<div class="salary-totals" aria-live="polite">
      <div><span>إجمالي البدلات</span><strong data-allowance-total>${moneyText(t.allowances)}</strong></div>
      <div class="salary-total-main"><span>إجمالي الراتب</span><strong data-salary-total>${moneyText(t.salary)}</strong></div>
    </div>`;
  }

  function formHtml(id, values = {}, opts = {}) {
    const photoField = `<div class="employee-photo-field">
      ${values.photo ? `<img class="employee-photo-preview" src="${esc(values.photo)}" alt="">` : ""}
      <label>صورة الموظف<input type="file" name="photo_file" accept="image/png,image/jpeg,image/webp,image/gif,image/*"><small>أي حجم — تُصغّر تلقائيًا. PNG أو JPG أو WebP</small></label>
      ${values.photo ? `<label><input type="checkbox" name="remove_photo"> حذف الصورة الحالية</label>` : ""}
    </div>`;
    const sections = SECTIONS.map(([title, fields], i) =>
      `<details class="employee-form-section"${i === 0 ? " open" : ""}><summary>${title}</summary>${i === 0 ? photoField : ""}<div class="employee-form-grid">${fields.map((f) => field(f, values, opts.employees)).join("")}</div>${title.startsWith("الراتب") ? salaryTotalsHtml(values) : ""}</details>`).join("");
    return `<form method="post" id="${id}" class="employee-full-form" novalidate><div class="form-error-summary" data-form-errors role="alert" hidden></div>
      <p class="muted">الرقم الوظيفي: <strong>${esc(opts.numberLabel || "تلقائي")}</strong> — عند إدخال رقم الهوية يُنشأ حساب دخول تلقائيًا: اسم المستخدم هو رقم هويته، وكلمة المرور الأولى رمز تفعيل عشوائي خاص به وحده يظهر لمدير النظام فقط داخل النظام (الأدوار والصلاحيات ← رمز التفعيل) ليوزّعه سرًا على صاحبه، مع تغيير إجباري عند أول دخول. الحقول الحساسة (الهوية/الجواز/الآيبان) تُحفظ مشفرة، وتركها فارغة عند التعديل يُبقي القيمة المحفوظة.</p>
      ${sections}
      <button type="submit" data-submit>${esc(opts.submitLabel || "حفظ")}</button></form>`;
  }

  async function compressPhoto(file) {
    let bitmap;
    try { bitmap = await createImageBitmap(file); }
    catch {
      const url = URL.createObjectURL(file);
      try {
        bitmap = await new Promise((resolve, reject) => {
          const img = new Image();
          img.onload = () => resolve(img);
          img.onerror = reject;
          img.src = url;
        });
      } finally { URL.revokeObjectURL(url); }
    }
    const iw = bitmap.width, ih = bitmap.height;
    if (!iw || !ih) throw new Error("bad image");
    for (const max of [512, 384, 256, 192, 128]) {
      const scale = Math.min(1, max / Math.max(iw, ih));
      const canvas = document.createElement("canvas");
      canvas.width = Math.max(1, Math.round(iw * scale));
      canvas.height = Math.max(1, Math.round(ih * scale));
      const ctx = canvas.getContext("2d");
      ctx.fillStyle = "#fff";
      ctx.fillRect(0, 0, canvas.width, canvas.height);
      ctx.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
      let dataUrl = canvas.toDataURL("image/webp", 0.82);
      if (!dataUrl.startsWith("data:image/webp")) dataUrl = canvas.toDataURL("image/jpeg", 0.85);
      if (dataUrl.length <= 400000 || max === 128) return dataUrl;
    }
  }
  async function collect(form) {
    const data = {};
    for (const [key, value] of new FormData(form).entries()) {
      if (key === "photo_file" || key === "remove_photo") continue;
      const text = String(value).trim();
      if (NUMERIC.has(key)) {
        if (text !== "") data[key] = Number(text);
      } else {
        data[key] = text;
      }
    }
    const file = form.elements.photo_file?.files?.[0];
    if (file) {
      try { data.photo = await compressPhoto(file); }
      catch { throw new Error("صيغة الصورة غير مدعومة؛ استخدم PNG أو JPG أو WebP"); }
    } else if (form.elements.remove_photo?.checked) {
      data.remove_photo = true;
    }
    return data;
  }

  function profileSections(details) {
    if (!details) return "";
    const money = (v) => Number(v || 0).toLocaleString("ar-SA-u-nu-latn",
      { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + " ريال";
    const sectionHtml = ([title, fields], extraRows = "") => {
      const rows = fields
        .map(([key, label]) => {
          let value = details[key];
          if (key === "manager_id") value = details.manager_name;
          if (CHOICES[key]) value = labelOf(key, value);
          if (value === null || value === undefined || value === "") return "";
          const shown = typeof value === "number"
            ? value.toLocaleString("ar-SA-u-nu-latn", { maximumFractionDigits: 2 })
            : value;
          return `<div><dt>${esc(label.replace(" *", ""))}</dt><dd data-user-content>${esc(shown)}</dd></div>`;
        })
        .filter(Boolean)
        .join("");
      return rows || extraRows
        ? `<section class="employee-profile-section"><h3>${title}</h3><dl class="record-fields">${rows}${extraRows}</dl></section>`
        : "";
    };
    const byTitle = Object.fromEntries(SECTIONS.map((s) => [s[0], s]));
    const pick = (...titles) => titles.map((x) => byTitle[x]).filter(Boolean)
      .map((s) => sectionHtml(s)).join("");
    // Order: personal file, then documents, then job/contract, then
    // salary (hidden until "عرض" is pressed).
    const personal = pick("المعلومات الشخصية", "العنوان الوطني",
      "جهة اتصال الطوارئ");
    const documents = pick("الهوية / الإقامة", "جواز السفر",
      "التأمين الصحي");
    const job = pick("المعلومات الوظيفية", "العقد", "السياسات والأرصدة");
    // إجمالي الراتب (أساسي + بدلات) مكان حقل الرسوم المحذوف من الواجهة؛
    // لا بطاقة تكلفة إجمالية. يظهر فقط إن كان الراتب نفسه ظاهرًا للدور.
    const salaryTotalRow = details.base_sar !== undefined &&
        details.base_sar !== null
      ? `<div class="employee-salary-total"><dt>إجمالي الراتب</dt><dd>${money(salaryTotals((k) => details[k]).salary)}</dd></div>`
      : "";
    const salaryFields = sectionHtml(
      byTitle["الراتب والبدلات (ريال)"], salaryTotalRow) +
      pick("الحساب البنكي");
    const salary = salaryFields
      ? `<section class="employee-profile-section employee-salary-section">
          <div class="employee-salary-head"><h3>الرواتب</h3>
          <button type="button" class="secondary" data-salary-toggle
            aria-expanded="false">عرض</button></div>
          <div data-salary-body hidden>${salaryFields}</div>
        </section>`
      : "";
    return personal + documents + job + salary;
  }

  function bindProfile(root) {
    const btn = root?.querySelector("[data-salary-toggle]");
    const body = root?.querySelector("[data-salary-body]");
    if (!btn || !body) return;
    btn.onclick = () => {
      const show = body.hidden;
      body.hidden = !show;
      btn.setAttribute("aria-expanded", String(show));
      btn.textContent = show ? "إخفاء" : "عرض";
    };
  }

  // ---- Inline validation + feedback (add/edit employee) ----
  const isEn = () => document.documentElement.lang === "en";
  const L = (ar, en) => (isEn() ? en : ar);
  const LABELS = {};
  for (const [, fields] of SECTIONS)
    for (const [k, label] of fields) LABELS[k] = label.replace(" *", "");

  const LABELS_EN = { name_ar:"Arabic name", name_en:"English name", gender:"Gender",
    marital_status:"Marital status", religion:"Religion", birth_date:"Date of birth",
    nationality:"Nationality", work_email:"Work email", personal_email:"Personal email",
    mobile:"Mobile", id_type:"Document type", identity_number:"ID / residency number",
    id_expiry_date:"Residency expiry", passport_number:"Passport number",
    passport_issue_place:"Issue place", passport_issue_date:"Issue date",
    passport_expiry_date:"Expiry date", national_address:"National address", city:"City",
    emergency_name:"Emergency contact", emergency_relation:"Relation",
    emergency_address:"Emergency address", emergency_mobile:"Emergency mobile",
    join_date:"Start date", job_title:"Job title", job_type:"Job type",
    department:"Department", branch:"Branch / site", unit:"Unit", grade:"Grade",
    manager_id:"Direct manager", role:"System role", contract_type:"Contract type",
    contract_duration_months:"Contract duration (months)", probation_months:"Probation (months)",
    base_sar:"Basic salary", housing_sar:"Housing allowance", transport_sar:"Transport allowance",
    other_allowance_sar:"Other allowances", allowance_sar:"Total allowances",
    social_insurance_cost_sar:"Social insurance cost",
    bank_name:"Bank name", iban:"IBAN", insurance_company:"Insurance company",
    insurance_class:"Insurance class", insurance_member_no:"Member number",
    insurance_expiry:"Insurance expiry", leave_policy:"Leave policy",
    contract_qiwa_documented:"Qiwa contract documented",
    scfhs_license_expiry:"Professional licence expiry (SCFHS)",
    bls_expiry:"BLS expiry", acls_expiry:"ACLS expiry",
    attendance_policy:"Attendance policy", opening_balance_days:"Opening leave balance",
    photo_file:"Employee photo" };
  function validate(form) {
    const v = (k) => (form.elements[k]?.value || "").trim();
    const errors = [];
    const add = (key, ar, en) => errors.push({ key, message: L(ar, en) });
    if (!v("name_ar")) add("name_ar", "الاسم بالعربية مطلوب", "Arabic name is required");
    if (!v("department")) add("department", "القسم مطلوب", "Department is required");
    const identity = v("identity_number").replace(/[\s-]/g, "");
    if (identity && !/^[0-9]{10}$/.test(identity))
      add("identity_number", "رقم الهوية/الإقامة يجب أن يكون 10 أرقام", "ID / residency number must be 10 digits");
    for (const k of ["work_email", "personal_email"])
      if (v(k) && !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(v(k)))
        add(k, "أدخل بريدًا إلكترونيًا صحيحًا (name@example.com)", "Enter a valid email (name@example.com)");
    for (const k of ["mobile", "emergency_mobile"])
      if (v(k) && !/^\+?[0-9]{9,15}$/.test(v(k).replace(/[\s-]/g, "")))
        add(k, "أدخل رقم جوال صحيحًا من 9 إلى 15 رقمًا", "Enter a valid mobile number (9–15 digits)");
    const passport = v("passport_number").replace(/\s/g, "").toUpperCase();
    if (passport && !/^[A-Z0-9]{5,20}$/.test(passport))
      add("passport_number", "رقم الجواز: من 5 إلى 20 حرفًا/رقمًا إنجليزيًا", "Passport number: 5–20 letters/digits");
    const iban = v("iban").replace(/\s/g, "").toUpperCase();
    if (iban) {
      let ok = /^SA[0-9]{22}$/.test(iban);
      if (ok) {
        let rem = 0;
        for (const ch of iban.slice(4) + "2810" + iban.slice(2, 4))
          rem = (rem * 10 + (ch.charCodeAt(0) - 48)) % 97;
        ok = rem === 1;
      }
      if (!ok) add("iban", "الآيبان: سعودي بصيغة SA + 22 رقمًا ويجتاز التحقق", "Invalid Saudi IBAN (SA + 22 digits, checksum must pass)");
    }
    if (v("birth_date") && v("birth_date") >= new Date().toISOString().slice(0, 10))
      add("birth_date", "تاريخ الميلاد يجب أن يكون في الماضي", "Date of birth must be in the past");
    if (v("passport_issue_date") && v("passport_expiry_date") &&
        v("passport_expiry_date") <= v("passport_issue_date"))
      add("passport_expiry_date", "تاريخ الانتهاء يجب أن يلي تاريخ الإصدار", "Expiry date must be after the issue date");
    for (const k of SALARY_KEYS) {
      const raw = v(k);
      if (!raw) continue;
      const n = Number(raw);
      if (!Number.isFinite(n) || n < 0)
        add(k, "أدخل مبلغًا صحيحًا بالريال لا يقل عن صفر", "Enter a valid amount in riyals, at least 0");
      else if (!/^\d+(\.\d{1,2})?$/.test(raw))
        add(k, "بدقة هللة واحدة كحد أقصى (خانتان عشريتان)", "At most 2 decimal places (one halala)");
    }
    const ranges = { contract_duration_months: [1, 600], probation_months: [0, 12], opening_balance_days: [0, 365] };
    for (const [k, [lo, hi]] of Object.entries(ranges)) {
      const raw = v(k);
      if (raw && (!/^\d+$/.test(raw) || +raw < lo || +raw > hi))
        add(k, `عدد صحيح بين ${lo} و${hi}`, `Value must be a whole number between ${lo} and ${hi}`);
    }
    const file = form.elements.photo_file?.files?.[0];
    if (file && !/^image\/(png|jpeg|webp|gif)$/.test(file.type))
      add("photo_file", "صيغة الصورة غير مدعومة؛ استخدم PNG أو JPG أو WebP", "Unsupported photo format; use PNG, JPG or WebP");
    return errors;
  }
  function clearErrors(form) {
    form.querySelectorAll(".field-invalid").forEach((el) => {
      el.classList.remove("field-invalid");
      el.removeAttribute("aria-invalid");
    });
    form.querySelectorAll(".field-error").forEach((el) => el.remove());
    const box = form.querySelector("[data-form-errors]");
    if (box) { box.hidden = true; box.innerHTML = ""; }
  }
  function showErrors(form, errors) {
    clearErrors(form);
    if (!errors.length) return false;
    const box = form.querySelector("[data-form-errors]");
    const items = errors.map((e) => {
      const name = isEn() ? LABELS_EN[e.key] : LABELS[e.key];
      const label = name ? `${name}: ` : "";
      return `<li>${esc(label + e.message)}</li>`;
    }).join("");
    if (box) {
      box.innerHTML = `<strong>${esc(L(
        `لم تتم الإضافة — ${errors.length === 1 ? "يوجد خطأ واحد" : errors.length === 2 ? "يوجد خطآن" : `يوجد ${errors.length} أخطاء`} يجب إصلاحها:`,
        `Not saved — ${errors.length} ${errors.length === 1 ? "error" : "errors"} to fix:`))}</strong><ul>${items}</ul>`;
      box.hidden = false;
    }
    let first = null;
    for (const e of errors) {
      const input = form.elements[e.key];
      if (!input) continue;
      input.classList.add("field-invalid");
      input.setAttribute("aria-invalid", "true");
      const note = document.createElement("small");
      note.className = "field-error";
      note.textContent = e.message;
      (input.closest("label") || input).append(note);
      const section = input.closest("details");
      if (section) section.open = true;
      if (!first) first = input;
    }
    (first || box)?.scrollIntoView({ behavior: "smooth", block: "center" });
    first?.focus({ preventScroll: true });
    return true;
  }
  // Map a server error message back to its field when possible.
  function serverError(form, message) {
    const text = String(message?.message || message || "");
    if (message?.field && form.elements[message.field])
      return showErrors(form, [{ key: message.field, message: text }]);
    const rules = [
      [/مسجل لموظف آخر|مستخدم لحساب آخر|10 أرقام/, "identity_number"],
      [/الاسم والقسم/, null],
      [/بريد/, "work_email"], [/جوال/, "mobile"], [/جواز/, "passport_number"],
      [/آيبان/, "iban"], [/الميلاد/, "birth_date"],
      [/الانتهاء يجب أن يلي/, "passport_expiry_date"],
      [/صورة/, "photo_file"], [/المدير المباشر/, "manager_id"],
      [/رصيد الإجازة/, "opening_balance_days"], [/الصلاحية/, "role"],
    ];
    for (const [re, key] of rules)
      if (re.test(text)) {
        if (key) return showErrors(form, [{ key, message: text }]);
        return showErrors(form, [
          { key: "name_ar", message: L("تحقق من الاسم", "Check the name") },
          { key: "department", message: L("تحقق من القسم", "Check the department") },
        ]);
      }
    const keyed = text.match(/:\s*([a-z_]+)\s*$/);
    if (keyed && form.elements[keyed[1]])
      return showErrors(form, [{ key: keyed[1], message: text }]);
    return showErrors(form, [{ key: "", message: text || L("تعذر الحفظ — راجع الحقول وحاول مجددًا", "Could not save — check the fields and retry") }]);
  }
  function setBusy(form, busy) {
    const btn = form.querySelector("[data-submit]");
    if (!btn) return;
    if (busy) {
      btn.dataset.label = btn.textContent;
      btn.textContent = L("جارٍ الحفظ…", "Saving…");
      btn.disabled = true;
      form.setAttribute("aria-busy", "true");
    } else {
      if (btn.dataset.label) btn.textContent = btn.dataset.label;
      btn.disabled = false;
      form.removeAttribute("aria-busy");
    }
  }
  document.addEventListener("input", (e) => {
    const input = e.target;
    if (!input.classList?.contains("field-invalid")) return;
    input.classList.remove("field-invalid");
    input.removeAttribute("aria-invalid");
    input.closest("label")?.querySelector(".field-error")?.remove();
  });

  document.addEventListener("input", (e) => {
    if (!SALARY_KEYS.includes(e.target?.name)) return;
    const form = e.target.closest(".employee-full-form");
    if (!form) return;
    const t = salaryTotals((k) => form.elements[k]?.value);
    const set = (sel, v) => {
      const el = form.querySelector(sel);
      if (el) el.textContent = moneyText(v);
    };
    set("[data-allowance-total]", t.allowances);
    set("[data-salary-total]", t.salary);
  });
  document.addEventListener("change", (e) => {
    if (e.target?.name !== "role") return;
    const hint = e.target.closest("label")?.querySelector("[data-role-hint]");
    if (hint) hint.textContent = (ROLE_HINTS[e.target.value] || "") + " المصادقة الثنائية إلزامية له كالجميع عند أول دخول.";
  });
  return { SECTIONS, formHtml, collect, profileSections, bindProfile, labelOf, ROLE_HINTS, salaryTotals, validate, showErrors, clearErrors, serverError, setBusy };
})();
