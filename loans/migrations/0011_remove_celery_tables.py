# Generated manually to remove Celery tables after migrating to Django 6.0 background tasks

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('loans', '0010_add_composite_indexes'),
    ]

    operations = [
        # Drop Celery tables with CASCADE to handle dependencies
        migrations.RunSQL(
            """
            DROP TABLE IF EXISTS django_celery_beat_periodictask CASCADE;
            DROP TABLE IF EXISTS django_celery_beat_periodictasks CASCADE;
            DROP TABLE IF EXISTS django_celery_beat_clockedschedule CASCADE;
            DROP TABLE IF EXISTS django_celery_beat_crontabschedule CASCADE;
            DROP TABLE IF EXISTS django_celery_beat_intervalschedule CASCADE;
            DROP TABLE IF EXISTS django_celery_beat_solarschedule CASCADE;
            DROP TABLE IF EXISTS django_celery_results_taskresult CASCADE;
            DROP TABLE IF EXISTS django_celery_results_groupresult CASCADE;
            DROP TABLE IF EXISTS celery_taskmeta CASCADE;
            DROP TABLE IF EXISTS celery_tasksetmeta CASCADE;
            """,
            reverse_sql="""
            -- Reverse migration: recreate tables (but we won't since we're removing Celery)
            -- This is irreversible
            """
        ),
    ]