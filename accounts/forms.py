from django import forms
from django.contrib.auth.forms import AuthenticationForm


class AccountAuthenticationForm(AuthenticationForm):
    username = forms.CharField(label="Email or username", widget=forms.TextInput(attrs={"autofocus": True, "autocomplete": "username", "placeholder": "Email or username"}))
    password = forms.CharField(strip=False, widget=forms.PasswordInput(attrs={"autocomplete": "current-password", "placeholder": "Password"}))
