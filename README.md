# clemmoh-loans

## Penalty Processing System

The application uses Celery + Celery Beat for automated penalty processing of overdue loans.

### Setup

1. Install dependencies:
```bash
pip install celery django-celery-beat django-celery-results
```

2. Run migrations:
```bash
python manage.py migrate
```

3. Set up periodic tasks:
```bash
python manage.py setup_penalty_schedule
```

### Running the System

1. Start Redis (required for Celery):
```bash
redis-server
```

2. Start Celery Worker:
```bash
celery -A clemmoh_loans worker --loglevel=info
```

3. Start Celery Beat Scheduler:
```bash
celery -A clemmoh_loans beat --scheduler django_celery_beat.schedulers:DatabaseScheduler
```

### Manual Penalty Processing

- **Web Interface**: System administrators can manually trigger penalty processing via the admin interface
- **Management Command**: Run penalties synchronously for testing:
```bash
python manage.py apply_penalties --sync
```
- **API**: Use the REST API endpoint for programmatic access

### Schedule

Penalties are automatically applied:
- Every 5 hours
- Daily at 1:00 PM

### Monitoring

- View task status in Django admin under "Periodic Tasks"
- Check Celery logs for execution details
- Monitor task results in "Task Results" section
