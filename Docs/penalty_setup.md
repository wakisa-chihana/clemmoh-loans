# Penalty Processing — Setup & Scheduling Guide

This document explains how to configure the automated penalty and rescheduling processes used by Clemmoh Loans. It describes how to set scheduling (Celery Beat / django-celery-beat), how to edit penalty/rescheduling/grace-period settings in the database, and how to test and validate changes. Save this file as `Docs/penalty_setup.md` in the repository.

---

## 1) Overview

The system uses a service `PenaltyReschedulingService.apply_daily_penalties()` which is executed either:
- Automatically by a Celery periodic task (recommended) — configured via `django-celery-beat` (PeriodicTask) or
- Manually via the admin UI which launches an async Celery task (`apply_manual_penalties_task`) or a sync API call.

The UI shows a countdown to the next automatic run. To ensure the UI countdown reflects the real schedule, the scheduler endpoint reads django-celery-beat's `PeriodicTask` when present.

---

## 2) Scheduling with django-celery-beat (recommended)

Prerequisites:
- `django-celery-beat` is already in `requirements.txt` and installed (see `requirements.txt`).
- You must be running a Celery worker and Celery Beat process that reads the database scheduler.

To configure:
1. Start your Django admin and navigate to `Periodic tasks` (provided by `django_celery_beat`).
2. Create or edit a `PeriodicTask` with the following attributes:
   - `name`: e.g. `apply_daily_penalties (production)`
   - `task`: the task path, e.g. `loans.tasks.apply_daily_penalties_task` or any string that includes `apply_daily_penalties`
   - `enabled`: checked
   - Choose either a `Crontab schedule` or an `Interval schedule` (see examples below).
   - (Optional) Add `args`/`kwargs` if you call a wrapper task and want to pass parameters.

3. Save the PeriodicTask. Celery Beat (when running with `DatabaseScheduler`) will pick it up.

Examples:
- Interval schedule — every 24 hours
  - Interval: `every=24`, `period=hours` — this runs every 24 hours from last run time.
- Crontab schedule — daily at 01:00
  - Crontab: `minute=0`, `hour=1`, `day_of_week=*`, `day_of_month=*`, `month_of_year=*`

### Setting exact time (how to pick the time in Django admin)

When we say "set the schedule in Django admin", that is the authoritative source for automatic processing time. Use these concrete steps to set the exact time the automatic processing runs:

1. In Django admin go to **Periodic tasks** → **Add Periodic task** (or edit an existing one).
2. Give the task a clear `name` and set `task` to `loans.tasks.apply_daily_penalties_task` (or your equivalent helper task).
3. Choose **Crontab schedule** if you want the task to run at a specific clock time (recommended for exact daily times):
  - To run daily at 13:00 (1 PM): set `minute=0`, `hour=13`, `day_of_week=*`, `day_of_month=*`, `month_of_year=*`.
  - To run every weekday at 02:30: set `minute=30`, `hour=2`, `day_of_week=1-5`, `day_of_month=*`, `month_of_year=*`.
4. Choose **Interval schedule** if you want a fixed period between runs (e.g., every 5 hours):
  - Create an Interval: `every=5`, `period=hours` and attach it to the PeriodicTask.
  - Note: an interval schedule runs `period` seconds after the *last run time*.
5. Ensure `enabled` is checked and save the PeriodicTask.

Notes:
- The scheduler API and the admin UI both use `PeriodicTask` as the authoritative schedule when one exists. If you configure the schedule in admin, the UI countdown will match this schedule.
- If you edit the `PeriodicTask` to change the time, Celery Beat will pick up the change; the UI may take a short moment to refresh the next-run calculation.
- For precise cron-like expressions or complex schedules, consider using a Crontab schedule and (optionally) `croniter` on the server for robust next-run calculations.

Important notes:
- The API `GET /system-admin/api/penalty-scheduler/` now prefers `PeriodicTask` schedules to compute the next run time. If a PeriodicTask is found it will be used.
- If no PeriodicTask exists, a fallback heuristic (5-hour intervals + daily 13:00) will be used.

---

## 3) Manual scheduling via `manage.py` (one-off runs)

You can run the service directly for testing (synchronous, not using Celery):

```powershell
# From project root (Windows PowerShell)
# Activate your venv first if you use one
python manage.py shell -c "from loans.services.penalty_rescheduling_service import PenaltyReschedulingService; print(PenaltyReschedulingService.apply_daily_penalties())"
```

To run a Celery manual task asynchronously (example):

```powershell
# Start worker in one terminal
celery -A clemmoh_loans worker -l info
# Start beat in another terminal (database scheduler recommended)
celery -A clemmoh_loans beat -l info -S django
# From Django shell or a view, dispatch the task
from loans.tasks import apply_manual_penalties_task
apply_manual_penalties_task.delay(user_id=1)
```

---

## 4) Database configuration objects (penalties/rescheduling/grace period)

The system uses these models (admin-manageable):
- `PenaltyConfiguration` — defines per-day penalty rules (fields: `day_overdue`, `penalty_type` ('fixed' or 'percentage'), `penalty_value`, `effective_from`, `effective_to`, `is_active`).
- `GracePeriodConfiguration` — `grace_period_days`, `effective_from/to`, `is_active`.
- `ReschedulingConfiguration` — `extension_weeks`, `effective_from/to`, `is_active`.

How to edit via Django admin:
1. Log in to Django admin as a superuser.
2. Find `Penalty configurations`, `Grace period configurations`, and `Rescheduling configurations`.
3. Add or edit entries and mark them `is_active=True` and set appropriate `effective_from` / `effective_to` if needed.

Examples:
- Fixed penalty schedule (day → MWK):
  - Day 1: fixed MWK 100
  - Day 2: fixed MWK 150
  - Day 3: fixed MWK 200
- Percentage schedule (percent of outstanding):
  - Day 1: percentage 1.5
  - Day 2: percentage 2.0
  - Day 3: percentage 2.5

Notes:
- The `PenaltyReschedulingService` reads active configurations 'as of' the processing date. Changes in the DB affect subsequent runs immediately.
- `max_penalty_days` is derived from the highest `day_overdue` present in `PenaltyConfiguration` for the active period. If you change this number by removing/adding configs, rescheduling triggers will adjust accordingly.

---

## 5) Recommended workflow for changing penalty rules

1. Prepare new `PenaltyConfiguration` rows with `effective_from` in the future (optional) to schedule rule roll-out.
2. Test the new rules in staging with a copy of production data or with limited test accounts.
3. Update `GracePeriodConfiguration` and `ReschedulingConfiguration` if needed.
4. Confirm the API and UI reflect the changes:
   - `GET /system-admin/api/penalty-stats/` — returns summary stats and `last_automatic_run` info.
   - `GET /system-admin/api/penalty-scheduler/` — returns `next_run_time` computed from PeriodicTask if present.
   - Admin UI (`/system-admin/penalty-processing/`) displays the current penalty schedule and will update after processing completes.

---

## 6) How the UI countdown and status map to the real scheduler

- The front-end fetches `/system-admin/api/penalty-scheduler/` to determine the next run time. That endpoint now reads `django-celery-beat` `PeriodicTask` schedules when present.
- If you use `PeriodicTask` in the admin, the UI countdown will reflect the DB-configured schedule.
- If you instead rely on a crontab outside of `django-celery-beat` (system cron or cloud scheduler), update `PeriodicTask` accordingly or the UI will fallback to the heuristic.

---

## 7) Testing and validation

1. Create/modify `PeriodicTask` in admin and save.
2. Visit the admin penalty UI (`/system-admin/penalty-processing/`) — the countdown should reflect `next_run_time` reported by the scheduler API.
3. Trigger a manual run via the UI and verify:
   - The UI shows the processing card (live polling of task status if async), and
   - After completion, the UI refreshes stats and logs (`/system-admin/api/penalty-stats/`, `/system-admin/api/penalty-logs/`).
4. Check `ActivityLog` entries in admin to confirm `automated_penalty_execution` and `automated_penalty_completed` events.

---

## 8) Optional: Better crontab parsing (croniter)

If you use complex crontab expressions (named months/days or more advanced patterns), install `croniter` for robust next-run computation and update the scheduler API to use it.

To add `croniter`:
```powershell
pip install croniter
# then add to requirements.txt if you track it
```

Then modify the scheduler API to import `croniter.croniter` and compute `next_time = croniter(expression, now).get_next(datetime)`.

---

## 9) Troubleshooting

- If the UI shows an incorrect countdown:
  - Confirm `PeriodicTask` exists and is enabled; ensure the `task` value includes `apply_daily_penalties` or update the API filter.
  - Verify Celery Beat is running with the DB scheduler: `celery -A clemmoh_loans beat -l info -S django`.
  - Check `PeriodicTask.last_run_at` in admin; if it's null, cron-based next-run computation uses `now` as baseline.

- If tasks do not execute:
  - Confirm Celery worker is running and connected to the broker (Redis by default in settings).
  - Check Celery logs for exceptions.
  - Ensure `django_celery_beat` migrations were applied and `PeriodicTask` model exists.

---

## 10) Quick reference commands

Start dev server (PowerShell):
```powershell
.
# Activate your virtualenv, if any
# Run Django
python manage.py runserver
```
Start Celery worker + beat (two separate terminals):
```powershell
celery -A clemmoh_loans worker -l info
celery -A clemmoh_loans beat -l info -S django
```
One-off run (Django shell):
```powershell
python manage.py shell -c "from loans.services.penalty_rescheduling_service import PenaltyReschedulingService; print(PenaltyReschedulingService.apply_daily_penalties())"
```

---

If you want, I can:
- Add an admin UI walkthrough screenshot set for creating `PeriodicTask` and schedules,
- Add `croniter` support and update the scheduler API to use it (more robust crontab parsing), or
- Add incremental progress reporting in the Celery task (so the UI progress bar is real-time rather than simulated).

End of document.
