from django.urls import path

from .views import InvitationAcceptView

# Mounted at api/invitations/ in config/urls.py.
urlpatterns = [
    path("accept/", InvitationAcceptView.as_view(), name="invitation-accept"),
]
