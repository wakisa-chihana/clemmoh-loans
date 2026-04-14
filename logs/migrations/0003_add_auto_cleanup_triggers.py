# Generated migration to add database triggers for automatic cleanup of old audit records

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('logs', '0002_remove_audit_tables'),
    ]

    operations = [
        migrations.RunSQL(
            # Create trigger for UserAudit table
            """
            CREATE OR REPLACE FUNCTION delete_old_user_audits()
            RETURNS void AS $$
            BEGIN
                DELETE FROM user_audits 
                WHERE created_at < NOW() - INTERVAL '5 days';
            END;
            $$ LANGUAGE plpgsql;
            """,
            reverse_sql="DROP FUNCTION IF EXISTS delete_old_user_audits();",
        ),
        migrations.RunSQL(
            # Create trigger for LoanAudit table
            """
            CREATE OR REPLACE FUNCTION delete_old_loan_audits()
            RETURNS void AS $$
            BEGIN
                DELETE FROM loan_audits 
                WHERE created_at < NOW() - INTERVAL '5 days';
            END;
            $$ LANGUAGE plpgsql;
            """,
            reverse_sql="DROP FUNCTION IF EXISTS delete_old_loan_audits();",
        ),
        migrations.RunSQL(
            # Create trigger for AdminAudit table
            """
            CREATE OR REPLACE FUNCTION delete_old_admin_audits()
            RETURNS void AS $$
            BEGIN
                DELETE FROM admin_audits 
                WHERE created_at < NOW() - INTERVAL '5 days';
            END;
            $$ LANGUAGE plpgsql;
            """,
            reverse_sql="DROP FUNCTION IF EXISTS delete_old_admin_audits();",
        ),
        migrations.RunSQL(
            # Create trigger for PaymentAudit table
            """
            CREATE OR REPLACE FUNCTION delete_old_payment_audits()
            RETURNS void AS $$
            BEGIN
                DELETE FROM payment_audits 
                WHERE created_at < NOW() - INTERVAL '5 days';
            END;
            $$ LANGUAGE plpgsql;
            """,
            reverse_sql="DROP FUNCTION IF EXISTS delete_old_payment_audits();",
        ),
        migrations.RunSQL(
            # Create trigger for DocumentAudit table
            """
            CREATE OR REPLACE FUNCTION delete_old_document_audits()
            RETURNS void AS $$
            BEGIN
                DELETE FROM document_audits 
                WHERE created_at < NOW() - INTERVAL '5 days';
            END;
            $$ LANGUAGE plpgsql;
            """,
            reverse_sql="DROP FUNCTION IF EXISTS delete_old_document_audits();",
        ),
        migrations.RunSQL(
            # Create trigger for BackgroundTasksAudit table
            """
            CREATE OR REPLACE FUNCTION delete_old_background_tasks_audits()
            RETURNS void AS $$
            BEGIN
                DELETE FROM background_tasks_audits 
                WHERE created_at < NOW() - INTERVAL '5 days';
            END;
            $$ LANGUAGE plpgsql;
            """,
            reverse_sql="DROP FUNCTION IF EXISTS delete_old_background_tasks_audits();",
        ),
    ]
