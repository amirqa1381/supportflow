from django.urls import path, include

urlpatterns = [
    path("<str:org_id>/tickets/", include("apps.tickets.urls")),
]
