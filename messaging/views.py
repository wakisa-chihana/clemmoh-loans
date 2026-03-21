from django.shortcuts import render, get_object_or_404, redirect
from django.http import JsonResponse, Http404
from django.contrib.auth.decorators import login_required
from django.views.decorators.csrf import csrf_exempt
from django.db.models import Q, Max, Count
import logging
from django.utils import timezone
from django.contrib import messages
from django.core.paginator import Paginator
from .models import LoanRejectionReason, Conversation, Message, MessageAttachment
from .services.messaging_service import MessagingService
from users.models import User
from loans.models import Loan
import json

# Create your views here.

@login_required
def api_loan_rejection_reasons(request):
    """
    API endpoint to fetch active loan rejection reasons.
    """
    reasons = LoanRejectionReason.objects.filter(is_active=True).values('id', 'title', 'message_template')
    return JsonResponse(list(reasons), safe=False)


@login_required
def user_messaging(request):
    """Messaging page for regular users."""
    if getattr(request.user, 'is_staff', False) or request.user.is_superuser:
        return redirect('/system-admin/messaging/')
    return render(request, 'systems_users/messaging.html')


@login_required
def admin_messaging(request):
    """Messaging page for admin users."""
    if not (getattr(request.user, 'is_staff', False) or getattr(request.user, 'is_superuser', False)):
        return redirect('users:dashboard')
    
    return render(request, 'systems_admins/messaging.html')


@login_required
def api_conversations(request):
    """API endpoint to get user's conversations."""
    try:
        user = request.user
        is_admin = getattr(user, 'is_staff', False) or getattr(user, 'is_superuser', False)
        archived_only = request.GET.get('archived', 'false').lower() in ('1', 'true', 'yes')

        if is_admin:
            # Admin view: only conversations for loans in their branch
            conversations = MessagingService.get_conversations_for_admin(user)
        else:
            # User view: all their conversations
            conversations = MessagingService.get_conversations_for_user(user)

        if archived_only:
            conversations = conversations.filter(archived_by=user)
        else:
            conversations = conversations.exclude(archived_by=user)

        conversations = conversations.prefetch_related(
            'participants', 'messages', 'messages__tagged_users'
        ).annotate(
            last_message_time=Max('messages__sent_at'),
            unread_count=Count(
                'messages',
                filter=Q(messages__is_read=False) & ~Q(messages__sender=user)
            )
        ).order_by('-last_message_time')

        # Pagination
        page = int(request.GET.get('page', 1))
        paginator = Paginator(conversations, 10)
        conversations_page = paginator.get_page(page)

        conversations_data = []
        for conversation in conversations_page:
            # Use enhanced context
            conv_context = MessagingService.get_conversation_context(conversation, user)
            conversations_data.append(conv_context)

        return JsonResponse({
            'conversations': conversations_data,
            'pagination': {
                'current_page': conversations_page.number,
                'total_pages': paginator.num_pages,
                'has_next': conversations_page.has_next(),
                'has_previous': conversations_page.has_previous(),
                'total': paginator.count
            }
        })

    except Exception as e:
        logging.exception('api_conversations failed')
        return JsonResponse({'error': 'Failed to load conversations', 'detail': str(e)}, status=500)


@login_required
def api_conversation_messages(request, conversation_id):
    """API endpoint to get messages in a conversation."""
    try:
        try:
            conversation = get_object_or_404(Conversation, id=conversation_id)
        except Http404:
            return JsonResponse({'error': 'Conversation not found'}, status=404)
        user = request.user
        is_admin = getattr(user, 'is_staff', False) or getattr(user, 'is_superuser', False)

        # Check access permissions
        has_access = False
        if is_admin:
            # Admin should be allowed if they're a participant OR if the conversation
            # is linked to a loan in their branch.
            if conversation.participants.filter(id=user.id).exists():
                has_access = True
            else:
                # Safely attempt to get reverse OneToOne loan relation
                try:
                    loan = conversation.loan
                except Loan.DoesNotExist:
                    loan = None

                if loan:
                    admin_branch = user.admin_profile.branch if hasattr(user, 'admin_profile') else None
                    has_access = bool(admin_branch and loan.branch == admin_branch)
                else:
                    has_access = False
        else:
            # Regular user must be participant
            has_access = conversation.participants.filter(id=user.id).exists()

        if not has_access:
            logging.warning(
                'api_conversation_messages access denied: user=%s conversation=%s is_admin=%s',
                getattr(user, 'id', None), getattr(conversation, 'id', None), is_admin
            )
            return JsonResponse({'error': 'Access denied', 'reason': 'insufficient_permissions'}, status=403)

        # Handle search query
        search_query = request.GET.get('search', '').strip()

        # Get pagination parameters
        page = int(request.GET.get('page', 1))
        page_size = min(int(request.GET.get('page_size', 50)), 100)  # Max 100 messages per page

        if search_query:
            # Search messages
            messages_qs = MessagingService.search_messages(conversation, search_query, user)
            messages_data = []
            for message in messages_qs:
                messages_data.append({
                    'id': message.id,
                    'body': message.body,
                    'sender': {
                        'id': message.sender.id if message.sender else None,
                        'name': f"{message.sender.first_name} {message.sender.last_name}" if message.sender else 'System',
                        'is_current_user': message.sender.id == user.id if message.sender else False
                    },
                    'sent_at': message.sent_at.isoformat(),
                    'is_read': message.is_read,
                    'tagged_users': [{'id': u.id, 'name': f"{u.first_name} {u.last_name}"} for u in message.tagged_users.all()],
                    'tagged_loans': [{
                        'id': loan.id,
                        'application_id': loan.application_id,
                        'amount': str(loan.amount) if loan.amount else None
                    } for loan in message.tagged_loans.all()],
                    'attachments': [{
                        'id': att.id,
                        'file_name': att.file.name.split('/')[-1],
                        'file_url': att.file.url,
                        'file_size': att.file.size
                    } for att in message.attachments.all()],
                    'reactions': message.reactions or {},
                    'parent_message_id': message.parent_message.id if message.parent_message else None,
                    'message_type': message.message_type,
                    'replies_count': message.replies.count()
                })

            response_data = {
                'messages': messages_data,
                'search_query': search_query,
                'total_count': len(messages_data)
            }
        else:
            # Get paginated messages
            result = MessagingService.get_messages_paginated(conversation, page, page_size)
            messages_data = []
            for message in result['messages']:
                messages_data.append({
                    'id': message.id,
                    'body': message.body,
                    'sender': {
                        'id': message.sender.id if message.sender else None,
                        'name': f"{message.sender.first_name} {message.sender.last_name}" if message.sender else 'System',
                        'is_current_user': message.sender.id == user.id if message.sender else False
                    },
                    'sent_at': message.sent_at.isoformat(),
                    'is_read': message.is_read,
                    'tagged_users': [{'id': u.id, 'name': f"{u.first_name} {u.last_name}"} for u in message.tagged_users.all()],
                    'tagged_loans': [{
                        'id': loan.id,
                        'application_id': loan.application_id,
                        'amount': str(loan.amount) if loan.amount else None
                    } for loan in message.tagged_loans.all()],
                    'attachments': [{
                        'id': att.id,
                        'file_name': att.file.name.split('/')[-1],
                        'file_url': att.file.url,
                        'file_size': att.file.size
                    } for att in message.attachments.all()],
                    'reactions': message.reactions or {},
                    'parent_message_id': message.parent_message.id if message.parent_message else None,
                    'message_type': message.message_type,
                    'replies_count': message.replies.count()
                })

            response_data = {
                'messages': messages_data,
                'pagination': result['pagination']
            }

        # Mark messages as read using service
        try:
            MessagingService.mark_messages_as_read(conversation, user)
        except Exception:
            logging.exception('mark_messages_as_read failed')

        # Get conversation context
        conversation_context = MessagingService.get_conversation_context(conversation, user)

        response_data['conversation'] = conversation_context

        return JsonResponse(response_data)

    except Exception as e:
        logging.exception('api_conversation_messages failed')
        return JsonResponse({'error': 'Failed to load messages', 'detail': str(e)}, status=500)


@login_required
@csrf_exempt
def api_send_message(request):
    """API endpoint to send a message."""
    if request.method != 'POST':
        return JsonResponse({'error': 'Method not allowed'}, status=405)

    try:
        # Debug: log content type and a short preview of the body to help diagnose Bad Request issues
        try:
            ct = request.META.get('CONTENT_TYPE', '') or request.content_type or ''
        except Exception:
            ct = ''
        try:
            body_preview = (request.body.decode('utf-8')[:1024]) if isinstance(request.body, (bytes, bytearray)) else str(request.body)[:1024]
        except Exception:
            body_preview = '<unreadable body>'
        logging.debug('api_send_message called: method=%s content_type=%s content_length=%s body_preview=%s', request.method, ct, request.META.get('CONTENT_LENGTH'), body_preview)
        # Support both JSON and form-data (multipart) requests
        conversation_id = None
        recipient_id = None
        subject = ''
        body = None

        content_type = request.META.get('CONTENT_TYPE', '') or request.content_type or ''
        if content_type.startswith('application/json'):
            try:
                raw = request.body.decode('utf-8') if isinstance(request.body, (bytes, bytearray)) else str(request.body)
                data = json.loads(raw) if raw else {}
            except Exception as ex:
                logging.warning('api_send_message: json parse failed: %s raw_length=%s', ex, len(raw) if 'raw' in locals() and raw is not None else 'unknown')
                data = {}
            conversation_id = data.get('conversation_id')
            recipient_id = data.get('recipient_id')
            subject = data.get('subject', '')
            body = data.get('body')
        else:
            # Fallback for form-encoded or multipart requests
            conversation_id = request.POST.get('conversation_id') or request.POST.get('conversation')
            recipient_id = request.POST.get('recipient_id')
            subject = request.POST.get('subject', '')
            body = request.POST.get('body')

        # Allow messages that have either a non-empty body or file attachments
        has_files = bool(request.FILES)
        if not (body and body.strip()) and not has_files:
            logging.warning('api_send_message: missing or empty body and no attachments; content_type=%s conversation_id=%s recipient_id=%s body=%r body_preview=%s', content_type, conversation_id, recipient_id, body, body_preview)
            return JsonResponse({'error': 'Message body is required'}, status=400)

        user = request.user
        is_admin = getattr(user, 'is_staff', False) or getattr(user, 'is_superuser', False)

        if conversation_id:
            # Send to existing conversation
            conversation = get_object_or_404(Conversation, id=conversation_id)

            # Check access permissions
            if is_admin:
                # Admin may send if they are a participant OR if the conversation is linked
                # to a loan in their branch.
                if conversation.participants.filter(id=user.id).exists():
                    pass
                else:
                    # Safely check for reverse OneToOne loan relation without raising
                    try:
                        loan = conversation.loan
                    except Loan.DoesNotExist:
                        loan = None

                    if loan:
                        admin_branch = user.admin_profile.branch if hasattr(user, 'admin_profile') else None
                        if not admin_branch or loan.branch != admin_branch:
                            logging.warning('api_send_message access denied: admin not in loan branch: user=%s conversation=%s', getattr(user, 'id', None), getattr(conversation, 'id', None))
                            return JsonResponse({'error': 'Access denied', 'reason': 'insufficient_permissions'}, status=403)
                    else:
                        logging.warning('api_send_message access denied: admin not a participant: user=%s conversation=%s', getattr(user, 'id', None), getattr(conversation, 'id', None))
                        return JsonResponse({'error': 'Access denied', 'reason': 'insufficient_permissions'}, status=403)
            else:
                # Regular user must be participant
                if not conversation.participants.filter(id=user.id).exists():
                    logging.warning('api_send_message access denied: user not a participant: user=%s conversation=%s', getattr(user, 'id', None), getattr(conversation, 'id', None))
                    return JsonResponse({'error': 'Access denied', 'reason': 'insufficient_permissions'}, status=403)

        elif recipient_id:
            # Start new conversation
            recipient = get_object_or_404(User, id=recipient_id)

            # Check permissions: admins can start conversations with anyone,
            # regular users can only start conversations with admins
            if not is_admin and not (getattr(recipient, 'is_staff', False) or getattr(recipient, 'is_superuser', False)):
                return JsonResponse({'error': 'You can only start conversations with support staff'}, status=403)

            # Check if conversation already exists
            existing_conversation = Conversation.objects.filter(
                participants=user
            ).filter(
                participants=recipient
            ).filter(
                subject=subject
            ).first()

            if existing_conversation:
                conversation = existing_conversation
            else:
                # Create new conversation
                conversation = Conversation.objects.create(
                    subject=subject or f"Conversation with {recipient.first_name} {recipient.last_name}"
                )
                conversation.participants.add(user, recipient)

        else:
            return JsonResponse({'error': 'Either conversation_id or recipient_id is required'}, status=400)

        # Parse additional parameters
        parent_message_id = None
        message_type = 'text'

        if content_type.startswith('application/json'):
            parent_message_id = data.get('parent_message_id')
            message_type = data.get('message_type', 'text')
        else:
            parent_message_id = request.POST.get('parent_message_id')
            message_type = request.POST.get('message_type', 'text')

        # Validate parent message if provided
        parent_message = None
        if parent_message_id:
            try:
                parent_message = Message.objects.get(id=parent_message_id, conversation=conversation)
            except Message.DoesNotExist:
                return JsonResponse({'error': 'Parent message not found'}, status=400)

        # Parse tagged users and loans from message body
        cleaned_body, tagged_users, tagged_loans = MessagingService.parse_tagged_entities(body, user)

        # Handle file attachments
        attachments = []
        if request.FILES:
            for file_key in request.FILES:
                file = request.FILES[file_key]
                try:
                    MessagingService.validate_file_upload(file)
                    attachments.append(file)
                except ValueError as e:
                    return JsonResponse({'error': str(e)}, status=400)

        # Send message using service
        message = MessagingService.send_message(
            conversation=conversation,
            sender=user,
            body=cleaned_body,
            tagged_users=tagged_users,
            tagged_loans=tagged_loans,
            attachments=attachments,
            parent_message=parent_message,
            message_type=message_type
        )

        return JsonResponse({
            'success': True,
            'message': {
                'id': message.id,
                'body': message.body,
                'sender': {
                    'id': message.sender.id if message.sender else None,
                    'name': f"{message.sender.first_name} {message.sender.last_name}" if message.sender else 'System',
                    'is_current_user': message.sender == user if message.sender else False
                },
                'sent_at': message.sent_at.isoformat(),
                'is_read': message.is_read,
                'tagged_users': [{'id': u.id, 'name': f"{u.first_name} {u.last_name}"} for u in message.tagged_users.all()],
                'tagged_loans': [{
                    'id': loan.id,
                    'application_id': loan.application_id,
                    'amount': str(loan.amount) if loan.amount else None
                } for loan in message.tagged_loans.all()],
                'attachments': [{
                    'id': att.id,
                    'file_name': att.file.name.split('/')[-1],
                    'file_url': att.file.url
                } for att in message.attachments.all()],
                'reactions': message.reactions or {},
                'parent_message_id': message.parent_message.id if message.parent_message else None,
                'message_type': message.message_type,
                'replies_count': message.replies.count()
            },
            'conversation_id': conversation.id
        })

    except Exception as e:
        logging.exception('api_send_message failed')
        return JsonResponse({'error': 'Failed to send message', 'detail': str(e)}, status=500)


@login_required
def api_get_support_user(request):
    """
    API endpoint to get a support user ID for regular users to contact.
    """
    try:
        # Find an admin user (preferably one with AdminProfile)
        from users.models import AdminProfile
        admin_profile = AdminProfile.objects.select_related('user').first()
        if admin_profile:
            support_user = admin_profile.user
        else:
            # Fallback to superuser
            support_user = User.objects.filter(is_superuser=True).first()
        
        if not support_user:
            return JsonResponse({'error': 'No support staff available'}, status=404)
        
        return JsonResponse({
            'id': str(support_user.id),
            'name': f"{support_user.first_name} {support_user.last_name}".strip(),
            'email': support_user.email
        })
    
    except Exception as e:
        return JsonResponse({'error': str(e)}, status=500)


@login_required
def api_search_users(request):
    """API endpoint to search for users to start conversations with."""
    try:
        query = request.GET.get('q', '').strip()
        if len(query) < 2:
            return JsonResponse({'users': []})
        
        # Search users (exclude current user)
        users = User.objects.filter(
            Q(first_name__icontains=query) |
            Q(last_name__icontains=query) |
            Q(email__icontains=query)
        ).exclude(id=request.user.id)[:10]
        
        users_data = []
        for user in users:
            users_data.append({
                'id': user.id,
                'name': f"{user.first_name} {user.last_name}",
                'email': user.email,
                'is_staff': getattr(user, 'is_staff', False) or getattr(user, 'is_superuser', False)
            })
        
        return JsonResponse({'users': users_data})
    
    except Exception as e:
        return JsonResponse({'error': str(e)}, status=500)


@login_required
@csrf_exempt
def api_add_reaction(request, message_id):
    """API endpoint to add or remove a reaction to a message."""
    if request.method not in ('POST', 'DELETE'):
        return JsonResponse({'error': 'Method not allowed'}, status=405)

    try:
        message = get_object_or_404(Message, id=message_id)
        user = request.user

        # Check if user has access to the conversation
        if not message.conversation.participants.filter(id=user.id).exists():
            return JsonResponse({'error': 'Access denied'}, status=403)

        # Get reaction from request
        if request.method == 'POST':
            data = json.loads(request.body) if request.body else {}
            reaction = data.get('reaction')
            if not reaction:
                return JsonResponse({'error': 'Reaction is required'}, status=400)

            message.add_reaction(reaction, user)
            action = 'added'
        else:  # DELETE
            reaction = request.GET.get('reaction')
            if not reaction:
                return JsonResponse({'error': 'Reaction is required'}, status=400)

            message.remove_reaction(reaction, user)
            action = 'removed'

        return JsonResponse({
            'success': True,
            'action': action,
            'reaction': reaction,
            'reactions': message.reactions
        })

    except Exception as e:
        logging.exception('api_add_reaction failed')
        return JsonResponse({'error': 'Failed to update reaction', 'detail': str(e)}, status=500)


@login_required
def api_search_conversations(request):
    """API endpoint to search conversations."""
    try:
        query = request.GET.get('q', '').strip()
        if len(query) < 2:
            return JsonResponse({'conversations': []})

        user = request.user
        is_admin = getattr(user, 'is_staff', False) or getattr(user, 'is_superuser', False)

        archived_only = request.GET.get('archived', 'false').lower() in ('1', 'true', 'yes')

        # Search conversations where user is participant
        conversations = Conversation.objects.filter(
            participants=user
        ).filter(
            Q(subject__icontains=query) |
            Q(messages__body__icontains=query) |
            Q(messages__sender__first_name__icontains=query) |
            Q(messages__sender__last_name__icontains=query)
        )

        if archived_only:
            conversations = conversations.filter(archived_by=user)
        else:
            conversations = conversations.exclude(archived_by=user)

        conversations = conversations.distinct().select_related().prefetch_related(
            'participants', 'messages', 'messages__sender'
        )[:20]

        conversations_data = []
        for conversation in conversations:
            # Use enhanced context
            conv_context = MessagingService.get_conversation_context(conversation, user)
            conversations_data.append(conv_context)

        return JsonResponse({'conversations': conversations_data})

    except Exception as e:
        logging.exception('api_search_conversations failed')
        return JsonResponse({'error': str(e)}, status=500)


@login_required
def api_delete_conversation(request, conversation_id):
    """API endpoint to delete a conversation. Accepts DELETE or POST methods."""
    try:
        if request.method not in ('DELETE', 'POST'):
            return JsonResponse({'error': 'Method not allowed'}, status=405)

        conversation = get_object_or_404(Conversation, id=conversation_id)
        user = request.user
        is_admin = getattr(user, 'is_staff', False) or getattr(user, 'is_superuser', False)

        # Permission: participants may delete their own conversations; admins may delete if participant or in same loan branch
        allowed = False
        if conversation.participants.filter(id=user.id).exists():
            allowed = True
        elif is_admin:
            # allow admin if conversation linked to a loan in their branch
            try:
                loan = conversation.loan
            except Loan.DoesNotExist:
                loan = None

            if loan:
                admin_branch = getattr(getattr(user, 'admin_profile', None), 'branch', None)
                allowed = bool(admin_branch and loan.branch == admin_branch)

        if not allowed:
            logging.warning('api_delete_conversation access denied: user=%s conversation=%s', getattr(user, 'id', None), getattr(conversation, 'id', None))
            return JsonResponse({'error': 'Access denied', 'reason': 'insufficient_permissions'}, status=403)

        conversation.delete()
        logging.info('Conversation deleted: id=%s by user=%s', conversation_id, getattr(user, 'id', None))
        return JsonResponse({'success': True})

    except Exception as e:
        logging.exception('api_delete_conversation failed')
        return JsonResponse({'error': 'Failed to delete conversation', 'detail': str(e)}, status=500)


@login_required
def api_archive_conversation(request, conversation_id):
    """Archive a conversation for the current user only."""
    try:
        if request.method != 'POST':
            return JsonResponse({'error': 'Method not allowed'}, status=405)

        conversation = get_object_or_404(Conversation, id=conversation_id)
        user = request.user

        # User must be participant to archive this conversation in their own list.
        if not conversation.participants.filter(id=user.id).exists():
            return JsonResponse({'error': 'Access denied', 'reason': 'insufficient_permissions'}, status=403)

        conversation.archived_by.add(user)
        return JsonResponse({'success': True, 'message': 'Conversation archived'})

    except Exception as e:
        logging.exception('api_archive_conversation failed')
        return JsonResponse({'error': 'Failed to archive conversation', 'detail': str(e)}, status=500)


@login_required
def api_unarchive_conversation(request, conversation_id):
    """Unarchive a conversation for the current user only."""
    try:
        if request.method != 'POST':
            return JsonResponse({'error': 'Method not allowed'}, status=405)

        conversation = get_object_or_404(Conversation, id=conversation_id)
        user = request.user

        if not conversation.participants.filter(id=user.id).exists():
            return JsonResponse({'error': 'Access denied', 'reason': 'insufficient_permissions'}, status=403)

        conversation.archived_by.remove(user)
        return JsonResponse({'success': True, 'message': 'Conversation unarchived'})

    except Exception as e:
        logging.exception('api_unarchive_conversation failed')
        return JsonResponse({'error': 'Failed to unarchive conversation', 'detail': str(e)}, status=500)
