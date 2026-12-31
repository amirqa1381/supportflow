import logging

from django.db import IntegrityError, transaction
from rest_framework import serializers
from rest_framework.generics import CreateAPIView, GenericAPIView, RetrieveUpdateAPIView
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework import status
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.token_blacklist.models import (
    BlacklistedToken,
    OutstandingToken,
)
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

from .emails import send_activation_email, send_password_reset_email
from .models import User
from .serializers import (
    ActivateSerializer,
    RegisterSerializer,
    LoginSerializer,
    LogoutSerializer,
    PasswordResetConfirmSerializer,
    PasswordResetRequestSerializer,
    ProfileUpdateSerializer,
    UserSerializer,
    ChangePasswordSerializer,
)

logger = logging.getLogger(__name__)


class RegisterView(CreateAPIView):
    serializer_class = RegisterSerializer
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_scope = "register"

    def perform_create(self, serializer):
        try:
            with transaction.atomic():
                user = serializer.save()
        except IntegrityError:
            raise serializers.ValidationError(
                {"email": ["A user with this email already exists."]}
            )
        # Only runs if the transaction really committed.
        transaction.on_commit(lambda: send_activation_email(user))


class ActivateAccountView(GenericAPIView):
    serializer_class = ActivateSerializer
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_scope = "activate"


    def post(self, request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.validated_data["user"]
        user.is_active = True
        user.save(update_fields=["is_active"])
        return Response({"detail": "Account activated."})



class LoginView(TokenObtainPairView):
    serializer_class = LoginSerializer
    throttle_scope = "login"


class RefreshView(TokenRefreshView):
    throttle_scope = "refresh"


class LogoutView(GenericAPIView):
    serializer_class = LogoutSerializer
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_scope = "logout"

    def post(self, request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            RefreshToken(serializer.validated_data["refresh"]).blacklist()
        except TokenError:
            return Response(
                {"detail": "Invalid or expired token."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(status=status.HTTP_204_NO_CONTENT)


class MeView(RetrieveUpdateAPIView):
    """
    GET   /api/auth/me/  my profile
    PATCH /api/auth/me/  edit first name, last name and phone
    """

    permission_classes = [IsAuthenticated]
    http_method_names = ["get", "head", "patch", "options"]  # no PUT

    def get_object(self):
        return self.request.user

    def get_serializer_class(self):
        if self.request.method == "PATCH":
            return ProfileUpdateSerializer
        return UserSerializer

    def update(self, request, *args, **kwargs):
        instance = self.get_object()
        serializer = self.get_serializer(instance, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        self.perform_update(serializer)
        # Answer with the same shape as GET.
        return Response(
            UserSerializer(instance, context=self.get_serializer_context()).data
        )


class PasswordResetRequestView(GenericAPIView):
    """
    POST /api/auth/password-reset/

    Start the password reset flow. Accepts an email address and, if an
    active account matches, emails a reset link. Always returns the same
    response so it cannot be used to discover registered emails.

    Public (no auth) because the user is locked out and has no token.
    """

    serializer_class = PasswordResetRequestSerializer
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_scope = "password_reset"  # 3/hour
    
    def post(self, request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        email = serializer.validated_data["email"]

        user = User.objects.filter(email__iexact=email, is_active=True).first()
        if user is not None:
            try:
                send_password_reset_email(user)
            except Exception:
                # A 500 only for real accounts would reveal that they exist.
                logger.exception("Password reset email failed for user %s", user.pk)

        return Response(
            {
                "detail": (
                    "If an account with that email exists, "
                    "a password reset link has been sent."
                )
            }
        )


def revoke_refresh_tokens(user):
    tokens = OutstandingToken.objects.filter(
        user=user, blacklistedtoken__isnull=True
    )

    BlacklistedToken.objects.bulk_create(
        [BlacklistedToken(token=token) for token in tokens],
        ignore_conflicts=True,
    )

class PasswordResetConfirmView(GenericAPIView):
    """
    POST /api/auth/password-reset/confirm/

    Finish the password reset: verify the uid+token from the email link
    and store the new password. Public, since the user is still locked out.
    """

    serializer_class = PasswordResetConfirmSerializer
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_scope = "password_reset_confirm"  # 10/hour

    def post(self, request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.validated_data["user"]

        # All or nothing: never a new password with old tokens still alive.
        with transaction.atomic():
            user.set_password(serializer.validated_data["new_password"])
            user.save(update_fields=["password"])

            # Kill every refresh token. Access tokens live <= 10 min.
            revoke_refresh_tokens(user=user)

        return Response({"detail": "Password has been reset."})


class ChangePasswordView(GenericAPIView):
    """
    View class for changing the password , but here user has logged in 
    and we get the current password from it
    """

    permission_classes = [IsAuthenticated]
    serializer_class = ChangePasswordSerializer
    throttle_scope = "password_change"

    def post(self, request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = request.user
        with transaction.atomic():
            user.set_password(serializer.validated_data["new_password"])
            user.save(update_fields=["password"])

            revoke_refresh_tokens(user=user)
        return Response(status=status.HTTP_204_NO_CONTENT)