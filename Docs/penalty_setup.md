# Penalty Processing — Setup & Scheduling Guide

This document explains how to configure the automated penalty and rescheduling processes used by Clemmoh Loans. It describes how to set scheduling using Django's built-in background tasks framework, how to edit penalty/rescheduling/grace-period settings in the database, and how to test and validate changes. Save this file as `Docs/penalty_setup.md` in the repository.

---

## 1) Overview

The system uses a service `PenaltyReschedulingService.apply_daily_penalties()` which is executed either:
- Automatically by Django's background tasks framework scheduled via cron job or Windows Task Scheduler (recommended)
- Manually via the admin UI which launches an async Django background task (`apply_manual_penalties_task`) or a sync API call.

The UI shows information about the scheduling method. Since Django 6.0's background tasks don't provide real-time scheduling information like Celery Beat, the scheduler endpoint returns information about the cron-based scheduling.

---

## 2) Scheduling with Django Background Tasks (recommended)

Prerequisites:
- Django 6.0 or later with built-in background tasks framework.
- A cron job or Windows Task Scheduler configured to run the penalty processing command periodically.

To configure:
1. Set up a cron job (Linux/Mac) or Windows Task Scheduler task to run the Django management command periodically.
2. The command to run is: `python manage.py run_penalty_scheduler --once`

### Setting up cron job (Linux/Mac)

Add the following line to your crontab (run `crontab -e`):

```bash
# Run penalty processing daily at 01:00
0 1 * * * /path/to/your/python /path/to/manage.py run_penalty_scheduler --once
```

Or for every 5 hours:
```bash
0 */5 * * * /path/to/your/python /path/to/manage.py run_penalty_scheduler --once
```

Replace `/path/to/your/python` with the path to your Python executable and `/path/to/manage.py` with the path to your Django manage.py file.

Make sure your virtual environment is activated in the cron job.

### Setting up Windows Task Scheduler

1. Open Task Scheduler
2. Create a new task
3. Set the trigger to run daily at your desired time (or every 5 hours)
4. Set the action to run: `python manage.py run_penalty_scheduler --once`
5. Make sure the working directory is set to your Django project root
6. Configure the task to run with the virtual environment activated

### Setting exact time

Choose the schedule that fits your business needs:
- Daily at 01:00 (1 AM): Good for overnight processing
- Every 5 hours: More frequent processing throughout the day
- Custom schedule: Adjust the cron expression or Task Scheduler timing as needed

The system will automatically process penalties according to the cron schedule you set up.

---

## 3) Manual scheduling via `manage.py` (one-off runs)

You can run the service directly for testing (synchronous, not using background tasks):

```powershell
# From project root (Windows PowerShell)
# Activate your venv first if you use one
python manage.py shell -c "from loans.services.penalty_rescheduling_service import PenaltyReschedulingService; print(PenaltyReschedulingService.apply_daily_penalties())"
```

To run a Django background task asynchronously (example):

```powershell
# From Django shell or a view, dispatch the task
from django.core import background_tasks
from loans.tasks import apply_manual_penalties_task
background_tasks.run(apply_manual_penalties_task, user_id=1)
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
   - `GET /system-admin/api/penalty-scheduler/` — returns scheduling information for cron-based execution.
   - Admin UI (`/system-admin/penalty-processing/`) displays the current penalty schedule and will update after processing completes.

---

## 6) How the UI status maps to the scheduler

- The front-end fetches `/system-admin/api/penalty-scheduler/` to determine scheduling information. That endpoint now returns information about cron-based scheduling.
- The UI will show that penalties are scheduled via cron job or Task Scheduler.
- Check your cron configuration or Task Scheduler for the exact next run time.

---

## 7) Testing and validation

1. Set up your cron job or Task Scheduler task.
2. Visit the admin penalty UI (`/system-admin/penalty-processing/`) — the status should show cron-based scheduling.
3. Trigger a manual run via the UI and verify:
   - The UI shows the processing status, and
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

- If the UI shows incorrect scheduling information:
  - Check that your cron job or Task Scheduler is configured correctly.
  - Verify the management command `run_penalty_scheduler --once` works when run manually.

- If tasks do not execute:
  - Check cron logs (Linux/Mac) or Task Scheduler history (Windows) for execution errors.
  - Ensure the virtual environment is properly activated in the scheduled task.
  - Verify the paths to python and manage.py are correct in your cron job/Task Scheduler.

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
