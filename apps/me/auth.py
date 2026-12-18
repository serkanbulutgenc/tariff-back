from allauth.headless.contrib.ninja.security import XSessionTokenAuth


class XSessionToken(XSessionTokenAuth):
    """allauth's class does not tell the schema which header carries the token."""

    openapi_in = "header"
    openapi_name = "X-Session-Token"
