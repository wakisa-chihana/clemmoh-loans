from django.urls import re_path
from . import consumers

websocket_urlpatterns = [
    re_path(r'ws/messaging/(?P<conversation_id>\d+)/$', consumers.MessagingConsumer.as_asgi()),
    re_path(r'ws/typing/(?P<conversation_id>\d+)/$', consumers.TypingConsumer.as_asgi()),
    re_path(r'ws/status/$', consumers.StatusConsumer.as_asgi()),
    re_path(r'ws/payments/$', consumers.PaymentConsumer.as_asgi()),
]