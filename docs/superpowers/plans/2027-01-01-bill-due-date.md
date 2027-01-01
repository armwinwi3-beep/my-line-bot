# Bill due date plan

**Spec:** ../specs/2027-01-01-bill-due-date-design.md

- [x] Backend: `optional_date(value) -> str | None` in `finance_domain.py`; `/api/add` takes `due_date` for bills, `/api/update` sets or clears it, `summarize` returns it. Key is left out when not sent. Tests: `tests/test_due_date.py`.
- [x] Migration `004_due_date.sql`: nullable `transactions.due_date date`.
- [x] Frontend `src/bill-plan.js`: `savingPlan(unpaid, balance, from, monthEnd) -> {perDay, need, until, days}`, `dueLabel(iso, today)`, `sortByDue(bills)`. Tests: `src/bill-plan.test.js`.
- [x] `App.vue`: form field, editor in the unpaid list, labels, saving card, calendar targets.

**Review focus:** overdue bill; due today; no date; month/year crossing; enough for early bill but not later one.
