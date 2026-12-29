from django.conf import settings
from django.core.mail import send_mail

from .invitations import INVITATION_LIFETIME


def send_invitation_email(invitation, raw_token):
    """
    Email the invitee a link containing the RAW token (the only time it
    exists outside this request). Never log the token.

    The token is in the URL FRAGMENT (#token=...), not the query string:
    browsers never send the fragment to a server, so it stays out of access
    logs, proxies and Referer headers. The frontend reads it and POSTs it to
    /api/invitations/accept/.
    """
    link = f"{settings.FRONTEND_INVITATION_URL}#token={raw_token}"
    # A newline inside a mail header raises BadHeaderError, and the
    # organization name is user-supplied, so collapse all whitespace.
    organization_name = " ".join(invitation.organization.name.split())
    days = INVITATION_LIFETIME.days

    send_mail(
        subject=f"You have been invited to join {organization_name}",
        message=(
            f"You have been invited to join {organization_name} "
            f"as {invitation.role}.\n\n"
            f"Open this link to accept (it expires in {days} days):\n"
            f"{link}\n\n"
            "You need to be logged in with this email address. "
            "If you did not expect this invitation, you can ignore this email."
        ),
        from_email=None,  # DEFAULT_FROM_EMAIL
        recipient_list=[invitation.email],
        fail_silently=False,
    )
