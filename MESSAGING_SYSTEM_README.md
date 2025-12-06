# Django Internal Messaging System

## Overview
This system implements a comprehensive internal messaging platform for loan management, allowing secure communication between clients and branch-specific admins. The system automatically handles loan rejection notifications and supports advanced features like admin tagging and file attachments.

## Architecture

### Models

#### Extended Loan Model
- `rejected_at`: DateTimeField - Timestamp when loan was rejected
- `conversation`: OneToOneField - Links to associated messaging conversation

#### Extended Message Model
- `tagged_users`: ManyToManyField - Admins tagged in the message

#### Existing Models
- `Conversation`: Manages message threads
- `Message`: Individual messages with sender, body, and metadata
- `MessageAttachment`: File attachments for messages
- `LoanRejectionReason`: Predefined rejection templates

### Services

#### MessagingService (messaging/services/messaging_service.py)

**Core Methods:**
- `get_or_create_conversation_for_loan(loan)`: Creates conversation for loan discussions
- `send_message(conversation, sender, body, tagged_users, attachments)`: Sends messages with features
- `render_rejection_template(loan, rejection_reason)`: Renders rejection messages with placeholders
- `send_loan_rejection_message(loan, rejection_reason)`: Automated rejection messaging
- `mark_messages_as_read(conversation, user)`: Marks messages as read
- `parse_tagged_users(body)`: Parses @username mentions
- `get_conversations_for_admin(admin_user)`: Branch-filtered conversations for admins
- `get_conversations_for_user(user)`: User conversations
- `validate_file_upload(file)`: Security validation for uploads

### Views

#### API Endpoints
- `api_conversations/`: Lists conversations (branch-filtered for admins)
- `api_conversation_messages/<id>/`: Messages in conversation with access control
- `api_send_message/`: Send messages with tagging and attachments
- `api_search_users/`: Search users for new conversations

#### Access Control
- **Admins**: Only access conversations for loans in their branch
- **Users**: Only access their own conversations
- **Branch Isolation**: Conversations are branch-specific

### Workflows

#### Loan Rejection Process
1. Admin rejects loan via `loans/views.py` API
2. System sets `loan.rejected_at` and `loan.rejection_reason`
3. `MessagingService.send_loan_rejection_message()` creates conversation
4. Rejection message sent using template with placeholders:
   - `{loan_id}`: Application ID
   - `{reason}`: Rejection reason title
   - `{user_name}`: Client full name
   - `{amount}`: Loan amount
   - `{branch}`: Branch name

#### Message Sending
1. Parse @username tags from message body
2. Validate and attach files (max 10MB, allowed types)
3. Create message with tagged users and attachments
4. Update conversation timestamp
5. Send real-time updates (polling-based)

#### Conversation Management
- **Auto-creation**: Conversations created on first loan-related message
- **Branch filtering**: Admins only see their branch's loan conversations
- **Read tracking**: Messages marked as read on view
- **Timestamp updates**: Conversation updated_at refreshed on new messages

## Security Features

### File Handling
- Size limit: 10MB per file
- Allowed types: PDF, DOC/DOCX, TXT, JPG/PNG/GIF
- Secure storage in `messaging/attachments/`
- Filename sanitization

### Access Control
- Branch-based conversation isolation
- User permission validation
- CSRF protection on all forms
- Admin role verification

### Data Validation
- File type and size validation
- User existence checks for tagging
- Conversation ownership verification

## Database Optimization

### Query Optimizations
- `select_related()` for sender information
- `prefetch_related()` for tagged users and attachments
- Efficient annotation for unread counts
- Pagination with 10 conversations per page

### Indexing Strategy
- Conversation updated_at for ordering
- Message sent_at for chronological display
- Foreign key indexes on conversation relationships

## Frontend Features

### Admin Interface
- Branch-filtered conversation list
- @username tagging with autocomplete
- File attachment support
- Real-time message polling (15s intervals)
- Rejection status indicators

### Client Interface
- Conversation history
- File download capabilities
- Tag notifications
- Responsive design with Bootstrap

## API Response Formats

### Conversation List
```json
{
  "conversations": [{
    "id": 1,
    "subject": "Loan #APP123 Discussion",
    "is_loan_conversation": true,
    "loan_id": "APP123",
    "loan_status": "rejected",
    "unread_count": 2
  }],
  "pagination": {
    "current_page": 1,
    "total_pages": 5
  }
}
```

### Message Detail
```json
{
  "id": 1,
  "body": "Your loan has been reviewed",
  "tagged_users": [{"id": 2, "name": "John Admin"}],
  "attachments": [{
    "file_name": "rejection_letter.pdf",
    "file_url": "/media/messaging/attachments/file.pdf"
  }]
}
```

## Best Practices Implemented

### Performance
- Lazy loading of related objects
- Efficient database queries
- Client-side caching of conversations
- Optimized file serving

### Security
- Input sanitization
- File type validation
- Access control at view level
- CSRF protection

### User Experience
- Skeleton loading states
- Real-time updates
- Responsive design
- Clear error messaging

### Maintainability
- Service layer abstraction
- Modular code structure
- Comprehensive error handling
- Clear separation of concerns

## Deployment Considerations

### File Storage
- Configure `MEDIA_ROOT` and `MEDIA_URL`
- Set up proper file permissions
- Consider cloud storage for production

### Database
- Ensure proper indexing on new fields
- Monitor query performance
- Set up database backups

### Monitoring
- Log messaging activity
- Monitor file upload sizes
- Track conversation volumes

## Future Enhancements

### Potential Features
- Real-time WebSocket messaging
- Message encryption
- Bulk file operations
- Advanced search and filtering
- Message templates library
- Integration with email/SMS gateways