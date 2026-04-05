"""
Management command to set up or update the daily penalty task schedule.

Usage:
    python manage.py setup_penalty_schedule --hour 1 --minute 0
    python manage.py setup_penalty_schedule --hour 2 --minute 30  (2:30 AM UTC)
"""

from django.core.management.base import BaseCommand, CommandError
from django_celery_beat.models import PeriodicTask, CrontabSchedule
from django.utils import timezone


class Command(BaseCommand):
    help = 'Set up or update the daily penalty task schedule in the database'

    def add_arguments(self, parser):
        parser.add_argument(
            '--hour',
            type=int,
            default=1,
            help='Hour in UTC (0-23) when penalty processing should run (default: 1)'
        )
        parser.add_argument(
            '--minute',
            type=int,
            default=0,
            help='Minute (0-59) when penalty processing should run (default: 0)'
        )
        parser.add_argument(
            '--force',
            action='store_true',
            help='Force update if schedule already exists'
        )

    def handle(self, *args, **options):
        hour = options['hour']
        minute = options['minute']
        force_update = options['force']

        # Validate inputs
        if not (0 <= hour <= 23):
            raise CommandError('Hour must be between 0 and 23')
        if not (0 <= minute <= 59):
            raise CommandError('Minute must be between 0 and 59')

        # Get or create crontab schedule
        schedule_desc = f'{minute} {hour} * * * (M-Su)'  # Runs every day
        crontab, created = CrontabSchedule.objects.get_or_create(
            hour=hour,
            minute=minute,
            day_of_week='*',
            day_of_month='*',
            month_of_year='*',
            defaults={'timezone': 'UTC'}
        )
        
        if created:
            self.stdout.write(
                self.style.SUCCESS(f'✓ Created crontab schedule: {schedule_desc}')
            )

        # Get or create periodic task
        task_name = 'apply-daily-penalties'
        task_description = f'Apply daily penalties at {hour:02d}:{minute:02d} UTC'
        
        periodic_task, task_created = PeriodicTask.objects.get_or_create(
            name=task_name,
            defaults={
                'task': 'loans.tasks.apply_daily_penalties_celery',
                'crontab': crontab,
                'enabled': True,
                'description': task_description,
                'expires': 3600,  # Task expires after 1 hour
                'one_off': False,  # Repeats indefinitely
                'start_time': timezone.now(),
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
            # Update existing task
            periodic_task.crontab = crontab
            periodic_task.description = task_description
            periodic_task.save()
            self.stdout.write(
                self.style.SUCCESS(f'✓ Updated existing periodic task: {task_name}')
            )
            self.stdout.write(
                self.style.SUCCESS(f'  New schedule: Daily at {hour:02d}:{minute:02d} UTC')
            )
        else:
            self.stdout.write(
                self.style.WARNING(
                    f'⚠ Periodic task "{task_name}" already exists.\n'
                    f'  Current schedule: {periodic_task.crontab}\n'
                    f'  Use --force to update the schedule'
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
            '  2. Management Command: python manage.py setup_penalty_schedule --hour 2 --minute 30\n'
            '  3. Database directly: UPDATE django_celery_beat_periodictask\n'
        )
        self.stdout.write(
            '\n📝 To view all scheduled tasks:\n'
            '  python manage.py shell\n'
            '  >>> from django_celery_beat.models import PeriodicTask\n'
            '  >>> for task in PeriodicTask.objects.all():\n'
            '  ...     print(f"{task.name}: {task.crontab if task.crontab else task.interval}")\n'
        )