from django.core.management.base import BaseCommand
from django.db import connection

class Command(BaseCommand):
    help = 'Check database schema for users table'

    def handle(self, *args, **options):
        cursor = connection.cursor()
        try:
            cursor.execute("""
                SELECT column_name 
                FROM information_schema.columns 
                WHERE table_name = 'users' 
                AND table_schema = 'public'
                ORDER BY ordinal_position
            """)
            columns = cursor.fetchall()
            self.stdout.write("Columns in users table:")
            for col in columns:
                self.stdout.write(f"  - {col[0]}")
            
            job_title_exists = any('job_title' in col[0] for col in columns)
            self.stdout.write(f"\njob_title column exists: {job_title_exists}")
            
        except Exception as e:
            self.stdout.write(self.style.ERROR(f"Error: {e}"))