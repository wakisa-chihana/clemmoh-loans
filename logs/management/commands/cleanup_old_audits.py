from django.core.management.base import BaseCommand
from django.utils import timezone
from datetime import timedelta
from logs.models import (
    UserAudit, LoanAudit, AdminAudit, 
    PaymentAudit, DocumentAudit, BackgroundTasksAudit
)


class Command(BaseCommand):
    help = 'Delete audit records older than 5 days'

    def handle(self, *args, **options):
        cutoff_date = timezone.now() - timedelta(days=5)
        
        models_to_clean = [
            ('UserAudit', UserAudit),
            ('LoanAudit', LoanAudit),
            ('AdminAudit', AdminAudit),
            ('PaymentAudit', PaymentAudit),
            ('DocumentAudit', DocumentAudit),
            ('BackgroundTasksAudit', BackgroundTasksAudit),
        ]
        
        for model_name, model_class in models_to_clean:
            deleted_count, _ = model_class.objects.filter(
                created_at__lt=cutoff_date
            ).delete()
            
            if deleted_count > 0:
                self.stdout.write(
                    self.style.SUCCESS(
                        f'✓ Deleted {deleted_count} old {model_name} records'
                    )
                )
            else:
                self.stdout.write(f'No old {model_name} records to delete')
        
        self.stdout.write(
            self.style.SUCCESS('✓ Audit cleanup completed successfully')
        )
