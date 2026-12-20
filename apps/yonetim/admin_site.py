"""Django admin asks for the authenticator code too, and lets no one in without."""

from allauth.mfa.base.forms import AuthenticateForm
from django import forms
from django.contrib import admin
from django.contrib.admin.forms import AdminAuthenticationForm
from django.core.exceptions import ValidationError

from .guard import is_yonetici
from .guard import totp_of


class CodeAuthenticationForm(AdminAuthenticationForm):
    code = forms.CharField(
        label="Authenticator code",
        widget=forms.TextInput(
            attrs={"autocomplete": "one-time-code", "inputmode": "numeric"},
        ),
    )

    def clean(self):
        # One message for everything, so that it does not say the password was right.
        refused = ValidationError("Wrong name, password or code.")
        try:
            data = super().clean()
        except ValidationError:
            raise refused from None
        user = self.get_user()
        if user is None or totp_of(user) is None:
            raise refused
        # allauth's: the same attempt limit and single use as on the site.
        code = AuthenticateForm(user=user, data={"code": data.get("code", "")})
        if not code.is_valid():
            raise refused
        # Recorded once logged in (apps.yonetim.signals).
        self.request.authenticator = code.authenticator
        return data


class AdminSite(admin.AdminSite):
    login_form = CodeAuthenticationForm
    login_template = "admin/login_code.html"

    def has_permission(self, request) -> bool:
        return super().has_permission(request) and is_yonetici(
            request.user,
            request.session,
        )
