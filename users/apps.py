from django.apps import AppConfig
# Ensure signals are imported so admin assignment emails are sent
import users.signals


class UsersConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'users'
