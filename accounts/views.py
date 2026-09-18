from django.contrib.auth.views import LoginView, LogoutView

from .forms import StaffAuthenticationForm


class StaffLoginView(LoginView):
    template_name = "registration/login.html"
    authentication_form = StaffAuthenticationForm
    redirect_authenticated_user = True


class StaffLogoutView(LogoutView):
    pass
