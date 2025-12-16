from django.core.management.base import BaseCommand
from django_celery_beat.models import PeriodicTask, IntervalSchedule, CrontabSchedule
import json


class Command(BaseCommand):
    help = 'Setup Celery Beat periodic tasks for penalty processing'

    def handle(self, *args, **options):
        self.stdout.write('Setting up Celery Beat periodic tasks for penalty processing...')

        # Create interval schedule for every 5 hours
        interval_5h, created = IntervalSchedule.objects.get_or_create(
            every=5,
            period=IntervalSchedule.HOURS,
        )
        if created:
            self.stdout.write('Created 5-hour interval schedule')

        # Create crontab schedule for daily at 1:00 PM
        crontab_1pm, created = CrontabSchedule.objects.get_or_create(
            minute='0',
            hour='13',
            day_of_week='*',
            day_of_month='*',
            month_of_year='*',
        )
        if created:
            self.stdout.write('Created 1:00 PM daily crontab schedule')

        # Create periodic task for every 5 hours
        task_5h, created = PeriodicTask.objects.get_or_create(
            name='Apply Daily Penalties (Every 5 Hours)',
            task='loans.tasks.apply_daily_penalties_task',
            defaults={
                'interval': interval_5h,
                'enabled': True,
                'description': 'Automatically apply penalties to overdue loans every 5 hours'
            }
        )
        if created:
            self.stdout.write('Created periodic task: Apply Daily Penalties (Every 5 Hours)')
        else:
            # Update existing task
            task_5h.interval = interval_5h
            task_5h.enabled = True
            task_5h.save()
            self.stdout.write('Updated periodic task: Apply Daily Penalties (Every 5 Hours)')

        # Create periodic task for daily at 1:00 PM
        task_1pm, created = PeriodicTask.objects.get_or_create(
            name='Apply Daily Penalties (Daily at 1:00 PM)',
            task='loans.tasks.apply_daily_penalties_task',
            defaults={
                'crontab': crontab_1pm,
                'enabled': True,
                'description': 'Automatically apply penalties to overdue loans daily at 1:00 PM'
            }
        )
        if created:
            self.stdout.write('Created periodic task: Apply Daily Penalties (Daily at 1:00 PM)')
        else:
            # Update existing task
            task_1pm.crontab = crontab_1pm
            task_1pm.enabled = True
            task_1pm.save()
            self.stdout.write('Updated periodic task: Apply Daily Penalties (Daily at 1:00 PM)')

        self.stdout.write(
            self.style.SUCCESS(
                'Successfully set up Celery Beat periodic tasks for penalty processing.\n'
                'To start Celery Beat, run: celery -A clemmoh_loans beat --scheduler django_celery_beat.schedulers:DatabaseScheduler\n'
                'To start Celery Worker, run: celery -A clemmoh_loans worker --loglevel=info'
            )
        )