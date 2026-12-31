from django.contrib.auth import password_validation
from django.core.exceptions import ValidationError as DjangoValidationError
from django.utils.http import urlsafe_base64_decode
from rest_framework import serializers
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer

from .tokens import account_activation_token, password_reset_token
from .models import User


class RegisterSerializer(serializers.ModelSerializer):
    email = serializers.EmailField(max_length=255)  # matches the model (255)
    password = serializers.CharField(
        write_only=True, max_length=128, style={"input_type": "password"}
    )

    class Meta:
        model = User
        fields = ["email", "password", "first_name", "last_name"]
        extra_kwargs = {
            "first_name": {"required": True, "allow_blank": False},
            "last_name": {"required": True, "allow_blank": False},
        }

    def validate_email(self, value: str) -> str:
        value = value.lower()
        if User.objects.filter(email__iexact=value).exists():
            raise serializers.ValidationError("A user with that email already exists.")
        return value

    def validate(self, attrs):
        # Unsaved User instance: gives UserAttributeSimilarityValidator
        # something to compare the password against.
        candidate = User(
            email=attrs.get("email", ""),
            first_name=attrs.get("first_name", ""),
            last_name=attrs.get("last_name", ""),
        )
        try:
            password_validation.validate_password(attrs["password"], user=candidate)
        except DjangoValidationError as exc:
            raise serializers.ValidationError({"password": list(exc.messages)})
        return attrs

    def create(self, validated_data):
        password = validated_data.pop("password")
        return User.objects.create_user(
            password=password,
            is_active=False,
            **validated_data,
        )


class ActivateSerializer(serializers.Serializer):
    uid = serializers.CharField()
    token = serializers.CharField()

    def validate(self, attrs):
        # One generic error for every failure, so nothing leaks.
        invalid = serializers.ValidationError(
            {"detail": "Activation link is invalid or has expired."}
        )
        try:
            pk = urlsafe_base64_decode(attrs["uid"]).decode()
            user = User.objects.filter(pk=pk).first()
        except (ValueError, TypeError, OverflowError, DjangoValidationError):
            raise invalid

        if user is None or not account_activation_token.check_token(
            user, attrs["token"]
        ):
            raise invalid

        attrs["user"] = user
        return attrs


class LoginSerializer(TokenObtainPairSerializer):
    """Normalize the email, then let SimpleJWT authenticate and issue tokens."""

    def validate(self, attrs):
        key = self.username_field  # "email" for our user model
        attrs = {**attrs, key: attrs[key].strip().lower()}
        return super().validate(attrs)


class LogoutSerializer(serializers.Serializer):
    refresh = serializers.CharField()


class UserSerializer(serializers.ModelSerializer):
    """
    Serializer for the user model , for retrieving user information.
    """

    class Meta:
        model = User
        fields = ["id", "email", "first_name", "last_name", "phone", "date_joined"]
        read_only_fields = fields



class ProfileUpdateSerializer(serializers.ModelSerializer):
    """Input for PATCH /me/: first name, last name and phone only."""

    class Meta:
        model = User
        fields = ["first_name", "last_name", "phone"]
        extra_kwargs = {
            "first_name": {"allow_blank": False},
            "last_name": {"allow_blank": False},
        }

    def update(self, instance, validated_data):
        # Save ONLY the changed fields. A full save() would write back the
        # password hash loaded at the start of the request (a lost update).
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        instance.save(update_fields=list(validated_data))
        return instance


#  Password reset part 

class PasswordResetRequestSerializer(serializers.Serializer):
    """
    Accepts the email of the account requesting a password reset.

    Deliberately does NOT check whether the email belongs to a real user:
    that would leak which emails are registered (user enumeration). The
    view always answers with the same generic message instead.
    """

    email = serializers.EmailField(max_length=255)

    def validate_email(self, value: str) -> str:
        return value.strip().lower()


class PasswordResetConfirmSerializer(serializers.Serializer):
    """
    Validates the reset link (uid + token) and the new password.

    Mirrors ActivateSerializer: any bad uid/token collapses into one
    generic error, so we never reveal whether a user or token exists.
    """

    uid = serializers.CharField()
    token = serializers.CharField()
    new_password = serializers.CharField(
        write_only=True,
        max_length=128,
        style={"input_type": "password"},
    )

    def validate(self, attrs):
        invalid = serializers.ValidationError(
            {"detail": "Reset link is invalid or has expired."}
        )
        try:
            pk = urlsafe_base64_decode(attrs["uid"]).decode()
            user = User.objects.filter(pk=pk, is_active=True).first()
        except (ValueError, TypeError, OverflowError, DjangoValidationError):
            raise invalid

        if user is None or not password_reset_token.check_token(
            user, attrs["token"]
        ):
            raise invalid

        # Same password rules the registration flow enforces.
        try:
            password_validation.validate_password(attrs["new_password"], user=user)
        except DjangoValidationError as exc:
            raise serializers.ValidationError({"new_password": list(exc.messages)})

        attrs["user"] = user
        return attrs


class ChangePasswordSerializer(serializers.Serializer):
    """Input for changing the password of the logged-in user."""

    old_password = serializers.CharField(write_only=True, max_length=128)
    new_password = serializers.CharField(write_only=True, max_length=128)
    confirm_password = serializers.CharField(write_only=True, max_length=128)

    def validate_old_password(self, value):
        if not self.context["request"].user.check_password(value):
            raise serializers.ValidationError("Wrong password.")
        return value

    def validate(self, attrs):
        if attrs["new_password"] != attrs["confirm_password"]:
            raise serializers.ValidationError(
                {"confirm_password": "Passwords do not match."}
            )
        try:
            password_validation.validate_password(
                attrs["new_password"], user=self.context["request"].user
            )
        except DjangoValidationError as exc:
            raise serializers.ValidationError({"new_password": list(exc.messages)})
        return attrs
        