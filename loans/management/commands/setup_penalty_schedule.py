from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = 'Setup cron job for penalty processing using Django background tasks'

    def handle(self, *args, **options):
        self.stdout.write('Setting up cron job for penalty processing...')
        self.stdout.write('')
        self.stdout.write('Since Django 6.0 uses built-in background tasks instead of Celery,')
        self.stdout.write('you need to set up a cron job to run the penalty task periodically.')
        self.stdout.write('')
        self.stdout.write('Add the following line to your crontab (crontab -e):')
        self.stdout.write('')
        self.stdout.write('# Run penalty processing daily at 01:00')
        self.stdout.write('0 1 * * * /path/to/your/python /path/to/manage.py run_penalty_scheduler --once')
        self.stdout.write('')
        self.stdout.write('Or for every 5 hours:')
        self.stdout.write('0 */5 * * * /path/to/your/python /path/to/manage.py run_penalty_scheduler --once')
        self.stdout.write('')
        self.stdout.write('Replace /path/to/your/python with the path to your Python executable')
        self.stdout.write('and /path/to/manage.py with the path to your Django manage.py file.')
        self.stdout.write('')
        self.stdout.write('Make sure your virtual environment is activated in the cron job.')
        self.stdout.write('')
        self.stdout.write('For Windows Task Scheduler, create a task that runs:')
        self.stdout.write('python manage.py run_penalty_scheduler --once')
        self.stdout.write('at the desired schedule.')
        self.stdout.write('')
        self.stdout.write(self.style.SUCCESS('Cron job setup instructions provided above.'))