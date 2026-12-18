"""Where the project's password reset differs from allauth's."""

from allauth.headless.account.inputs import ResetPasswordInput
from allauth.headless.account.views import ResetPasswordView


class CodeFirstResetPasswordInput(ResetPasswordInput):
    def clean(self):
        # allauth judges the new password only when the address has a Hesap, so
        # before the right code its errors would say whether it does.
        if "key" in self.errors:
            return self.cleaned_data
        return super().clean()


class CodeFirstResetPasswordView(ResetPasswordView):
    input_class = CodeFirstResetPasswordInput


# POST only: allauth's GET counts a wrong code only against a real Hesap, which
# again says whether there is one. The site does not use it.
reset_password = CodeFirstResetPasswordView.as_api_view(
    client="app",
    http_method_names=["post"],
)
