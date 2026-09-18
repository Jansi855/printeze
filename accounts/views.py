from django.contrib.auth.views import LoginView, LogoutView, PasswordResetView
from django.shortcuts import render
from django.urls import reverse

from core.throttling import request_allowed
from .forms import AccountAuthenticationForm


class LoginThrottleMixin:
    throttle_scope = "login"

    def dispatch(self, request, *args, **kwargs):
        if request.method == "POST" and not request_allowed(request, self.throttle_scope, limit=20, window_seconds=600):
            form = self.get_form_class()(request=request, data=request.POST)
            form.add_error(None, "Too many sign-in attempts. Please wait and try again.")
            return render(request, self.template_name, {"form": form}, status=429)
        return super().dispatch(request, *args, **kwargs)


class AccountLoginView(LoginThrottleMixin, LoginView):
    throttle_scope = "account-login"
    template_name = "registration/login.html"
    authentication_form = AccountAuthenticationForm
    redirect_authenticated_user = True

    def get_success_url(self):
        if self.request.user.is_superuser:
            return reverse("platform:dashboard")
        return reverse("business:dashboard")

    def form_valid(self, form):
        response = super().form_valid(form)
        shop = getattr(self.request.user, "owned_shop", None)
        if shop:
            from business.services import audit
            audit("SHOPKEEPER_LOGGED_IN", actor=self.request.user, shop=shop)
        return response


# Keep the old URL as an alias to the same authentication flow.
class StaffLoginView(AccountLoginView):
    pass


class StaffLogoutView(LogoutView):
    pass


class ThrottledPasswordResetView(PasswordResetView):
    def dispatch(self, request, *args, **kwargs):
        if request.method == "POST" and not request_allowed(request, "password-reset", limit=8, window_seconds=3600):
            form = self.get_form_class()(request.POST)
            form.add_error(None, "Too many reset requests. Please wait and try again.")
            return render(request, self.template_name, {"form": form}, status=429)
        return super().dispatch(request, *args, **kwargs)
