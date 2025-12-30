# clemmoh-loans

## Penalty Processing System

The application uses Django 6.0's built-in background tasks framework for automated penalty processing of overdue loans, scheduled via cron jobs or Windows Task Scheduler.

### Setup

1. Install dependencies:
```bash
pip install -r requirements.txt
```

2. Run migrations:
```bash
python manage.py migrate
```

3. Set up cron job for periodic tasks:
```bash
python manage.py setup_penalty_schedule
```

### Running the System

1. Start Django development server:
```bash
python manage.py runserver
```

2. Set up cron job or Windows Task Scheduler to run penalty processing periodically (see setup_penalty_schedule command output for instructions).

### Manual Penalty Processing

- **Web Interface**: System administrators can manually trigger penalty processing via the admin interface
- **Management Command**: Run penalties synchronously for testing:
```bash
python manage.py apply_penalties --sync
```
- **API**: Use the REST API endpoint for programmatic access

### Schedule

Penalties are automatically applied according to your cron job or Task Scheduler configuration.

### Monitoring

- Check cron logs or Task Scheduler history for execution details
- Monitor background task execution through Django logs
- View penalty processing results in the admin interface
