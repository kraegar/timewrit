import logging
import os

from django.contrib import auth
from django.contrib.auth.models import User
from django.http import HttpResponseForbidden

logger = logging.getLogger(__name__)

IAP_CERTS_URL = "https://www.gstatic.com/iap/verify/public_key"


class IAPMiddleware:
    """
    Middleware for Google Cloud Identity-Aware Proxy (IAP).
    Cryptographically verifies the IAP JWT assertion header
    (X-Goog-IAP-JWT-Assertion) before logging in the corresponding Django user.
    Blocks access if the JWT is missing/invalid or if the user is not
    pre-provisioned in the database.
    """
    def __init__(self, get_response):
        self.get_response = get_response

    def _verify_iap_jwt(self, iap_jwt, expected_audience):
        from google.auth.transport import requests as google_requests
        from google.oauth2 import id_token

        decoded_jwt = id_token.verify_token(
            iap_jwt,
            google_requests.Request(),
            audience=expected_audience,
            certs_url=IAP_CERTS_URL,
        )
        return decoded_jwt

    def __call__(self, request):
        # Only process IAP if the flag is enabled
        if os.getenv('USE_IAP', 'False') != 'True':
            return self.get_response(request)

        iap_jwt = request.META.get('HTTP_X_GOOG_IAP_JWT_ASSERTION')
        expected_audience = os.getenv('IAP_AUDIENCE')

        if not expected_audience:
            logger.error("USE_IAP is enabled but IAP_AUDIENCE is not configured.")
            return HttpResponseForbidden("IAP authentication is misconfigured.")

        if not iap_jwt:
            return HttpResponseForbidden("Access Denied: Missing IAP JWT assertion.")

        try:
            decoded_jwt = self._verify_iap_jwt(iap_jwt, expected_audience)
        except Exception as exc:
            logger.warning("IAP JWT verification failed: %s", exc)
            return HttpResponseForbidden("Access Denied: Invalid IAP JWT assertion.")

        email = decoded_jwt.get('email')
        if not email:
            return HttpResponseForbidden("Access Denied: IAP token missing email claim.")

        try:
            user = User.objects.get(email=email)
            if not request.user.is_authenticated or request.user.email != email:
                auth.login(request, user, backend='django.contrib.auth.backends.ModelBackend')
        except User.DoesNotExist:
            # Strict security: No auto-creation.
            return HttpResponseForbidden(
                f"Access Denied: Your account ({email}) is not authorized. "
                "Please contact an administrator to have your account pre-provisioned."
            )

        return self.get_response(request)
