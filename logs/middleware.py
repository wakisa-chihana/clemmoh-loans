from django.utils.deprecation import MiddlewareMixin
from django.conf import settings
from .utils import set_current_user, clear_current_user
from .utils import get_content_type_for_instance
import json

