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
    UserSerializer,
)
from .models import User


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
    throttle_scope = ("logout",)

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
            send_password_reset_email(user)

        return Response(
            {
                "detail": (
                    "If an account with that email exists, "
                    "a password reset link has been sent."
                )
            }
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

        user.set_password(serializer.validated_data["new_password"])
        user.save(update_fields=["password"])

        # Kill every refresh token issued before the reset, so a stolen
        # token can't keep the account open. Access tokens live <= 10 min.
        for outstanding in OutstandingToken.objects.filter(user=user):
            BlacklistedToken.objects.get_or_create(token=outstanding)

        return Response({"detail": "Password has been reset."})