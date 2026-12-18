from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password


class SignupForm(forms.Form):
    """allauth's base class for its sign-up input.

    The headless input validates the password without the e-mail address, so the
    similarity check happens here.
    """

    def clean(self):
        data = super().clean() or {}
        email, password = data.get("email"), data.get("password")
        if email and password:
            try:
                validate_password(password, get_user_model()(email=email))
            except forms.ValidationError as error:
                self.add_error("password", error)
        return data

    def signup(self, request, user) -> None:
        pass
