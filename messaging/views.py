from django.shortcuts import render, get_object_or_404, redirect
from django.http import JsonResponse
from django.contrib.auth.decorators import login_required
from django.db.models import Q, Max, Count
from django.utils import timezone
from django.contrib import messages
from django.core.paginator import Paginator
from .models import LoanRejectionReason, Conversation, Message, MessageAttachment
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
    if request.user.is_staff or request.user.is_superuser:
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
        conversations = Conversation.objects.filter(
            participants=user
        ).prefetch_related(
            'participants', 'messages'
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
            # Get last message
            last_message = conversation.messages.last()
            
            # Get other participants
            other_participants = conversation.participants.exclude(id=user.id)
            
            conversations_data.append({
                'id': conversation.id,
                'subject': conversation.subject,
                'participants': [{
                    'id': p.id,
                    'name': f"{p.first_name} {p.last_name}",
                    'email': p.email
                } for p in other_participants],
                'last_message': {
                    'body': last_message.body[:100] + '...' if last_message and len(last_message.body) > 100 else (last_message.body if last_message else ''),
                    'sender': f"{last_message.sender.first_name} {last_message.sender.last_name}" if last_message and last_message.sender else '',
                    'sent_at': last_message.sent_at.isoformat() if last_message else conversation.created_at.isoformat()
                } if last_message else None,
                'unread_count': conversation.unread_count,
                'created_at': conversation.created_at.isoformat(),
                'updated_at': conversation.updated_at.isoformat()
            })
        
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
        return JsonResponse({'error': str(e)}, status=500)


@login_required
def api_conversation_messages(request, conversation_id):
    """API endpoint to get messages in a conversation."""
    try:
        conversation = get_object_or_404(Conversation, id=conversation_id)
        
        # Check if user is participant
        if not conversation.participants.filter(id=request.user.id).exists():
            return JsonResponse({'error': 'Access denied'}, status=403)
        
        # Mark messages as read
        conversation.messages.filter(
            is_read=False
        ).exclude(
            sender=request.user
        ).update(is_read=True)
        
        # Get messages
        messages = conversation.messages.select_related('sender').order_by('sent_at')
        
        messages_data = []
        for message in messages:
            messages_data.append({
                'id': message.id,
                'body': message.body,
                'sender': {
                    'id': message.sender.id if message.sender else None,
                    'name': f"{message.sender.first_name} {message.sender.last_name}" if message.sender else 'Unknown',
                    'is_current_user': message.sender.id == request.user.id if message.sender else False
                },
                'sent_at': message.sent_at.isoformat(),
                'is_read': message.is_read
            })
        
        # Get conversation details
        other_participants = conversation.participants.exclude(id=request.user.id)
        
        return JsonResponse({
            'conversation': {
                'id': conversation.id,
                'subject': conversation.subject,
                'participants': [{
                    'id': p.id,
                    'name': f"{p.first_name} {p.last_name}",
                    'email': p.email
                } for p in other_participants]
            },
            'messages': messages_data
        })
    
    except Exception as e:
        return JsonResponse({'error': str(e)}, status=500)


@login_required
def api_send_message(request):
    """API endpoint to send a message."""
    if request.method != 'POST':
        return JsonResponse({'error': 'Method not allowed'}, status=405)
    
    try:
        data = json.loads(request.body)
        conversation_id = data.get('conversation_id')
        recipient_id = data.get('recipient_id')
        subject = data.get('subject', '')
        body = data.get('body')
        
        if not body:
            return JsonResponse({'error': 'Message body is required'}, status=400)
        
        if conversation_id:
            # Send to existing conversation
            conversation = get_object_or_404(Conversation, id=conversation_id)
            
            # Check if user is participant
            if not conversation.participants.filter(id=request.user.id).exists():
                return JsonResponse({'error': 'Access denied'}, status=403)
        
        elif recipient_id:
            # Start new conversation
            recipient = get_object_or_404(User, id=recipient_id)
            
            # Check if conversation already exists
            existing_conversation = Conversation.objects.filter(
                participants=request.user
            ).filter(
                participants=recipient
            ).first()
            
            if existing_conversation:
                conversation = existing_conversation
            else:
                # Create new conversation
                conversation = Conversation.objects.create(
                    subject=subject or f"Conversation with {recipient.first_name} {recipient.last_name}"
                )
                conversation.participants.add(request.user, recipient)
        
        else:
            return JsonResponse({'error': 'Either conversation_id or recipient_id is required'}, status=400)
        
        # Create message
        message = Message.objects.create(
            conversation=conversation,
            sender=request.user,
            body=body
        )
        
        # Update conversation timestamp
        conversation.updated_at = timezone.now()
        conversation.save()
        
        return JsonResponse({
            'success': True,
            'message': {
                'id': message.id,
                'body': message.body,
                'sender': {
                    'id': message.sender.id,
                    'name': f"{message.sender.first_name} {message.sender.last_name}",
                    'is_current_user': True
                },
                'sent_at': message.sent_at.isoformat(),
                'is_read': message.is_read
            },
            'conversation_id': conversation.id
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
