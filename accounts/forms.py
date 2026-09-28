from django import forms
from django.contrib.auth.forms import AuthenticationForm


class AccountAuthenticationForm(AuthenticationForm):
    error_messages = {"invalid_login": "Invalid login credentials.", "inactive": "Invalid login credentials."}
    username = forms.CharField(label="Email, username or mobile number", widget=forms.TextInput(attrs={"autofocus": True, "autocomplete": "username", "placeholder": "Email, username or mobile number"}))
    password = forms.CharField(strip=False, widget=forms.PasswordInput(attrs={"autocomplete": "current-password", "placeholder": "Password"}))
