from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import (
    LoginView,
    LogoutView,
    PasswordChangeDoneView,
    PasswordChangeView,
    PasswordResetCompleteView,
    PasswordResetConfirmView,
    PasswordResetDoneView,
    PasswordResetView,
)
from django.core.paginator import Paginator
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse_lazy
from django.views.decorators.http import require_POST

from .forms import (
    EmailAuthenticationForm,
    ProfileForm,
    RegistrationForm,
    StyledPasswordChangeForm,
    StyledPasswordResetForm,
    StyledSetPasswordForm,
)
from .models import Notification, User
from .permissions import is_staff_role
from .services import mark_all_notifications_as_read, mark_notification_as_read
from .validators import is_safe_internal_link


def register_view(request):
    if request.user.is_authenticated:
        return redirect("accounts:profile")

    if request.method == "POST":
        form = RegistrationForm(request.POST)
        if form.is_valid():
            user = form.save()
            login(request, user)
            messages.success(request, "Votre compte étudiant a été créé avec succès.")
            return redirect("accounts:profile")
    else:
        form = RegistrationForm()

    return render(request, "accounts/register.html", {"form": form})


class EmailLoginView(LoginView):
    template_name = "accounts/login.html"
    authentication_form = EmailAuthenticationForm
    redirect_authenticated_user = True


class AccountLogoutView(LogoutView):
    next_page = "home"


class AccountPasswordChangeView(PasswordChangeView):
    template_name = "accounts/password_change_form.html"
    form_class = StyledPasswordChangeForm
    success_url = reverse_lazy("accounts:password_change_done")


class AccountPasswordChangeDoneView(PasswordChangeDoneView):
    template_name = "accounts/password_change_done.html"


class AccountPasswordResetView(PasswordResetView):
    template_name = "accounts/password_reset_form.html"
    form_class = StyledPasswordResetForm
    email_template_name = "accounts/password_reset_email.txt"
    subject_template_name = "accounts/password_reset_subject.txt"
    success_url = reverse_lazy("accounts:password_reset_done")


class AccountPasswordResetDoneView(PasswordResetDoneView):
    template_name = "accounts/password_reset_done.html"


class AccountPasswordResetConfirmView(PasswordResetConfirmView):
    template_name = "accounts/password_reset_confirm.html"
    form_class = StyledSetPasswordForm
    success_url = reverse_lazy("accounts:password_reset_complete")


class AccountPasswordResetCompleteView(PasswordResetCompleteView):
    template_name = "accounts/password_reset_complete.html"


@login_required
def profile_view(request):
    return render(
        request,
        "accounts/profile.html",
        {
            "profile_user": request.user,
            "is_owner": True,
            "show_email": True,
        },
    )


@login_required
def public_profile_view(request, pk):
    profile_user = get_object_or_404(User, pk=pk)
    is_owner = request.user.pk == profile_user.pk
    show_email = is_owner or is_staff_role(request.user)
    return render(
        request,
        "accounts/profile.html",
        {
            "profile_user": profile_user,
            "is_owner": is_owner,
            "show_email": show_email,
        },
    )


@login_required
def profile_edit_view(request):
    if request.method == "POST":
        form = ProfileForm(request.POST, request.FILES, instance=request.user)
        if form.is_valid():
            form.save()
            messages.success(request, "Votre profil a été mis à jour.")
            return redirect("accounts:profile")
    else:
        form = ProfileForm(instance=request.user)

    return render(request, "accounts/profile_edit.html", {"form": form})


@login_required
def notification_list_view(request):
    queryset = Notification.objects.filter(recipient=request.user)
    paginator = Paginator(queryset, 20)
    page_obj = paginator.get_page(request.GET.get("page"))
    return render(
        request,
        "accounts/notifications.html",
        {"page_obj": page_obj},
    )


@login_required
@require_POST
def notification_mark_read_view(request, pk):
    try:
        notification = mark_notification_as_read(request.user, pk)
    except Notification.DoesNotExist as exc:
        raise Http404("Notification introuvable.") from exc

    if notification.link and is_safe_internal_link(notification.link):
        return redirect(notification.link)
    return redirect("accounts:notifications")


@login_required
@require_POST
def notification_mark_all_read_view(request):
    mark_all_notifications_as_read(request.user)
    messages.success(request, "Toutes vos notifications ont été marquées comme lues.")
    return redirect("accounts:notifications")
