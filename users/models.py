from django.db import models
from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.contrib.auth.models import PermissionsMixin
from django.utils import timezone
from django.db.models.signals import post_save
from django.dispatch import receiver
from typing import Optional


class UserManager(BaseUserManager):
	use_in_migrations = True

	def create_user(self, email, phone, id_number, password=None, **extra_fields):
		if not email:
			raise ValueError('The Email must be set')
		email = self.normalize_email(email)
		user = self.model(email=email, phone=phone, id_number=id_number, **extra_fields)
		user.set_password(password)
		user.save(using=self._db)
		return user

	def create_superuser(self, email, phone, id_number, password=None, **extra_fields):
		extra_fields.setdefault('is_active', True)
		extra_fields.setdefault('is_verified', True)
		# create base user
		user = self.create_user(email, phone, id_number, password, **extra_fields)
		# ensure Django superuser flag is set
		user.is_superuser = True
		user.save(using=self._db)
		# ensure a corresponding AdminProfile exists and mark as super_admin
		AdminProfile.objects.create(user=user, super_admin=True)
		return user

	def create_supervisor(self, first_name, last_name, email, phone, id_number, password=None, **extra_fields):
		"""Create a supervisor account.

		- Requires `first_name` and `last_name` explicitly.
		- Creates the `User`, sets `is_superuser=True` (keep if you want supervisors
		  to have full permissions — we can change this if you prefer), and creates
		  an `AdminProfile` with `super_admin=True` so the user is considered staff
		  by the `is_staff` property.
		- The `post_save` signal on `AdminProfile` will ensure a `Role` named
		  `supervisor` exists and is assigned when the `AdminProfile` is created.
		"""
		extra_fields.setdefault('is_active', True)
		extra_fields.setdefault('is_verified', True)
		# create base user and pass first/last name through extra_fields
		extra_fields.update({'first_name': first_name, 'last_name': last_name})
		user = self.create_user(email, phone, id_number, password, **extra_fields)
		# mark as Django superuser
		user.is_superuser = True
		user.save(using=self._db)
		# create admin profile flagged as super_admin so `is_staff` property returns True
		AdminProfile.objects.create(user=user, super_admin=True)
		return user


import uuid


class User(AbstractBaseUser, PermissionsMixin):
	# Use a UUID as the model's primary key `id` (db column `user_id`).
	# WARNING: This is a destructive schema change for existing databases
	# that currently have `user_id` as an integer primary key. Run the
	# generated migration with care and a backup.
	id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, db_column='user_id')
	first_name = models.CharField(max_length=100)
	last_name = models.CharField(max_length=100)
	email = models.EmailField(max_length=150, unique=True)
	phone = models.CharField(max_length=20, unique=True)
	id_number = models.CharField(max_length=50, unique=True)
	# AbstractBaseUser provides `password` field; keep naming compatible with schema
	password_hash = models.TextField(db_column='password_hash', blank=True)
	profile_picture = models.BinaryField(null=True, blank=True)
	bio = models.TextField(blank=True, null=True)
	is_active = models.BooleanField(default=True)
	is_verified = models.BooleanField(default=False)
	failed_logins = models.IntegerField(default=0)
	locked = models.BooleanField(default=False)
	gamification_points = models.IntegerField(default=0)
	two_factor_enabled = models.BooleanField(default=False)
	created_at = models.DateTimeField(default=timezone.now)
	updated_at = models.DateTimeField(auto_now=True)
	deleted_at = models.DateTimeField(null=True, blank=True)
	is_online = models.BooleanField(default=False, help_text="User's online status")
	last_seen = models.DateTimeField(null=True, blank=True, help_text="Last time user was online")

	# Override groups and user_permissions to avoid reverse accessor clashes
	groups = models.ManyToManyField(
		'auth.Group',
		verbose_name='groups',
		blank=True,
		help_text='The groups this user belongs to.',
		related_name='custom_user_groups',
		related_query_name='custom_user',
	)
	user_permissions = models.ManyToManyField(
		'auth.Permission',
		verbose_name='user permissions',
		blank=True,
		help_text='Specific permissions for this user.',
		related_name='custom_user_permissions',
		related_query_name='custom_user',
	)

	# Type hint for reverse OneToOne relation
	admin_profile: Optional['AdminProfile']

	objects = UserManager()

	EMAIL_FIELD = 'email'
	USERNAME_FIELD = 'email'
	# include names so `createsuperuser` prompts for them and supervisor creation requires them
	# order matters: Django will prompt for REQUIRED_FIELDS in this order
	REQUIRED_FIELDS = ['first_name', 'last_name', 'phone', 'id_number']

	class Meta:
		db_table = 'users'

	def save(self, *args, **kwargs):
		# Keep password_hash in sync with password field if set
		if self.password:
			self.password_hash = self.password
		super().save(*args, **kwargs)

	@property
	def is_staff(self):
		# Only users with an admin profile flagged as super_admin can access admin
		try:
			return bool(self.admin_profile and self.admin_profile.super_admin)
		except Exception:
			return False

	def __str__(self):
		return f"{self.first_name} {self.last_name} <{self.email}>"


class Branch(models.Model):
	id = models.AutoField(primary_key=True, db_column='branch_id')
	branch_code = models.CharField(max_length=10, unique=True)
	branch_name = models.CharField(max_length=100)
	location = models.CharField(max_length=100, null=True, blank=True)
	is_active = models.BooleanField(default=True)
	created_at = models.DateTimeField(default=timezone.now)

	class Meta:
		db_table = 'branches'

	def __str__(self):
		return f"{self.branch_name} ({self.branch_code})"


class Role(models.Model):
	id = models.AutoField(primary_key=True, db_column='role_id')
	role_name = models.CharField(max_length=50, unique=True)
	description = models.TextField(null=True, blank=True)

	class Meta:
		db_table = 'roles'

	def __str__(self):
		return self.role_name


class AdminProfile(models.Model):
	id = models.AutoField(primary_key=True, db_column='admin_id')
	user = models.OneToOneField('User', on_delete=models.CASCADE, related_name='admin_profile')
	role = models.ForeignKey('Role', on_delete=models.SET_NULL, null=True, blank=True)
	branch = models.ForeignKey('Branch', on_delete=models.SET_NULL, null=True, blank=True)
	failed_logins = models.IntegerField(default=0)
	super_admin = models.BooleanField(default=False)
	locked = models.BooleanField(default=False)
	created_at = models.DateTimeField(default=timezone.now)

	class Meta:
		db_table = 'admins'

	def __str__(self):
		return f"Admin: {self.user.email} (super_admin={self.super_admin})"


@receiver(post_save, sender=AdminProfile)
def ensure_default_role(sender, instance, created, **kwargs):
	if created:
		# Ensure a default role exists
		if instance.role is None:
			role, _ = Role.objects.get_or_create(role_name='supervisor', defaults={'description': 'Default supervisor role'})
			instance.role = role
			instance.save()

		# Ensure admin users are marked verified
		try:
			user = instance.user
			if not user.is_verified:
				user.is_verified = True
				user.save(update_fields=['is_verified'])
		except Exception:
			# Be tolerant of any issues here — verification is best-effort
			pass


# -----------------------------
# New models for verification flow
# -----------------------------
class PendingRegistration(models.Model):
	pending_id = models.AutoField(primary_key=True)
	first_name = models.CharField(max_length=100)
	last_name = models.CharField(max_length=100)
	email = models.EmailField(max_length=150)
	phone = models.CharField(max_length=20)
	id_number = models.CharField(max_length=50)
	# We store the already-hashed password here (server-side hashing expected)
	password_hash = models.TextField()
	role = models.CharField(max_length=50, default='user')
	created_at = models.DateTimeField(default=timezone.now)
	expires_at = models.DateTimeField(null=True, blank=True)
	processed = models.BooleanField(default=False)
	processed_at = models.DateTimeField(null=True, blank=True)
	processing_user = models.ForeignKey('User', null=True, blank=True, on_delete=models.SET_NULL, related_name='processed_registrations')
	metadata = models.JSONField(null=True, blank=True)

	class Meta:
		db_table = 'pending_registrations'
		indexes = [
			models.Index(fields=['email']),
			models.Index(fields=['created_at']),
		]

	def __str__(self):
		return f"PendingRegistration {self.email} (id={self.pending_id})"

	def mark_processed(self, by_user=None):
		self.processed = True
		self.processing_user = by_user
		self.processed_at = timezone.now()
		self.save()

	def create_user_object(self):
		"""Create and persist a `User` from this pending registration.

		Notes:
		- This method assumes `password_hash` already stores a password in
		  Django's hashed-password format. It will set `User.password` directly
		  (so the hash isn't double-hashed). If your flow stores raw passwords
		  here instead, change to call `User.objects.create_user(..., password=raw)`.
		- On success this returns the created `User` instance.
		"""
		# do not use create_user because that will call set_password (re-hash)
		user = User(
			first_name=self.first_name,
			last_name=self.last_name,
			email=self.email,
			phone=self.phone,
			id_number=self.id_number,
		)
		# assign hashed password directly
		user.password = self.password_hash
		# persist using the default DB
		user.save()
		# mark pending as processed
		self.mark_processed(by_user=user)
		return user


class Device(models.Model):
	id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False, db_column='device_id')
	user = models.ForeignKey('User', on_delete=models.CASCADE, related_name='devices')
	device_hash = models.CharField(max_length=32, unique=True, editable=False, default='')  # MD5 hash for uniqueness
	session_key = models.CharField(max_length=40, null=True, blank=True)  # Django session key
	device_name = models.CharField(max_length=150, null=True, blank=True)
	device_type = models.CharField(max_length=50, null=True, blank=True)
	os = models.CharField(max_length=100, null=True, blank=True)
	os_version = models.CharField(max_length=50, null=True, blank=True)
	browser = models.CharField(max_length=100, null=True, blank=True)
	browser_version = models.CharField(max_length=50, null=True, blank=True)
	ip_address = models.GenericIPAddressField(null=True, blank=True)
	first_seen = models.DateTimeField(default=timezone.now)
	last_seen = models.DateTimeField(default=timezone.now)
	is_trusted = models.BooleanField(default=False)
	metadata = models.JSONField(null=True, blank=True)

	class Meta:
		db_table = 'devices'
		indexes = [
			models.Index(fields=['user']),
			models.Index(fields=['last_seen']),
			models.Index(fields=['device_hash']),
			models.Index(fields=['session_key']),
		]

	def __str__(self):
		return f"Device {self.id} for {self.user.email}"


class VerificationAttempt(models.Model):
	ATTEMPT_TYPES = [
		('email', 'Email'),
		('otp', 'OTP'),
	]

	verification_attempt_id = models.AutoField(primary_key=True)
	user = models.ForeignKey('User', null=True, blank=True, on_delete=models.CASCADE, related_name='verification_attempts')
	pending_registration = models.ForeignKey('PendingRegistration', null=True, blank=True, on_delete=models.CASCADE, related_name='attempts')
	attempt_type = models.CharField(max_length=20, choices=ATTEMPT_TYPES)
	identifier = models.CharField(max_length=255, null=True, blank=True)
	ip_address = models.GenericIPAddressField(null=True, blank=True)
	user_agent = models.TextField(null=True, blank=True)
	success = models.BooleanField(default=False)
	attempt_at = models.DateTimeField(default=timezone.now)
	details = models.JSONField(null=True, blank=True)
	failure_reason = models.TextField(null=True, blank=True)

	class Meta:
		db_table = 'verification_attempts'
		indexes = [models.Index(fields=['attempt_at']), models.Index(fields=['identifier'])]

	def __str__(self):
		who = self.user.email if self.user else (self.pending_registration.email if self.pending_registration else 'unknown')
		return f"VerificationAttempt {self.attempt_type} for {who} at {self.attempt_at} (success={self.success})"


class EmailVerification(models.Model):
	TOKEN_TYPES = [
		('email_verification', 'Email Verification'),
		('email_change', 'Email Change'),
		('password_reset', 'Password Reset'),
		('two_factor', 'Two Factor'),
	]

	id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
	token = models.CharField(max_length=128, unique=True)
	verification_code = models.CharField(max_length=6, null=True, blank=True)  # 6-digit code
	token_type = models.CharField(max_length=50, choices=TOKEN_TYPES, default='email_verification')
	user = models.ForeignKey('User', null=True, blank=True, on_delete=models.CASCADE, related_name='email_verifications')
	pending_registration = models.ForeignKey('PendingRegistration', null=True, blank=True, on_delete=models.CASCADE, related_name='email_verifications')
	created_at = models.DateTimeField(default=timezone.now)
	expires_at = models.DateTimeField(null=True, blank=True)
	used = models.BooleanField(default=False)
	used_at = models.DateTimeField(null=True, blank=True)
	attempts = models.IntegerField(default=0)
	metadata = models.JSONField(null=True, blank=True)

	class Meta:
		db_table = 'email_verification'
		indexes = [models.Index(fields=['token']), models.Index(fields=['created_at'])]

	def __str__(self):
		target = self.user.email if self.user else (self.pending_registration.email if self.pending_registration else 'unknown')
		return f"EmailVerification token={self.token} for {target} (used={self.used})"

	def mark_used(self, by_user=None):
		self.used = True
		self.used_at = timezone.now()
		if by_user:
			# link to a user if provided
			self.user = by_user
		self.save()


class AuditLog(models.Model):
	SEVERITY = [
		('low', 'Low'),
		('medium', 'Medium'),
		('high', 'High'),
		('critical', 'Critical'),
	]

	audit_id = models.AutoField(primary_key=True)
	actor = models.ForeignKey('User', null=True, blank=True, on_delete=models.SET_NULL, related_name='audit_actions')
	target_user = models.ForeignKey('User', null=True, blank=True, on_delete=models.SET_NULL, related_name='audit_targets')
	action = models.CharField(max_length=150)
	severity = models.CharField(max_length=20, choices=SEVERITY, default='low')
	ip_address = models.GenericIPAddressField(null=True, blank=True)
	user_agent = models.TextField(null=True, blank=True)
	created_at = models.DateTimeField(default=timezone.now)
	metadata = models.JSONField(null=True, blank=True)

	class Meta:
		db_table = 'audit_logs'
		indexes = [models.Index(fields=['created_at']), models.Index(fields=['actor'])]

	def __str__(self):
		who = self.actor.email if self.actor else 'system'
		return f"AuditLog {self.action} by {who} at {self.created_at}"


class UserDocument(models.Model):
	DOCUMENT_TYPES = [
		('national_id', 'National ID'),
		('passport', 'Passport'),
		('drivers_license', 'Driver\'s License'),
		('proof_of_income', 'Proof of Income'),
		('bank_statement', 'Bank Statement'),
		('utility_bill', 'Utility Bill'),
		('other', 'Other'),
	]

	STATUS_CHOICES = [
		('pending', 'Pending Review'),
		('approved', 'Approved'),
		('rejected', 'Rejected'),
	]

	id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
	user = models.ForeignKey('User', on_delete=models.CASCADE, related_name='documents')
	document_type = models.CharField(max_length=50, choices=DOCUMENT_TYPES)
	document_name = models.CharField(max_length=255)
	# Store file content in database
	file_data = models.BinaryField(null=True, blank=True)  # Binary file content
	file_name = models.CharField(max_length=255, null=True, blank=True)  # Original filename
	file_size = models.PositiveIntegerField(null=True, blank=True)  # File size in bytes
	content_type = models.CharField(max_length=100, null=True, blank=True)  # MIME type
	status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending')
	uploaded_at = models.DateTimeField(default=timezone.now)
	reviewed_at = models.DateTimeField(null=True, blank=True)
	reviewed_by = models.ForeignKey('User', null=True, blank=True, on_delete=models.SET_NULL, related_name='reviewed_documents')
	rejection_reason = models.TextField(null=True, blank=True)
	is_active = models.BooleanField(default=True)
	metadata = models.JSONField(null=True, blank=True)

	class Meta:
		db_table = 'user_documents'
		indexes = [
			models.Index(fields=['user', 'document_type']),
			models.Index(fields=['status']),
			models.Index(fields=['uploaded_at']),
		]
		ordering = ['-uploaded_at']

	def __str__(self):
		return f"{self.document_type} - {self.user.email} ({self.status})"

	def approve(self, reviewer):
		old_status = self.status
		self.status = 'approved'
		self.reviewed_at = timezone.now()
		self.reviewed_by = reviewer
		self.save()
		
		# Log document approval
		try:
			from logs.utils import log_document_activity, log_admin_activity
			from logs.models import DocumentAudit
			
			DocumentAudit.objects.create(
				document=self,
				action='approved',
				previous_status=old_status,
				new_status='approved',
				performed_by=reviewer,
				details=f"Document approved by {reviewer.email}"
			)
			
			log_document_activity(
				document=self,
				action="approved",
				user=reviewer,
				description=f"Document approved: {self.document_type} for {self.user.email}",
				metadata={
					'previous_status': old_status,
					'reviewer_email': reviewer.email,
					'document_type': self.document_type
				}
			)
			
			log_admin_activity(
				admin_user=reviewer,
				action="document_approved",
				performed_by=reviewer,
				description=f"Admin approved {self.document_type} document for {self.user.email}",
				metadata={
					'document_id': str(self.pk),
					'document_type': self.document_type,
					'user_email': self.user.email
				}
			)
		except Exception as e:
			# Don't fail the operation if logging fails
			print(f"Failed to log document approval: {e}")

	def reject(self, reviewer, reason):
		old_status = self.status
		self.status = 'rejected'
		self.reviewed_at = timezone.now()
		self.reviewed_by = reviewer
		self.rejection_reason = reason
		self.save()
		
		# Log document rejection
		try:
			from logs.utils import log_document_activity, log_admin_activity
			from logs.models import DocumentAudit
			
			DocumentAudit.objects.create(
				document=self,
				action='rejected',
				previous_status=old_status,
				new_status='rejected',
				performed_by=reviewer,
				rejection_reason=reason,
				details=f"Document rejected by {reviewer.email}: {reason}"
			)
			
			log_document_activity(
				document=self,
				action="rejected",
				user=reviewer,
				description=f"Document rejected: {self.document_type} for {self.user.email}",
				metadata={
					'previous_status': old_status,
					'reviewer_email': reviewer.email,
					'rejection_reason': reason,
					'document_type': self.document_type
				}
			)
			
			log_admin_activity(
				admin_user=reviewer,
				action="document_rejected",
				performed_by=reviewer,
				description=f"Admin rejected {self.document_type} document for {self.user.email}",
				metadata={
					'document_id': str(self.pk),
					'document_type': self.document_type,
					'user_email': self.user.email,
					'rejection_reason': reason
				}
			)
		except Exception as e:
			# Don't fail the operation if logging fails
			print(f"Failed to log document rejection: {e}")


class ContactForm(models.Model):
    name = models.CharField(max_length=100)
    email = models.EmailField()
    subject = models.CharField(max_length=200)
    message = models.TextField()
    submitted_at = models.DateTimeField(auto_now_add=True)
    is_read = models.BooleanField(default=False)

    class Meta:
        verbose_name = 'Contact Form Submission'
        verbose_name_plural = 'Contact Form Submissions'
        ordering = ['-submitted_at']

    def __str__(self):
        return f"{self.name} - {self.subject}"


class NewsletterSubscription(models.Model):
    email = models.EmailField(unique=True)
    subscribed_at = models.DateTimeField(auto_now_add=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        verbose_name = 'Newsletter Subscription'
        verbose_name_plural = 'Newsletter Subscriptions'
        ordering = ['-subscribed_at']

    def __str__(self):
        return self.email

