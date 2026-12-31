# RC60 — functional completion (not deployed)

Owner direction 2026-12-16: complete the system itself; hosting/commercial
decisions deferred. Schema v58, 158 tables, all new tables org-scoped with
RLS classification. No production deployment, no real data, no invented
official specifications.

## Built
- Work sites as an independent entity (`work_sites.py`): CRUD linked to
  branches, employee assignment with history, Arabic RTL UI in the
  structure page, server permissions (admin/hr), tenant isolation.
- Attendance devices: registry (fingerprint/face/card/mobile, site, serial,
  status, last sync) and file-based punch sync through the reviewed CSV
  import (`employee_number,day,arrival,departure`) tagged with the device;
  applied rows record device source and site, and the device sync stamp
  updates. No live device protocol is claimed.
- Payroll final disbursement approval (`payroll_final.py`): third
  independent step after draft and review (approver differs from creator
  and reviewer), frozen totals, full audit. Authorizes internal
  disbursement preparation only; no bank transfer is executed.
- Configurable absence deduction: OFF by default; when the organization
  enables it, drafts deduct for scheduled workdays (excluding configured
  weekend and active holidays) with neither attendance nor approved leave,
  itemized per employee in `payroll_absence_lines`, capped at line net.
- External notification channels (`notify_channels.py`): email/SMS/WhatsApp
  configuration, Arabic templates, durable outbox, retry with backoff and
  send log. Only a local test provider exists — messages are recorded as
  `sent_local` with no network delivery and no real keys.
- Internal WPS/GOSI preparation (`statutory_exports.py`): clearly labelled
  internal CSV exports with totals and SHA-256 from finally-approved
  payroll / approved insurance records; IBAN last-4 only. NOT official
  Mudad/GOSI files — no official specification exists in this repository
  and none was invented. The in-product checklist states what official
  approval still requires.

## Deferred (owner: "leave the rest for later")
Hosting choice and deployment, commercial pricing/payment provider,
official WPS/GOSI specification and acceptance testing, real notification
provider keys, live device protocols, GitHub Actions billing/CI.
