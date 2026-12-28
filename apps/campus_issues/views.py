from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render

from apps.accounts.permissions import STUDENT_ROLES, role_required

from .forms import IssueCreateForm, IssueFilterForm
from .models import Issue
from .permissions import can_create_issue
from .services import create_issue


@login_required
def issue_list_view(request):
    filter_form = IssueFilterForm(request.GET)
    filter_form.is_valid()

    status = filter_form.cleaned_data.get("status")
    category = filter_form.cleaned_data.get("category")
    location = filter_form.cleaned_data.get("location")

    queryset = Issue.objects.select_related("author", "category", "location")
    active_params = {}

    if status:
        queryset = queryset.filter(status=status)
        active_params["status"] = status
    if category:
        queryset = queryset.filter(category=category)
        active_params["category"] = category.pk
    if location:
        queryset = queryset.filter(location=location)
        active_params["location"] = location.pk

    paginator = Paginator(queryset, 20)
    page_obj = paginator.get_page(request.GET.get("page"))

    return render(
        request,
        "campus_issues/issue_list.html",
        {
            "page_obj": page_obj,
            "filter_form": filter_form,
            "query_string": urlencode(active_params),
            "can_create": can_create_issue(request.user),
        },
    )


@role_required(*STUDENT_ROLES)
def issue_create_view(request):
    if request.method == "POST":
        form = IssueCreateForm(request.POST, request.FILES)
        if form.is_valid():
            issue = create_issue(
                author=request.user,
                title=form.cleaned_data["title"],
                description=form.cleaned_data["description"],
                category=form.cleaned_data["category"],
                location=form.cleaned_data["location"],
                gravity=form.cleaned_data["gravity"],
                photo=form.cleaned_data.get("photo"),
            )
            messages.success(request, "Votre signalement a été créé avec succès.")
            return redirect("campus_issues:detail", pk=issue.pk)
    else:
        form = IssueCreateForm()

    return render(request, "campus_issues/issue_form.html", {"form": form})


@login_required
def issue_detail_view(request, pk):
    issue = get_object_or_404(
        Issue.objects.select_related(
            "author",
            "category",
            "location",
            "duplicate_of",
        ).prefetch_related("history__actor"),
        pk=pk,
    )
    return render(
        request,
        "campus_issues/issue_detail.html",
        {
            "issue": issue,
            "history_entries": issue.history.all(),
        },
    )
