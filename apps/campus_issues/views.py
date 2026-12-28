from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import Count
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.accounts.permissions import STUDENT_ROLES, role_required

from .forms import (
    CommentForm,
    DuplicateIssueForm,
    FeedbackForm,
    IssueCreateForm,
    IssueFilterForm,
    RejectIssueForm,
    ReopenIssueForm,
    SimpleTransitionForm,
    ValidateIssueForm,
)
from .models import Feedback, Issue
from .permissions import (
    FEEDBACK_STATUSES,
    SUPPORTABLE_STATUSES,
    can_comment_issue,
    can_create_issue,
    can_sort_by_priority,
    can_submit_feedback,
    can_support_issue,
)
from .services import (
    add_comment,
    attach_priorities,
    compute_issue_priority,
    create_issue,
    get_available_transitions,
    sort_issues_by_priority,
    submit_feedback,
    support_issue,
    transition_issue,
)


@login_required
def issue_list_view(request):
    filter_form = IssueFilterForm(request.GET)
    filter_form.is_valid()

    status = filter_form.cleaned_data.get("status")
    category = filter_form.cleaned_data.get("category")
    location = filter_form.cleaned_data.get("location")

    queryset = (
        Issue.objects.select_related("author", "category", "location")
        .annotate(support_count=Count("supports", distinct=True))
        .order_by("-created_at", "-pk")
    )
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

    allow_priority_sort = can_sort_by_priority(request.user)
    sort_mode = request.GET.get("sort", "") if allow_priority_sort else ""

    if allow_priority_sort and sort_mode == "priority":
        issues_with_priority = attach_priorities(list(queryset))
        sorted_issues = sort_issues_by_priority(issues_with_priority)
        paginator = Paginator(sorted_issues, 20)
        page_obj = paginator.get_page(request.GET.get("page"))
        active_params["sort"] = "priority"
    else:
        sort_mode = "recent"
        paginator = Paginator(queryset, 20)
        page_obj = paginator.get_page(request.GET.get("page"))
        attach_priorities(page_obj.object_list)

    return render(
        request,
        "campus_issues/issue_list.html",
        {
            "page_obj": page_obj,
            "filter_form": filter_form,
            "query_string": urlencode(active_params),
            "can_create": can_create_issue(request.user),
            "can_sort_by_priority": allow_priority_sort,
            "sort_mode": sort_mode,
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
            "feedback",
        ).prefetch_related("history__actor", "duplicates", "comments__author"),
        pk=pk,
    )
    duplicate_issues = list(issue.duplicates.all())
    available = get_available_transitions(
        request.user,
        issue,
        has_duplicates=bool(duplicate_issues),
    )

    support_count = issue.supports.count()
    user_has_supported = issue.supports.filter(student=request.user).exists()
    priority = compute_issue_priority(issue, support_count=support_count)

    try:
        existing_feedback = issue.feedback
    except Feedback.DoesNotExist:
        existing_feedback = None

    can_support = (
        can_support_issue(request.user, issue)
        and issue.status in SUPPORTABLE_STATUSES
    )
    can_comment = can_comment_issue(request.user, issue)
    can_feedback = (
        can_submit_feedback(request.user, issue)
        and issue.status in FEEDBACK_STATUSES
    )

    context = {
        "issue": issue,
        "priority": priority,
        "history_entries": issue.history.all(),
        "comments": issue.comments.all(),
        "duplicate_issues": duplicate_issues,
        "support_count": support_count,
        "user_has_supported": user_has_supported,
        "can_support": can_support,
        "can_comment": can_comment,
        "can_feedback": can_feedback,
        "feedback": existing_feedback,
        "can_validate": Issue.Status.VALIDATED in available,
        "can_reject": Issue.Status.REJECTED in available,
        "can_mark_duplicate": Issue.Status.DUPLICATE in available,
        "can_start": (
            issue.status == Issue.Status.VALIDATED
            and Issue.Status.IN_PROGRESS in available
        ),
        "can_resolve": Issue.Status.RESOLVED in available,
        "can_close": Issue.Status.CLOSED in available,
        "can_reopen": (
            issue.status == Issue.Status.RESOLVED
            and Issue.Status.IN_PROGRESS in available
        ),
    }

    if context["can_validate"]:
        context["validate_form"] = ValidateIssueForm(issue=issue, prefix="validate")
    if context["can_reject"]:
        context["reject_form"] = RejectIssueForm(prefix="reject")
    if context["can_mark_duplicate"]:
        context["duplicate_form"] = DuplicateIssueForm(issue=issue, prefix="dup")
    if context["can_start"] or context["can_resolve"] or context["can_close"]:
        context["simple_transition_form"] = SimpleTransitionForm(prefix="step")
    if context["can_reopen"]:
        context["reopen_form"] = ReopenIssueForm(prefix="reopen")
    if can_comment:
        context["comment_form"] = CommentForm()
    if can_feedback:
        context["feedback_form"] = FeedbackForm(
            initial={"rating": existing_feedback.rating} if existing_feedback else None
        )

    return render(request, "campus_issues/issue_detail.html", context)


@login_required
@require_POST
def issue_transition_view(request, pk):
    new_status = request.POST.get("new_status", "")
    comment = request.POST.get("comment", "")
    raw_gravity = request.POST.get("gravity")
    raw_duplicate_of = request.POST.get("duplicate_of")
    is_abusive = request.POST.get("is_abusive") in ("on", "true", "1", "yes")

    for prefix in ("validate", "reject", "dup", "step", "reopen"):
        if f"{prefix}-comment" in request.POST and not comment:
            comment = request.POST.get(f"{prefix}-comment", "")
        if f"{prefix}-gravity" in request.POST and raw_gravity in (None, ""):
            raw_gravity = request.POST.get(f"{prefix}-gravity")
        if f"{prefix}-duplicate_of" in request.POST and raw_duplicate_of in (None, ""):
            raw_duplicate_of = request.POST.get(f"{prefix}-duplicate_of")
        if f"{prefix}-is_abusive" in request.POST:
            is_abusive = request.POST.get(f"{prefix}-is_abusive") in (
                "on",
                "true",
                "1",
                "yes",
            )

    gravity = raw_gravity if raw_gravity not in (None, "") else None
    duplicate_of_id = None
    if raw_duplicate_of not in (None, ""):
        try:
            duplicate_of_id = int(raw_duplicate_of)
        except (TypeError, ValueError):
            messages.error(request, "Signalement cible invalide.")
            return redirect("campus_issues:detail", pk=pk)

    try:
        issue = transition_issue(
            issue_id=pk,
            new_status=new_status,
            actor=request.user,
            comment=comment,
            gravity=gravity,
            is_abusive=is_abusive,
            duplicate_of_id=duplicate_of_id,
        )
    except Issue.DoesNotExist as exc:
        raise Http404("Signalement introuvable.") from exc
    except ValidationError as exc:
        for msg in exc.messages:
            messages.error(request, msg)
        return redirect("campus_issues:detail", pk=pk)

    messages.success(
        request,
        f"Statut mis à jour : {issue.get_status_display()}.",
    )
    return redirect("campus_issues:detail", pk=pk)


@login_required
@require_POST
def issue_reopen_view(request, pk):
    comment = request.POST.get("comment") or request.POST.get("reopen-comment", "")
    try:
        transition_issue(
            issue_id=pk,
            new_status=Issue.Status.IN_PROGRESS,
            actor=request.user,
            comment=comment,
            expected_from_status=Issue.Status.RESOLVED,
        )
    except Issue.DoesNotExist as exc:
        raise Http404("Signalement introuvable.") from exc
    except ValidationError as exc:
        for msg in exc.messages:
            messages.error(request, msg)
        return redirect("campus_issues:detail", pk=pk)

    messages.success(request, "Le signalement a été rouvert.")
    return redirect("campus_issues:detail", pk=pk)


@login_required
@require_POST
def issue_support_view(request, pk):
    try:
        created = support_issue(issue_id=pk, user=request.user)
    except Issue.DoesNotExist as exc:
        raise Http404("Signalement introuvable.") from exc
    except ValidationError as exc:
        for msg in exc.messages:
            messages.error(request, msg)
        return redirect("campus_issues:detail", pk=pk)

    if created:
        messages.success(request, "Votre soutien « Moi aussi » a été enregistré.")
    else:
        messages.info(request, "Vous soutenez déjà ce signalement.")
    return redirect("campus_issues:detail", pk=pk)


@login_required
@require_POST
def issue_comment_view(request, pk):
    try:
        add_comment(
            issue_id=pk,
            author=request.user,
            text=request.POST.get("text", ""),
        )
    except Issue.DoesNotExist as exc:
        raise Http404("Signalement introuvable.") from exc
    except ValidationError as exc:
        for msg in exc.messages:
            messages.error(request, msg)
        return redirect("campus_issues:detail", pk=pk)

    messages.success(request, "Commentaire ajouté.")
    return redirect("campus_issues:detail", pk=pk)


@login_required
@require_POST
def issue_feedback_view(request, pk):
    try:
        _, created = submit_feedback(
            issue_id=pk,
            user=request.user,
            rating=request.POST.get("rating"),
        )
    except Issue.DoesNotExist as exc:
        raise Http404("Signalement introuvable.") from exc
    except ValidationError as exc:
        for msg in exc.messages:
            messages.error(request, msg)
        return redirect("campus_issues:detail", pk=pk)

    if created:
        messages.success(request, "Merci pour votre évaluation.")
    else:
        messages.success(request, "Votre évaluation a été mise à jour.")
    return redirect("campus_issues:detail", pk=pk)
