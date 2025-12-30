from django import forms
from django.contrib.auth import password_validation
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _
from phonenumber_field.formfields import PhoneNumberField, SplitPhoneNumberField
from phonenumber_field.widgets import PhoneNumberPrefixWidget
from django_countries.fields import CountryField
from django_countries.widgets import CountrySelectWidget
from .models import User
import re


class SignupStep1Form(forms.Form):
    """Form for step 1: Personal Information"""
    first_name = forms.CharField(
        max_length=100,
        widget=forms.TextInput(attrs={
            'class': 'form-control',
            'placeholder': 'Enter your first name'
        })
    )
    last_name = forms.CharField(
        max_length=100,
        widget=forms.TextInput(attrs={
            'class': 'form-control',
            'placeholder': 'Enter your last name'
        })
    )
    email = forms.EmailField(
        widget=forms.EmailInput(attrs={
            'class': 'form-control',
            'placeholder': 'Enter your email address'
        })
    )

    def clean_email(self):
        email = self.cleaned_data.get('email')
        if User.objects.filter(email=email).exists():
            raise ValidationError("This email address is already registered.")
        return email


class CustomSplitPhoneNumberField(SplitPhoneNumberField):
    def prefix_field(self):
        field = super().prefix_field()
        field.widget.attrs.update({'class': 'form-control'})
        field.widget.empty_label = None
        field.initial = 'MW'
        return field

    def number_field(self):
        field = super().number_field()
        field.widget.attrs.update({
            'class': 'form-control',
            'placeholder': 'Enter your phone number'
        })
        return field


class SignupStep2Form(forms.Form):
    """Form for step 2: Contact & ID"""
    phone = CustomSplitPhoneNumberField()
    national_id = forms.CharField(
        max_length=50,
        widget=forms.TextInput(attrs={
            'class': 'form-control',
            'placeholder': 'Enter your national ID'
        })
    )

    def clean_phone(self):
        phone = self.cleaned_data.get('phone')
        if phone:
            # PhoneNumberField already validates format, just check for duplicates
            phone_str = str(phone)
            if User.objects.filter(phone=phone_str).exists():
                raise ValidationError("This phone number is already registered.")
            return phone
        return phone

    def clean_national_id(self):
        national_id = self.cleaned_data.get('national_id')
        if User.objects.filter(id_number=national_id).exists():
            raise ValidationError("This national ID is already registered.")
        return national_id


class SignupStep3Form(forms.Form):
    """Form for step 3: Security"""
    password = forms.CharField(
        widget=forms.PasswordInput(attrs={
            'class': 'form-control',
            'placeholder': 'Enter your password'
        })
    )
    confirm_password = forms.CharField(
        widget=forms.PasswordInput(attrs={
            'class': 'form-control',
            'placeholder': 'Confirm your password'
        })
    )
    terms = forms.BooleanField(
        required=True,
        widget=forms.CheckboxInput(attrs={
            'class': 'form-check-input'
        })
    )

    def clean_password(self):
        password = self.cleaned_data['password']
        if len(password) < 8:
            raise ValidationError("Password must be at least 8 characters long.")
        
        # Check password strength
        strength = 0
        if re.search(r'[a-z]', password): strength += 1
        if re.search(r'[A-Z]', password): strength += 1
        if re.search(r'[0-9]', password): strength += 1
        if re.search(r'[^A-Za-z0-9]', password): strength += 1
        
        if strength < 3:
            raise ValidationError("Password must contain at least 3 of: lowercase letter, uppercase letter, number, special character.")
        
        password_validation.validate_password(password)
        return password

    def clean_confirm_password(self):
        password = self.cleaned_data['password']
        confirm_password = self.cleaned_data['confirm_password']
        if password and confirm_password and password != confirm_password:
            raise ValidationError("Passwords do not match.")
        return confirm_password

    def clean_terms(self):
        terms = self.cleaned_data.get('terms')
        if not terms:
            raise ValidationError("You must accept the terms and conditions.")
        return terms