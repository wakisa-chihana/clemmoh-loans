from django.db import models
from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.contrib.auth.models import PermissionsMixin
from django.utils import timezone
from django.db.models.signals import post_save
from django.dispatch import receiver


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
	is_active = models.BooleanField(default=True)
	is_verified = models.BooleanField(default=False)
	failed_logins = models.IntegerField(default=0)
	locked = models.BooleanField(default=False)
	gamification_points = models.IntegerField(default=0)
	created_at = models.DateTimeField(default=timezone.now)
	updated_at = models.DateTimeField(auto_now=True)
	deleted_at = models.DateTimeField(null=True, blank=True)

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
	if created and instance.role is None:
		role, _ = Role.objects.get_or_create(role_name='supervisor', defaults={'description': 'Default supervisor role'})
		instance.role = role
		instance.save()

