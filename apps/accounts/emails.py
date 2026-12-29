from django.conf import settings
from django.core.mail import send_mail
from django.utils.http import urlsafe_base64_encode

from .tokens import account_activation_token, password_reset_token


def send_activation_email(user) -> None:
    uid = urlsafe_base64_encode(str(user.pk).encode())
    token = account_activation_token.make_token(user)
    link = f"{settings.FRONTEND_ACTIVATION_URL}?uid={uid}&token={token}"

    send_mail(
        subject="Activate your SupportFlow account",
        message=f"Open this link to activate your account: {link}",
        from_email=None,  # uses DEFAULT_FROM_EMAIL
        recipient_list=[user.email],
        fail_silently=False,
    )



def send_password_reset_email(user) -> None:
    uid = urlsafe_base64_encode(str(user.pk).encode())
    token = password_reset_token.make_token(user)
    link = f"{settings.FRONTEND_PASSWORD_RESET_URL}?uid={uid}&token={token}"

    send_mail(
        subject="Reset your SupportFlow password",
        message=f"Open this link to reset your password: {link}",
        from_email=None,  # uses DEFAULT_FROM_EMAIL
        recipient_list=[user.email],
        fail_silently=False,
    )