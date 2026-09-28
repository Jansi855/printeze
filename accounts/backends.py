from django.contrib.auth.backends import ModelBackend
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db.models import Q

from .identifiers import normalize_mobile_number


class EmailOrUsernameBackend(ModelBackend):
    def authenticate(self, request, username=None, password=None, **kwargs):
        User = get_user_model()
        identifier = (username or kwargs.get(User.USERNAME_FIELD) or "").strip()
        if not identifier or password is None:
            return None
        user_ids = set(
            User._default_manager.filter(
                Q(username__iexact=identifier) | Q(email__iexact=identifier)
            ).values_list("pk", flat=True)[:2]
        )
        try:
            mobile = normalize_mobile_number(identifier)
        except ValidationError:
            mobile = None
        if mobile:
            from business.models import BusinessProfile

            user_ids.update(
                BusinessProfile.objects.filter(mobile_number=mobile)
                .values_list("user_id", flat=True)[:2]
            )
        if len(user_ids) != 1:
            User().set_password(password)
            return None
        user = User._default_manager.get(pk=user_ids.pop())
        return user if user.check_password(password) and self.user_can_authenticate(user) else None
