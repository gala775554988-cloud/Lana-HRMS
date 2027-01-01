"""Additive, repeatable release migrations; never rebuild historical tables.

v63 (scale review): indexes only, chosen from EXPLAIN QUERY PLAN on a
synthetic 1600-employee SQLite database (20k requests/tasks/cases,
48k attendance rows). Every statement is CREATE INDEX IF NOT EXISTS /
INSERT OR IGNORE, so re-running is a no-op on SQLite and PostgreSQL
(postgres.initialize copies indexes from the SQLite reference schema).
On a large live PostgreSQL table these build under a write lock;
run the first v63 migration in a low-traffic window (or pre-create
the same indexes CONCURRENTLY by hand, after which this is a no-op).
"""
CURRENT_VERSION=63
SCHEMA='''
CREATE TABLE IF NOT EXISTS schema_migrations(version INTEGER PRIMARY KEY,applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX IF NOT EXISTS org_assignments_manager ON org_assignments(org,manager,employee);
CREATE INDEX IF NOT EXISTS employees_org_active ON employees(org,active,id);
CREATE INDEX IF NOT EXISTS users_org_employee ON users(org,employee);
CREATE INDEX IF NOT EXISTS employees_org_department ON employees(org,department,id);
CREATE INDEX IF NOT EXISTS requests_org_employee_dates ON requests(org,employee,"start","end");
CREATE INDEX IF NOT EXISTS sessions_user_expiry ON sessions(user_id,expires);
CREATE INDEX IF NOT EXISTS payroll_lines_org_run ON payroll_lines(org,run,employee);
CREATE INDEX IF NOT EXISTS documents_org_employee ON documents(org,employee,id);
CREATE INDEX IF NOT EXISTS flex_requests_org_status ON flex_requests(org,status,id);
CREATE INDEX IF NOT EXISTS work_tasks_org_assignee ON work_tasks(org,assignee,status);
CREATE INDEX IF NOT EXISTS attendance_org_day ON attendance(org,day,employee);
CREATE INDEX IF NOT EXISTS employees_org_name ON employees(org,name,id);
CREATE INDEX IF NOT EXISTS requests_org_id ON requests(org,id);
CREATE INDEX IF NOT EXISTS requests_org_status ON requests(org,status,id);
CREATE INDEX IF NOT EXISTS approval_cases_org_status ON approval_cases(org,status,id);
CREATE INDEX IF NOT EXISTS approval_notices_org_recipient ON approval_notices(org,recipient,id);
CREATE INDEX IF NOT EXISTS automation_notices_org_recipient ON automation_notices(org,recipient,id);
CREATE INDEX IF NOT EXISTS contracts_org_employee_start ON contracts(org,employee,start);
CREATE INDEX IF NOT EXISTS task_history_org_task ON task_history(org,task,id);
CREATE INDEX IF NOT EXISTS work_tasks_org_status ON work_tasks(org,status,id);
CREATE INDEX IF NOT EXISTS loans_org_status ON loans(org,status,id);
CREATE INDEX IF NOT EXISTS loans_org_employee ON loans(org,employee,id);
CREATE INDEX IF NOT EXISTS employee_history_org_employee ON employee_history(org,employee,id);
CREATE INDEX IF NOT EXISTS org_assignment_history_org_employee ON org_assignment_history(org,employee,id);
CREATE INDEX IF NOT EXISTS shift_days_org_day ON shift_days(org,day,employee);
CREATE INDEX IF NOT EXISTS flex_requests_org_employee ON flex_requests(org,employee,id);
CREATE INDEX IF NOT EXISTS attendance_requests_org_employee ON attendance_requests(org,employee,id);
CREATE INDEX IF NOT EXISTS overtime_requests_org_status ON overtime_requests(org,status,id);
CREATE INDEX IF NOT EXISTS expense_claims_org_status ON expense_claims(org,status,id);
CREATE INDEX IF NOT EXISTS letters_org_employee ON letters(org,employee,id);
CREATE INDEX IF NOT EXISTS documents_org_id ON documents(org,id);
CREATE INDEX IF NOT EXISTS sessions_expires ON sessions(expires);
CREATE INDEX IF NOT EXISTS employee_details_org_employee ON employee_details(org,employee);
CREATE INDEX IF NOT EXISTS contracts_org_kind_end ON contracts(org,kind,"end",employee);
CREATE INDEX IF NOT EXISTS bank_accounts_org_employee_status ON bank_accounts(org,employee,status);
CREATE INDEX IF NOT EXISTS statutory_exports_org_kind_period ON statutory_exports(org,kind,period,id);
CREATE INDEX IF NOT EXISTS hospitals_org_status ON hospitals(org,status,id);
INSERT OR IGNORE INTO schema_migrations(version) VALUES(49);
INSERT OR IGNORE INTO schema_migrations(version) VALUES(50);
INSERT OR IGNORE INTO schema_migrations(version) VALUES(51);
INSERT OR IGNORE INTO schema_migrations(version) VALUES(52);
INSERT OR IGNORE INTO schema_migrations(version) VALUES(54);
INSERT OR IGNORE INTO schema_migrations(version) VALUES(55);
INSERT OR IGNORE INTO schema_migrations(version) VALUES(56);
INSERT OR IGNORE INTO schema_migrations(version) VALUES(57);
INSERT OR IGNORE INTO schema_migrations(version) VALUES(58);
INSERT OR IGNORE INTO schema_migrations(version) VALUES(59);
INSERT OR IGNORE INTO schema_migrations(version) VALUES(60);
INSERT OR IGNORE INTO schema_migrations(version) VALUES(61);
INSERT OR IGNORE INTO schema_migrations(version) VALUES(62);
INSERT OR IGNORE INTO schema_migrations(version) VALUES(63);
'''
