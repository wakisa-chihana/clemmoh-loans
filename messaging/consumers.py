import json
import logging
from channels.generic.websocket import AsyncWebsocketConsumer
from channels.db import database_sync_to_async
from django.utils import timezone
from django.contrib.auth import get_user_model
from .models import Conversation, Message
from .services.messaging_service import MessagingService

User = get_user_model()
logger = logging.getLogger(__name__)


class MessagingConsumer(AsyncWebsocketConsumer):
    """WebSocket consumer for real-time messaging in conversations."""

    async def connect(self):
        """Handle WebSocket connection."""
        self.conversation_id = self.scope['url_route']['kwargs']['conversation_id']
        self.room_group_name = f'conversation_{self.conversation_id}'
        self.user = self.scope['user']

        # Check if user has access to this conversation
        if not await self.can_access_conversation():
            await self.close()
            return

        # Join room group
        await self.channel_layer.group_add(
            self.room_group_name,
            self.channel_name
        )

        await self.accept()

        # Mark user as online in this conversation
        await self.update_online_status(True)

        # Send conversation info
        await self.send_conversation_info()

    async def disconnect(self, close_code):
        """Handle WebSocket disconnection."""
        # Mark user as offline
        await self.update_online_status(False)

        # Leave room group
        await self.channel_layer.group_discard(
            self.room_group_name,
            self.channel_name
        )

    async def receive(self, text_data):
        """Handle incoming WebSocket messages."""
        try:
            data = json.loads(text_data)
            message_type = data.get('type')

            if message_type == 'message':
                await self.handle_new_message(data)
            elif message_type == 'read_receipt':
                await self.handle_read_receipt(data)
            elif message_type == 'reaction':
                await self.handle_reaction(data)
            elif message_type == 'typing_start':
                await self.handle_typing_start()
            elif message_type == 'typing_stop':
                await self.handle_typing_stop()

        except json.JSONDecodeError:
            logger.error('Invalid JSON received in messaging consumer')
        except Exception as e:
            logger.exception('Error in messaging consumer receive')

    async def handle_new_message(self, data):
        """Handle new message creation."""
        body = data.get('body', '').strip()
        if not body:
            return

        # Parse message data
        parent_message_id = data.get('parent_message_id')
        message_type = data.get('message_type', 'text')

        # Create message
        message = await self.create_message(body, parent_message_id, message_type)

        if message:
            # Broadcast message to room group
            await self.channel_layer.group_send(
                self.room_group_name,
                {
                    'type': 'chat_message',
                    'message': await self.serialize_message(message),
                    'sender_id': self.user.id
                }
            )

    async def handle_read_receipt(self, data):
        """Handle read receipt updates."""
        message_ids = data.get('message_ids', [])
        if message_ids:
            await self.mark_messages_read(message_ids)

            # Broadcast read receipt to room group
            await self.channel_layer.group_send(
                self.room_group_name,
                {
                    'type': 'read_receipt',
                    'message_ids': message_ids,
                    'user_id': self.user.id
                }
            )

    async def handle_reaction(self, data):
        """Handle message reactions."""
        message_id = data.get('message_id')
        reaction = data.get('reaction')

        if message_id and reaction:
            await self.add_reaction(message_id, reaction)

            # Broadcast reaction to room group
            await self.channel_layer.group_send(
                self.room_group_name,
                {
                    'type': 'message_reaction',
                    'message_id': message_id,
                    'reaction': reaction,
                    'user_id': self.user.id,
                    'user_name': f"{self.user.first_name} {self.user.last_name}"
                }
            )

    async def handle_typing_start(self):
        """Handle typing start event."""
        await self.channel_layer.group_send(
            self.room_group_name,
            {
                'type': 'typing_start',
                'user_id': self.user.id,
                'user_name': f"{self.user.first_name} {self.user.last_name}"
            }
        )

    async def handle_typing_stop(self):
        """Handle typing stop event."""
        await self.channel_layer.group_send(
            self.room_group_name,
            {
                'type': 'typing_stop',
                'user_id': self.user.id
            }
        )

    # Event handlers for messages from room group
    async def chat_message(self, event):
        """Send message to WebSocket."""
        # Don't send message back to sender
        if event['sender_id'] != self.user.id:
            await self.send(text_data=json.dumps({
                'type': 'message',
                'message': event['message']
            }))

    async def read_receipt(self, event):
        """Send read receipt to WebSocket."""
        await self.send(text_data=json.dumps({
            'type': 'read_receipt',
            'message_ids': event['message_ids'],
            'user_id': event['user_id']
        }))

    async def message_reaction(self, event):
        """Send reaction to WebSocket."""
        await self.send(text_data=json.dumps({
            'type': 'reaction',
            'message_id': event['message_id'],
            'reaction': event['reaction'],
            'user_id': event['user_id'],
            'user_name': event['user_name']
        }))

    async def typing_start(self, event):
        """Send typing start to WebSocket."""
        if event['user_id'] != self.user.id:  # Don't send to self
            await self.send(text_data=json.dumps({
                'type': 'typing_start',
                'user_id': event['user_id'],
                'user_name': event['user_name']
            }))

    async def typing_stop(self, event):
        """Send typing stop to WebSocket."""
        if event['user_id'] != self.user.id:  # Don't send to self
            await self.send(text_data=json.dumps({
                'type': 'typing_stop',
                'user_id': event['user_id']
            }))

    async def online_status_update(self, event):
        """Send online status update to WebSocket."""
        await self.send(text_data=json.dumps({
            'type': 'online_status',
            'user_id': event['user_id'],
            'is_online': event['is_online'],
            'conversation_id': event['conversation_id']
        }))

    # Database operations
    @database_sync_to_async
    def can_access_conversation(self):
        """Check if user can access the conversation."""
        try:
            conversation = Conversation.objects.get(id=self.conversation_id)
            return conversation.participants.filter(id=self.user.id).exists()
        except Conversation.DoesNotExist:
            return False

    @database_sync_to_async
    def create_message(self, body, parent_message_id=None, message_type='text'):
        """Create a new message in the database."""
        try:
            from .services.messaging_service import MessagingService
            from .models import Message

            conversation = Conversation.objects.get(id=self.conversation_id)

            # Parse tagged entities
            cleaned_body, tagged_users, tagged_loans = MessagingService.parse_tagged_entities(body, self.user)

            # Get parent message if provided
            parent_message = None
            if parent_message_id:
                try:
                    parent_message = Message.objects.get(id=parent_message_id, conversation=conversation)
                except Message.DoesNotExist:
                    pass

            message = MessagingService.send_message(
                conversation=conversation,
                sender=self.user,
                body=cleaned_body,
                tagged_users=tagged_users,
                tagged_loans=tagged_loans,
                parent_message=parent_message,
                message_type=message_type
            )
            return message
        except Exception as e:
            logger.exception('Error creating message')
            return None

    @database_sync_to_async
    def mark_messages_read(self, message_ids):
        """Mark messages as read."""
        Message.objects.filter(
            id__in=message_ids,
            conversation_id=self.conversation_id
        ).exclude(sender=self.user).update(is_read=True)

    @database_sync_to_async
    def add_reaction(self, message_id, reaction):
        """Add reaction to message."""
        try:
            message = Message.objects.get(id=message_id, conversation_id=self.conversation_id)
            message.add_reaction(reaction, self.user)
        except Message.DoesNotExist:
            pass

    @database_sync_to_async
    def update_online_status(self, is_online):
        """Update user's online status in conversation."""
        self.user.is_online = is_online
        if is_online:
            self.user.last_seen = timezone.now()
        self.user.save(update_fields=['is_online', 'last_seen'])

        # Broadcast status change to conversation
        if hasattr(self, 'room_group_name'):
            # This will be called from the main consumer
            pass

    @database_sync_to_async
    def send_conversation_info(self):
        """Send initial conversation information."""
        # This will be implemented when we add the feature
        pass

    @database_sync_to_async
    def serialize_message(self, message):
        """Serialize message for WebSocket transmission."""
        return {
            'id': message.id,
            'conversation_id': str(message.conversation_id),
            'body': message.body,
            'sender': {
                'id': message.sender.id if message.sender else None,
                'name': f"{message.sender.first_name} {message.sender.last_name}" if message.sender else 'System'
            },
            'sent_at': message.sent_at.isoformat(),
            'is_read': message.is_read,
            'tagged_users': [{'id': str(u.id), 'name': f"{u.first_name} {u.last_name}"} for u in message.tagged_users.all()],
            'tagged_loans': [{
                'id': str(loan.id),
                'application_id': loan.application_id,
                'amount': str(loan.amount) if loan.amount else None
            } for loan in message.tagged_loans.all()],
            'attachments': [{
                'id': att.id,
                'file_name': att.file.name.split('/')[-1],
                'file_url': att.file.url
            } for att in message.attachments.all()]
        }


class TypingConsumer(AsyncWebsocketConsumer):
    """Consumer for typing indicators."""

    async def connect(self):
        """Handle connection."""
        self.conversation_id = self.scope['url_route']['kwargs']['conversation_id']
        self.room_group_name = f'typing_{self.conversation_id}'
        self.user = self.scope['user']

        await self.channel_layer.group_add(
            self.room_group_name,
            self.channel_name
        )

        await self.accept()

    async def disconnect(self, close_code):
        """Handle disconnection."""
        await self.channel_layer.group_discard(
            self.room_group_name,
            self.channel_name
        )

    async def receive(self, text_data):
        """Handle typing events."""
        try:
            data = json.loads(text_data)
            event_type = data.get('type')

            if event_type == 'typing_start':
                await self.channel_layer.group_send(
                    self.room_group_name,
                    {
                        'type': 'typing_indicator',
                        'action': 'start',
                        'user_id': self.user.id,
                        'user_name': f"{self.user.first_name} {self.user.last_name}"
                    }
                )
            elif event_type == 'typing_stop':
                await self.channel_layer.group_send(
                    self.room_group_name,
                    {
                        'type': 'typing_indicator',
                        'action': 'stop',
                        'user_id': self.user.id
                    }
                )
        except json.JSONDecodeError:
            pass

    async def typing_indicator(self, event):
        """Send typing indicator to WebSocket."""
        if event['user_id'] != self.user.id:  # Don't send to self
            await self.send(text_data=json.dumps(event))


class StatusConsumer(AsyncWebsocketConsumer):
    """Consumer for online/offline status updates."""

    async def connect(self):
        """Handle connection."""
        self.user = self.scope['user']
        self.user_group_name = f'user_{self.user.id}'

        await self.channel_layer.group_add(
            self.user_group_name,
            self.channel_name
        )

        await self.accept()

        # Mark user as online
        await self.update_user_status(True)

    async def disconnect(self, close_code):
        """Handle disconnection."""
        await self.update_user_status(False)

        await self.channel_layer.group_discard(
            self.user_group_name,
            self.channel_name
        )

    async def receive(self, text_data):
        """Handle status updates."""
        try:
            data = json.loads(text_data)
            if data.get('type') == 'status_update':
                is_online = data.get('is_online', False)
                await self.update_user_status(is_online)
        except json.JSONDecodeError:
            pass

    @database_sync_to_async
    def update_user_status(self, is_online):
        """Update user's online status."""
        self.user.is_online = is_online
        if is_online:
            self.user.last_seen = timezone.now()
        else:
            self.user.last_seen = timezone.now()
        self.user.save(update_fields=['is_online', 'last_seen'])


class PaymentConsumer(AsyncWebsocketConsumer):
    """WebSocket consumer for real-time payment notifications."""

    async def connect(self):
        """Handle WebSocket connection."""
        self.user = self.scope['user']
        
        if not self.user.is_authenticated:
            await self.close()
            return

        self.room_group_name = f'payments_{self.user.id}'

        # Join room group
        await self.channel_layer.group_add(
            self.room_group_name,
            self.channel_name
        )

        await self.accept()
        logger.info(f'User {self.user.id} connected to payment notifications')

    async def disconnect(self, close_code):
        """Handle WebSocket disconnection."""
        # Leave room group
        await self.channel_layer.group_discard(
            self.room_group_name,
            self.channel_name
        )
        logger.info(f'User {self.user.id} disconnected from payment notifications')

    async def receive(self, text_data):
        """Handle incoming messages (if needed)."""
        pass

    async def payment_status_update(self, event):
        """Send payment status update to WebSocket."""
        await self.send(text_data=json.dumps({
            'type': 'payment_status_update',
            'loan_id': event['loan_id'],
            'status': event['status'],
            'message': event.get('message', '')
        }))

    async def notification(self, event):
        """Send general notification to WebSocket."""
        await self.send(text_data=json.dumps({
            'type': 'notification',
            'message': event['message']
        }))