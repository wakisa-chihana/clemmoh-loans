from django.core.management.base import BaseCommand
from django.contrib.sessions.models import Session
from django.utils import timezone
from users.models import Device


class Command(BaseCommand):
    help = 'Clean up expired sessions and their associated devices'

    def handle(self, *args, **options):
        # Get expired session keys
        expired_sessions = Session.objects.filter(expire_date__lt=timezone.now())
        expired_session_keys = list(expired_sessions.values_list('session_key', flat=True))
        
        if expired_session_keys:
            # Delete devices associated with expired sessions
            deleted_devices = Device.objects.filter(session_key__in=expired_session_keys).delete()
            
            # Delete expired sessions
            expired_sessions.delete()
            
            self.stdout.write(
                self.style.SUCCESS(
                    f'Successfully cleaned up {deleted_devices[0]} expired devices and {len(expired_session_keys)} expired sessions'
                )
            )
        else:
            self.stdout.write('No expired sessions to clean up')