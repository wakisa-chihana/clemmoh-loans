import re
from django.utils import timezone
from django.template import Template, Context
from django.core.files.storage import default_storage
from django.core.files.base import ContentFile
from django.db import transaction
from django.core.exceptions import ValidationError
from ..models import Conversation, Message, MessageAttachment, LoanRejectionReason
from users.models import User, AdminProfile
from loans.models import Loan


class MessagingService:
    """Service class for handling messaging operations."""

    MAX_FILE_SIZE = 10 * 1024 * 1024  # 10MB
    ALLOWED_FILE_TYPES = [
        'application/pdf',
        'image/jpeg',
        'image/png',
        'image/gif',
        'text/plain',
        'application/msword',
        'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    ]

    @staticmethod
    def validate_file_upload(file):
        """
        Validate uploaded file for security and size constraints.
        """
        if file.size > MessagingService.MAX_FILE_SIZE:
            raise ValidationError(f"File size exceeds maximum allowed size of {MessagingService.MAX_FILE_SIZE // (1024*1024)}MB")

        if hasattr(file, 'content_type') and file.content_type not in MessagingService.ALLOWED_FILE_TYPES:
            raise ValidationError(f"File type {file.content_type} is not allowed. Allowed types: {', '.join(MessagingService.ALLOWED_FILE_TYPES)}")

        # Additional security: check file extension
        filename = file.name.lower()
        dangerous_extensions = ['.exe', '.bat', '.cmd', '.scr', '.pif', '.com', '.vbs', '.js', '.jar']
        if any(filename.endswith(ext) for ext in dangerous_extensions):
            raise ValidationError("File type not allowed for security reasons")

        return True

    @staticmethod
    def get_or_create_conversation_for_loan(loan):
        """
        Get or create a conversation for a specific loan.
        Only admins from the same branch can participate.
        """
        if loan.conversation:
            return loan.conversation

        # Get all admins from the same branch
        branch_admins = User.objects.filter(
            admin_profile__branch=loan.branch,
            admin_profile__isnull=False
        )

        # Create conversation
        conversation = Conversation.objects.create(
            subject=f"Loan #{loan.application_id} Discussion"
        )

        # Add loan user and branch admins as participants
        participants = [loan.user] + list(branch_admins)
        conversation.participants.set(participants)

        # Link conversation to loan
        loan.conversation = conversation
        loan.save(update_fields=['conversation'])

        return conversation

    @staticmethod
    def send_message(conversation, sender, body, tagged_users=None, attachments=None):
        """
        Send a message in a conversation.
        """
        with transaction.atomic():
            message = Message.objects.create(
                conversation=conversation,
                sender=sender,
                body=body
            )

            if tagged_users:
                message.tagged_users.set(tagged_users)

            if attachments:
                for attachment in attachments:
                    MessagingService.validate_file_upload(attachment)
                    MessageAttachment.objects.create(
                        message=message,
                        file=attachment
                    )

            # Update conversation timestamp
            conversation.save(update_fields=['updated_at'])

            return message

    @staticmethod
    def render_rejection_template(loan, rejection_reason):
        """
        Render the rejection message template with loan data.
        """
        template = Template(rejection_reason.message_template)
        context = Context({
            'loan_id': loan.application_id,
            'reason': rejection_reason.title,
            'user_name': f"{loan.first_name} {loan.last_name}",
            'amount': loan.amount,
            'branch': loan.branch.branch_name if loan.branch else 'N/A',
        })
        return template.render(context)

    @staticmethod
    def send_loan_rejection_message(loan, rejection_reason):
        """
        Automatically send a rejection message to the client.
        Tags the loan as rejected in the conversation.
        """
        conversation = MessagingService.get_or_create_conversation_for_loan(loan)

        # Render the message
        message_body = MessagingService.render_rejection_template(loan, rejection_reason)

        # Add loan rejection tag to the message
        tagged_body = f"[LOAN REJECTED] {message_body}"

        # Send as system/admin message (no sender for automated messages)
        message = MessagingService.send_message(
            conversation=conversation,
            sender=None,  # Automated message
            body=tagged_body
        )

        return message

    @staticmethod
    def mark_messages_as_read(conversation, user):
        """
        Mark all messages in a conversation as read for a user.
        """
        Message.objects.filter(
            conversation=conversation
        ).exclude(sender=user).update(is_read=True)

    @staticmethod
    def parse_tagged_users(body):
        """
        Parse @username mentions from message body.
        Returns tuple of (cleaned_body, tagged_users_list)
        Enhanced to handle multiple @ mentions and preserve formatting.
        """
        # Find all @username patterns (word characters, dots, underscores)
        tagged_usernames = re.findall(r'@(\w+(?:\.\w+)*)', body)

        # Remove @ mentions from body but keep the username
        cleaned_body = re.sub(r'@(\w+(?:\.\w+)*)', r'\1', body)

        # Get users by username
        tagged_users = []
        for username in tagged_usernames:
            try:
                user = User.objects.get(username=username)
                tagged_users.append(user)
            except User.DoesNotExist:
                pass  # Ignore invalid usernames

        return cleaned_body.strip(), tagged_users

    @staticmethod
    def get_conversations_for_admin(admin_user):
        """
        Get conversations accessible to an admin:
        1. Conversations where the admin is a participant
        2. Loan conversations from the admin's branch
        """
        from django.db.models import Q

        # Get admin's branch
        admin_branch = admin_user.admin_profile.branch if hasattr(admin_user, 'admin_profile') and admin_user.admin_profile else None

        # Conversations where admin is a participant
        participant_conversations = Conversation.objects.filter(participants=admin_user)

        # Loan conversations from admin's branch (if admin has a branch)
        loan_conversations = Conversation.objects.none()
        if admin_branch:
            loan_conversations = Conversation.objects.filter(
                loan__branch=admin_branch,
                loan__isnull=False
            )

        # Combine and deduplicate
        return (participant_conversations | loan_conversations).distinct()

    @staticmethod
    def get_conversations_for_user(user):
        """
        Get conversations for a regular user.
        """
        return Conversation.objects.filter(participants=user)

    @staticmethod
    def attach_file_to_message(message, file):
        """
        Attach a file to an existing message.
        """
        attachment = MessageAttachment.objects.create(
            message=message,
            file=file
        )
        return attachment

    @staticmethod
    def get_conversation_context(conversation, user):
        """
        Get rich context for a conversation including loan status, tags, etc.
        Makes messaging feel more like modern messaging apps.
        """
        # Build a JSON-serializable context dict for the frontend
        context = {
            'id': str(conversation.id),
            'subject': conversation.subject,
            'participants': [],
            'last_message': None,
            'unread_count': 0,
            'is_loan_conversation': False,
            'loan_status': None,
            'loan_rejection_reason': None,
            'tagged_users': [],
            'message_count': 0,
            'updated_at': conversation.updated_at.isoformat() if getattr(conversation, 'updated_at', None) else None
        }
        
        # Get participants
        for participant in conversation.participants.all():
            context['participants'].append({
                'id': str(participant.id),
                'name': f"{participant.first_name} {participant.last_name}",
                'is_current_user': str(participant.id) == str(user.id),
                'is_admin': getattr(participant, 'is_staff', False) or getattr(participant, 'is_superuser', False)
            })
        
        # Get loan info if applicable (safe reverse OneToOne lookup)
        try:
            loan = conversation.loan
        except Loan.DoesNotExist:
            loan = None

        if loan:
            context.update({
                'is_loan_conversation': True,
                'loan_id': str(loan.application_id) if loan.application_id is not None else None,
                'loan_status': loan.status,
                'loan_amount': str(loan.amount) if getattr(loan, 'amount', None) is not None else None,
                'loan_rejection_reason': loan.rejection_reason,
                'loan_rejected_at': loan.rejected_at.isoformat() if loan.rejected_at else None
            })
        
        # Get message stats
        messages_qs = conversation.messages.all()
        context['message_count'] = messages_qs.count()

        # Get last message and make it serializable
        last_message = messages_qs.last()
        if last_message:
            context['last_message'] = {
                'id': str(last_message.id),
                'body': last_message.body[:100] + '...' if len(last_message.body) > 100 else last_message.body,
                'sender': f"{last_message.sender.first_name} {last_message.sender.last_name}" if last_message.sender else 'System',
                'sent_at': last_message.sent_at.isoformat() if getattr(last_message, 'sent_at', None) else None,
                'has_attachments': last_message.attachments.exists(),
                'tagged_users': [{'id': str(u.id), 'name': f"{u.first_name} {u.last_name}"} for u in last_message.tagged_users.all()]
            }

            # Collect all tagged users in conversation (as list of names)
            tagged = []
            for msg in messages_qs:
                for u in msg.tagged_users.all():
                    name = f"{u.first_name} {u.last_name}"
                    if name not in tagged:
                        tagged.append(name)
            context['tagged_users'] = tagged

        # Get unread count for user (integer)
        context['unread_count'] = messages_qs.filter(is_read=False).exclude(sender=user).count()
        
        return context
        
    @staticmethod
    def get_conversation_participants(conversation, requesting_user):
        """
        Get participants for a conversation with access control.
        """
        is_admin = getattr(requesting_user, 'is_staff', False) or getattr(requesting_user, 'is_superuser', False)

        participants = []
        for participant in conversation.participants.all():
            # Hide sensitive info for non-admins
            participant_data = {
                'id': participant.id,
                'name': f"{participant.first_name} {participant.last_name}",
                'is_current_user': participant.id == requesting_user.id,
                'is_admin': getattr(participant, 'is_staff', False) or getattr(participant, 'is_superuser', False)
            }

            # Only show email/contact for admins or the user themselves
            if is_admin or participant.id == requesting_user.id:
                participant_data['email'] = participant.email

            participants.append(participant_data)

        return participants