from django.urls import path

from . import views

app_name = "campus_issues"

urlpatterns = [
    path("", views.issue_list_view, name="list"),
    path("create/", views.issue_create_view, name="create"),
    path("<int:pk>/", views.issue_detail_view, name="detail"),
    path("<int:pk>/transition/", views.issue_transition_view, name="transition"),
    path("<int:pk>/reopen/", views.issue_reopen_view, name="reopen"),
]
