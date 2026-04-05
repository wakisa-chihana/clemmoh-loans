"""
Management command to set up or update the penalty task schedule.

Usage (interval - every N minutes):
    python manage.py setup_penalty_schedule --interval 20  (every 20 minutes)
    python manage.py setup_penalty_schedule --interval 5   (every 5 minutes)

Usage (crontab - specific time daily):
    python manage.py setup_penalty_schedule --hour 1 --minute 0  (daily at 1:00 AM UTC)
    python manage.py setup_penalty_schedule --hour 2 --minute 30  (daily at 2:30 AM UTC)
"""

from django.core.management.base import BaseCommand, CommandError
from django_celery_beat.models import PeriodicTask, CrontabSchedule, IntervalSchedule


class Command(BaseCommand):
    help = 'Set up or update the penalty task schedule in the database'

    def add_arguments(self, parser):
        parser.add_argument(
            '--interval',
            type=int,
            default=None,
            help='Run every N minutes (e.g., --interval 20 for every 20 minutes). Overrides --hour/--minute.'
        )
        parser.add_argument(
            '--hour',
            type=int,
            default=1,
            help='Hour in UTC (0-23) for daily crontab schedule (default: 1)'
        )
        parser.add_argument(
            '--minute',
            type=int,
            default=0,
            help='Minute (0-59) for daily crontab schedule (default: 0)'
        )
        parser.add_argument(
            '--force',
            action='store_true',
            help='Force update if schedule already exists'
        )

    def handle(self, *args, **options):
        interval_minutes = options.get('interval')
        hour = options['hour']
        minute = options['minute']
        force_update = options['force']

        # Determine which schedule to use
        use_interval = interval_minutes is not None

        # Validate inputs
        if use_interval:
            if interval_minutes <= 0:
                raise CommandError('Interval must be a positive integer (minutes)')
            schedule_desc = f'Every {interval_minutes} minute{"s" if interval_minutes != 1 else ""}'
        else:
            if not (0 <= hour <= 23):
                raise CommandError('Hour must be between 0 and 23')
            if not (0 <= minute <= 59):
                raise CommandError('Minute must be between 0 and 59')
            schedule_desc = f'{minute:02d}:{hour:02d} UTC daily'

        # Get or create periodic task
        task_name = 'apply-daily-penalties'
        task_description = f'Apply penalties - {schedule_desc}'
        
        # Handle interval schedule
        if use_interval:
            interval_schedule, _ = IntervalSchedule.objects.get_or_create(
                every=interval_minutes,
                period=IntervalSchedule.MINUTES
            )
            
            periodic_task, task_created = PeriodicTask.objects.get_or_create(
                name=task_name,
                defaults={
                    'task': 'loans.tasks.apply_daily_penalties_celery',
                    'interval': interval_schedule,
                    'crontab': None,
                    'enabled': True,
                    'description': task_description,
                    'expire_seconds': 3600,
                    'one_off': False,
                }
            )
            
            if task_created:
                self.stdout.write(
                    self.style.SUCCESS(f'✓ Created periodic task: {task_name}')
                )
                self.stdout.write(
                    self.style.SUCCESS(f'  Task: loans.tasks.apply_daily_penalties_celery')
                )
                self.stdout.write(
                    self.style.SUCCESS(f'  Schedule: {schedule_desc}')
                )
            elif force_update:
                periodic_task.interval = interval_schedule
                periodic_task.crontab = None
                periodic_task.description = task_description
                periodic_task.enabled = True
                periodic_task.save()
                self.stdout.write(
                    self.style.SUCCESS(f'✓ Updated periodic task to interval schedule: {schedule_desc}')
                )
            else:
                self.stdout.write(
                    self.style.WARNING(
                        f'⚠ Periodic task "{task_name}" already exists.\n'
                        f'  Current schedule: {periodic_task.interval or periodic_task.crontab}\n'
                        f'  Use --force to update'
                    )
                )
                return
        
        # Handle crontab schedule (daily at specific time)
        else:
            crontab, _ = CrontabSchedule.objects.get_or_create(
                hour=hour,
                minute=minute,
                day_of_week='*',
                day_of_month='*',
                month_of_year='*',
                defaults={'timezone': 'UTC'}
            )
            
            periodic_task, task_created = PeriodicTask.objects.get_or_create(
                name=task_name,
                defaults={
                    'task': 'loans.tasks.apply_daily_penalties_celery',
                    'crontab': crontab,
                    'interval': None,
                    'enabled': True,
                    'description': task_description,
                    'expire_seconds': 3600,
                    'one_off': False,
                }
            )
            
            if task_created:
                self.stdout.write(
                    self.style.SUCCESS(f'✓ Created periodic task: {task_name}')
                )
                self.stdout.write(
                    self.style.SUCCESS(f'  Task: loans.tasks.apply_daily_penalties_celery')
                )
                self.stdout.write(
                    self.style.SUCCESS(f'  Schedule: Daily at {hour:02d}:{minute:02d} UTC')
                )
            elif force_update:
                periodic_task.crontab = crontab
                periodic_task.interval = None
                periodic_task.description = task_description
                periodic_task.enabled = True
                periodic_task.save()
                self.stdout.write(
                    self.style.SUCCESS(f'✓ Updated periodic task to crontab schedule: {schedule_desc}')
                )
            else:
                self.stdout.write(
                    self.style.WARNING(
                        f'⚠ Periodic task "{task_name}" already exists.\n'
                        f'  Current schedule: {periodic_task.crontab or periodic_task.interval}\n'
                        f'  Use --force to update'
                    )
                )
                return

        self.stdout.write(
            self.style.SUCCESS(
                f'\n✅ Penalty schedule configured successfully!'
            )
        )
        self.stdout.write(
            'You can modify the schedule anytime through:\n'
            '  1. Django Admin: http://your-site/admin/django_celery_beat/periodictask/\n'
            f'  2. Management Command: python manage.py setup_penalty_schedule {"--interval " + str(interval_minutes) if use_interval else "--hour " + str(hour) + " --minute " + str(minute)}\n'
            '  3. Database directly: UPDATE django_celery_beat_periodictask\n'
        )
        self.stdout.write(
            '\n📝 To view all scheduled tasks:\n'
            '  python manage.py shell\n'
            '  >>> from django_celery_beat.models import PeriodicTask\n'
            '  >>> for task in PeriodicTask.objects.all():\n'
            '  ...     print(f"{task.name}: {task.crontab if task.crontab else task.interval}")\n'
        )