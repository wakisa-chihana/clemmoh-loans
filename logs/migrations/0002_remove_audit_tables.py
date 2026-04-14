# Generated migration to remove ActivityLog, SecurityAudit, and SystemAudit models

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('logs', '0001_initial'),
    ]

    operations = [
        migrations.DeleteModel(
            name='ActivityLog',
        ),
        migrations.DeleteModel(
            name='SecurityAudit',
        ),
        migrations.DeleteModel(
            name='SystemAudit',
        ),
    ]
