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
    def send_message(conversation, sender, body, tagged_users=None, tagged_loans=None, attachments=None, parent_message=None, message_type='text'):
        """
        Send a message in a conversation.
        """
        with transaction.atomic():
            message = Message.objects.create(
                conversation=conversation,
                sender=sender,
                body=body,
                parent_message=parent_message,
                message_type=message_type
            )

            if tagged_users:
                message.tagged_users.set(tagged_users)

            if tagged_loans:
                message.tagged_loans.set(tagged_loans)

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
        template = rejection_reason.message_template
        return template.format(
            loan_id=loan.application_id,
            user_name=f"{loan.first_name} {loan.last_name}",
            amount=loan.amount,
            duration_weeks=loan.original_duration_weeks,
            email=loan.email,
            phone=loan.phone or 'N/A',
            branch_name=loan.branch.branch_name if loan.branch else 'N/A'
        )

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
    def parse_tagged_entities(body, user):
        """
        Parse @username and @loan_id mentions from message body.
        Returns tuple of (cleaned_body, tagged_users_list, tagged_loans_list)
        Enhanced to handle multiple @ mentions and preserve formatting.
        Validates permissions: customers can only tag their own loans, admins can tag any loan.
        """
        from loans.models import Loan

        # Find all @ patterns (word characters, dots, underscores, numbers)
        tagged_entities = re.findall(r'@(\w+(?:\.\w+|\d+)*)', body)

        # Remove @ mentions from body but keep the entity
        cleaned_body = re.sub(r'@(\w+(?:\.\w+|\d+)*)', r'\1', body)

        # Separate users and loans
        tagged_users = []
        tagged_loans = []
        is_admin = getattr(user, 'is_staff', False) or getattr(user, 'is_superuser', False)

        for entity in tagged_entities:
            # Try to match as loan first (check if it looks like a loan ID)
            try:
                # If entity contains digits and might be a loan ID
                if any(char.isdigit() for char in entity):
                    loan = Loan.objects.get(application_id=entity)
                    # Check permissions
                    if is_admin or loan.user == user:
                        tagged_loans.append(loan)
                    # If not authorized, silently ignore (don't add to tagged_loans)
                else:
                    # Try as username
                    tagged_user = User.objects.get(username=entity)
                    tagged_users.append(tagged_user)
            except (Loan.DoesNotExist, User.DoesNotExist, ValueError):
                # Silently ignore invalid tags
                pass

        return cleaned_body.strip(), tagged_users, tagged_loans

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
    def get_messages_paginated(conversation, page=1, page_size=50):
        """
        Get messages for a conversation with pagination.
        Returns messages in reverse chronological order (newest first).
        """
        from django.core.paginator import Paginator

        messages = conversation.messages.select_related('sender').prefetch_related(
            'tagged_users', 'attachments', 'replies'
        ).order_by('-sent_at')

        paginator = Paginator(messages, page_size)
        page_obj = paginator.get_page(page)

        return {
            'messages': list(page_obj.object_list),
            'pagination': {
                'current_page': page_obj.number,
                'total_pages': paginator.num_pages,
                'has_next': page_obj.has_next(),
                'has_previous': page_obj.has_previous(),
                'total_count': paginator.count
            }
        }

    @staticmethod
    def search_messages(conversation, query, user=None):
        """
        Search messages in a conversation.
        """
        from django.db.models import Q

        messages = conversation.messages.select_related('sender').prefetch_related(
            'tagged_users', 'attachments'
        ).filter(
            Q(body__icontains=query) |
            Q(sender__first_name__icontains=query) |
            Q(sender__last_name__icontains=query)
        ).order_by('-sent_at')

        # If user provided, filter by access permissions
        if user:
            # Additional filtering can be added here based on user permissions
            pass

        return messages[:50]  # Limit results