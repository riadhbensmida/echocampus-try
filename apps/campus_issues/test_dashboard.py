from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import connection
from django.template.loader import render_to_string
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Notification

from .models import Category, Issue, IssueHistory, Location
from .templatetags.ui_display import (
    level_icon,
    level_tone,
    reopen_remaining,
    status_icon,
    status_tone,
    timeline_context,
)

User = get_user_model()


class DashboardViewTests(TestCase):
    def setUp(self):
        self.student = User.objects.create_user(
            email="student.dash@univ.example",
            password="StrongPassword123!",
            first_name="Salma",
            last_name="Etudiante",
            role=User.Role.STUDENT,
        )
        self.other_student = User.objects.create_user(
            email="other.dash@univ.example",
            password="StrongPassword123!",
            first_name="Omar",
            last_name="Autre",
            role=User.Role.STUDENT,
        )
        self.club_manager = User.objects.create_user(
            email="club.dash@univ.example",
            password="StrongPassword123!",
            first_name="Lina",
            last_name="Club",
            role=User.Role.CLUB_MANAGER,
        )
        self.staff = User.objects.create_user(
            email="staff.dash@univ.example",
            password="StrongPassword123!",
            first_name="Nadia",
            last_name="Staff",
            role=User.Role.STAFF,
            is_staff=True,
        )
        self.superuser = User.objects.create_superuser(
            email="super.dash@univ.example",
            password="StrongPassword123!",
            first_name="Super",
            last_name="Admin",
        )
        self.flag_only_user = User.objects.create_user(
            email="flag.dash@univ.example",
            password="StrongPassword123!",
            first_name="Flag",
            last_name="User",
            role=User.Role.STUDENT,
            is_staff=True,
        )
        self.category = Category.objects.create(name="Électricité")
        self.location = Location.objects.create(
            building="Bâtiment B", room_or_zone="Amphi 2"
        )

    def _make_issue(
        self,
        *,
        author=None,
        status=Issue.Status.NEW,
        gravity=2,
        title=None,
        resolved_at=None,
    ):
        author = author or self.student
        issue = Issue.objects.create(
            author=author,
            title=title or f"Signalement test {Issue.objects.count() + 1}",
            description="Description de test suffisamment détaillée.",
            category=self.category,
            location=self.location,
            gravity=gravity,
            status=status,
        )
        if status == Issue.Status.RESOLVED or resolved_at is not None:
            Issue.objects.filter(pk=issue.pk).update(resolved_at=resolved_at)
            issue.refresh_from_db()
        return issue

    def test_anonymous_gets_welcome_page_and_login_redirect_unchanged(self):
        response = self.client.get(reverse("home"))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "home.html")
        self.assertTemplateNotUsed(response, "dashboard.html")
        self.assertContains(response, "EchoCampus")
        self.assertContains(response, "Bienvenue sur EchoCampus")
        self.assertNotContains(response, "ec-stat-value")
        self.assertEqual(settings.LOGIN_REDIRECT_URL, "accounts:profile")

    def test_student_dashboard_counts_latest_and_unread(self):
        for status in (
            Issue.Status.NEW,
            Issue.Status.VALIDATED,
            Issue.Status.IN_PROGRESS,
        ):
            self._make_issue(status=status)
        for _ in range(2):
            self._make_issue(
                status=Issue.Status.RESOLVED,
                resolved_at=timezone.now() - timedelta(days=10),
            )
        self._make_issue(status=Issue.Status.CLOSED)
        for _ in range(4):
            self._make_issue(author=self.other_student, status=Issue.Status.NEW)

        now = timezone.now()
        for index in range(6):
            notif = Notification.objects.create(
                recipient=self.student,
                message=f"Notification non lue {index}",
                link=f"/issues/{index + 1}/",
            )
            Notification.objects.filter(pk=notif.pk).update(
                created_at=now - timedelta(minutes=index)
            )
        Notification.objects.create(
            recipient=self.student,
            message="Notification déjà lue",
            is_read=True,
        )
        Notification.objects.create(
            recipient=self.other_student,
            message="Notification autre étudiant",
        )

        self.client.force_login(self.student)
        response = self.client.get(reverse("home"))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "dashboard.html")
        self.assertEqual(response.context["dashboard_kind"], "student")
        self.assertTrue(response.context["can_create"])
        self.assertEqual(response.context["open_count"], 3)
        self.assertEqual(response.context["resolved_count"], 2)
        self.assertEqual(response.context["closed_count"], 1)

        latest = response.context["latest_issues"]
        self.assertEqual(len(latest), 5)
        self.assertTrue(all(item.author_id == self.student.pk for item in latest))
        self.assertEqual(
            [item.pk for item in latest],
            sorted([item.pk for item in latest], reverse=True),
        )
        for item in latest:
            self.assertTrue(hasattr(item, "priority"))

        unread = response.context["unread_notifications"]
        self.assertEqual(len(unread), 4)
        self.assertTrue(
            all(n.recipient_id == self.student.pk and not n.is_read for n in unread)
        )
        self.assertEqual(unread[0].message, "Notification non lue 0")

        self.assertContains(response, "Nouveau signalement")
        self.assertContains(response, "Vos derniers signalements")
        self.assertContains(response, "Signalements résolus à rouvrir")
        self.assertContains(response, "Non lues")
        self.assertNotContains(response, "Notification déjà lue")
        self.assertNotContains(response, "Notification autre étudiant")

    def test_club_manager_and_is_staff_flag_get_student_dashboard(self):
        self.client.force_login(self.club_manager)
        response = self.client.get(reverse("home"))
        self.assertEqual(response.context["dashboard_kind"], "student")
        self.assertTrue(response.context["can_create"])
        self.assertContains(response, "Espace responsable de club")

        self.client.force_login(self.flag_only_user)
        response = self.client.get(reverse("home"))
        self.assertEqual(response.context["dashboard_kind"], "student")
        self.assertTrue(response.context["can_create"])
        self.assertNotContains(response, "Administration")

    def test_staff_dashboard_counts_urgent_and_segments_without_create_cta(self):
        critical_issue = self._make_issue(
            status=Issue.Status.NEW, gravity=4, title="Panne critique unique"
        )
        self._make_issue(status=Issue.Status.NEW, gravity=1)
        self._make_issue(status=Issue.Status.NEW, gravity=2)
        for _ in range(2):
            self._make_issue(status=Issue.Status.IN_PROGRESS, gravity=1)
            self._make_issue(status=Issue.Status.VALIDATED, gravity=1)
        self._make_issue(status=Issue.Status.RESOLVED)
        self._make_issue(status=Issue.Status.CLOSED)
        self._make_issue(status=Issue.Status.REJECTED)

        self.client.force_login(self.staff)
        response = self.client.get(reverse("home"))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "dashboard.html")
        self.assertEqual(response.context["dashboard_kind"], "staff")
        self.assertFalse(response.context["can_create"])
        self.assertEqual(response.context["new_count"], 3)
        self.assertEqual(response.context["in_progress_count"], 2)
        self.assertEqual(response.context["resolved_count"], 1)
        self.assertEqual(response.context["critical_open_count"], 1)

        urgent = response.context["urgent_issues"]
        self.assertEqual(len(urgent), 5)
        self.assertEqual(urgent[0].pk, critical_issue.pk)
        self.assertEqual(response.context["total_issues"], 10)
        self.assertEqual(len(response.context["status_segments"]), 7)
        segments_by_code = {
            seg["code"]: seg["count"]
            for seg in response.context["status_segments"]
        }
        self.assertEqual(
            segments_by_code,
            {
                "NEW": 3,
                "VALIDATED": 2,
                "IN_PROGRESS": 2,
                "RESOLVED": 1,
                "CLOSED": 1,
                "REJECTED": 1,
                "DUPLICATE": 0,
            },
        )
        self.assertEqual(
            sum(seg["count"] for seg in response.context["status_segments"]),
            response.context["total_issues"],
        )

        self.assertContains(response, "Vue d'ensemble du campus")
        self.assertContains(response, "Consulter les signalements")
        self.assertContains(response, "Les plus urgents")
        self.assertContains(response, "Répartition par statut")
        self.assertNotContains(response, "Nouveau signalement")
        self.assertNotContains(response, "/issues/create/")
        self.assertNotContains(response, "Administration")
        self.assertNotContains(
            response, f'href="{reverse("admin:index")}"'
        )

    def test_superuser_staff_dashboard_has_admin_link(self):
        self.client.force_login(self.superuser)
        response = self.client.get(reverse("home"))
        self.assertEqual(response.context["dashboard_kind"], "staff")
        self.assertFalse(response.context["can_create"])
        self.assertContains(response, "Administration")
        self.assertContains(response, f'href="{reverse("admin:index")}"')
        self.assertNotContains(response, "/issues/create/")

    def test_reopenable_window_and_ownership_rules(self):
        now = timezone.now()
        recent_one = self._make_issue(
            status=Issue.Status.RESOLVED,
            resolved_at=now - timedelta(days=2),
            title="Réouvrable 1",
        )
        recent_two = self._make_issue(
            status=Issue.Status.RESOLVED,
            resolved_at=now - timedelta(days=6, hours=12),
            title="Réouvrable 2",
        )
        self._make_issue(
            status=Issue.Status.RESOLVED,
            resolved_at=now - timedelta(days=8),
            title="Hors délai 8 jours",
        )
        self._make_issue(
            status=Issue.Status.RESOLVED,
            resolved_at=now - timedelta(days=7, minutes=5),
            title="Hors délai limite",
        )
        self._make_issue(
            status=Issue.Status.RESOLVED,
            resolved_at=None,
            title="Résolu sans date",
        )
        self._make_issue(
            status=Issue.Status.CLOSED,
            resolved_at=now - timedelta(days=1),
            title="Déjà fermé",
        )
        self._make_issue(
            author=self.other_student,
            status=Issue.Status.RESOLVED,
            resolved_at=now - timedelta(days=1),
            title="Résolu autre étudiant",
        )

        self.client.force_login(self.student)
        response = self.client.get(reverse("home"))
        reopenable = response.context["reopenable_issues"]
        self.assertEqual(
            {item.pk for item in reopenable},
            {recent_one.pk, recent_two.pk},
        )
        content = response.content.decode("utf-8")
        reopen_section = content.split('<ul class="reopen-list">', 1)[1].split(
            "</ul>", 1
        )[0]
        self.assertIn(f'href="/issues/{recent_one.pk}/"', reopen_section)
        self.assertIn(f'href="/issues/{recent_two.pk}/"', reopen_section)
        for pk in Issue.objects.exclude(
            pk__in={recent_one.pk, recent_two.pk}
        ).values_list("pk", flat=True):
            self.assertNotIn(f'href="/issues/{pk}/"', reopen_section)

    def test_dashboard_get_is_read_only(self):
        self._make_issue(status=Issue.Status.NEW)
        self._make_issue(
            status=Issue.Status.RESOLVED,
            resolved_at=timezone.now() - timedelta(days=1),
        )
        Notification.objects.create(
            recipient=self.student,
            message="Toujours non lue",
            link="/issues/1/",
        )

        before_issues = list(
            Issue.objects.order_by("pk").values(
                "pk", "status", "updated_at", "resolved_at"
            )
        )
        before_notifications = list(
            Notification.objects.order_by("pk").values(
                "pk", "is_read", "message"
            )
        )

        self.client.force_login(self.student)
        self.assertEqual(self.client.get(reverse("home")).status_code, 200)
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(reverse("home")).status_code, 200)

        after_issues = list(
            Issue.objects.order_by("pk").values(
                "pk", "status", "updated_at", "resolved_at"
            )
        )
        after_notifications = list(
            Notification.objects.order_by("pk").values(
                "pk", "is_read", "message"
            )
        )
        self.assertEqual(before_issues, after_issues)
        self.assertEqual(before_notifications, after_notifications)

    def test_dashboard_query_count_is_constant_for_student_and_staff(self):
        for _ in range(4):
            self._make_issue(status=Issue.Status.NEW)
        for user in (self.student, self.staff):
            self.client.force_login(user)
            self.client.get(reverse("home"))
            with CaptureQueriesContext(connection) as small:
                self.client.get(reverse("home"))

            for _ in range(45):
                self._make_issue(status=Issue.Status.NEW)
            for _ in range(12):
                Notification.objects.create(
                    recipient=user, message="Notification de volume"
                )

            self.client.get(reverse("home"))
            with CaptureQueriesContext(connection) as large:
                self.client.get(reverse("home"))

            self.assertEqual(
                len(large),
                len(small),
                f"Query count grew for {user.role}: "
                f"{len(small)} -> {len(large)}",
            )

    def test_post_only_forms_and_csrf_preserved_on_dashboard(self):
        notification = Notification.objects.create(
            recipient=self.student,
            message="Mise à jour de votre signalement",
            link="/issues/1/",
        )
        self.client.force_login(self.student)
        response = self.client.get(reverse("home"))
        content = response.content.decode("utf-8")

        self.assertIn('method="post" action="/accounts/logout/"', content)
        self.assertIn('method="post"', content)
        self.assertIn('name="csrfmiddlewaretoken"', content)
        mark_url = reverse(
            "accounts:notification_mark_read", args=[notification.pk]
        )
        self.assertIn(f'method="post" action="{mark_url}"', content)
        self.assertIn(
            'method="post" action="/accounts/notifications/read-all/"',
            content,
        )

        get_response = self.client.get(mark_url)
        self.assertEqual(get_response.status_code, 405)
        notification.refresh_from_db()
        self.assertFalse(notification.is_read)

    def test_pagination_preserves_filter_and_sort_params(self):
        for index in range(23):
            self._make_issue(title=f"Signalement pagination {index}")
        query = (
            f"?status=NEW&category={self.category.pk}"
            f"&location={self.location.pk}"
        )
        self.client.force_login(self.student)
        response = self.client.get(reverse("campus_issues:list") + query)
        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            f"page=2&amp;status=NEW&amp;category={self.category.pk}"
            f"&amp;location={self.location.pk}",
        )

        self.client.force_login(self.staff)
        response = self.client.get(
            reverse("campus_issues:list") + "?sort=priority"
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "sort=priority")


class TimelineAndDisplayFiltersTests(TestCase):
    def setUp(self):
        self.author = User.objects.create_user(
            email="author.tl@univ.example",
            password="StrongPassword123!",
            first_name="Auteur",
            last_name="Timeline",
            role=User.Role.STUDENT,
        )
        self.category = Category.objects.create(name="Plomberie")
        self.location = Location.objects.create(
            building="Bâtiment C", room_or_zone="Couloir 1"
        )

    def _issue_with_history(self, status, entries, duplicate_of=None):
        issue = Issue.objects.create(
            author=self.author,
            title="Fuite d'eau au couloir",
            description="Description complète pour les tests de frise.",
            category=self.category,
            location=self.location,
            status=status,
            duplicate_of=duplicate_of,
        )
        base = timezone.now() - timedelta(days=5)
        for index, status_code in enumerate(entries):
            entry = IssueHistory.objects.create(
                issue=issue,
                old_status=(
                    Issue.Status.NEW if index == 0 else entries[index - 1]
                ),
                new_status=status_code,
            )
            IssueHistory.objects.filter(pk=entry.pk).update(
                created_at=base + timedelta(hours=index * 3)
            )
        return (
            Issue.objects.select_related("duplicate_of")
            .prefetch_related("history")
            .get(pk=issue.pk)
        )

    def test_in_progress_timeline_states_dates_and_zero_queries(self):
        issue = self._issue_with_history(
            Issue.Status.IN_PROGRESS,
            [
                Issue.Status.NEW,
                Issue.Status.VALIDATED,
                Issue.Status.IN_PROGRESS,
            ],
        )
        with self.assertNumQueries(0):
            ctx = timeline_context(issue)

        steps = ctx["steps"]
        self.assertIsNone(ctx["terminal"])
        self.assertEqual(
            [s["label"] for s in steps],
            ["Nouveau", "Validé", "En cours", "Résolu", "Clôturé"],
        )
        self.assertEqual(
            [s["state"] for s in steps],
            ["done", "done", "current", "upcoming", "upcoming"],
        )
        self.assertEqual(
            [s["before_active"] for s in steps],
            [False, True, True, False, False],
        )
        self.assertEqual(
            [s["after_active"] for s in steps],
            [True, True, False, False, False],
        )
        self.assertIsNotNone(steps[0]["date"])
        self.assertIsNone(steps[3]["date"])
        self.assertIsNone(steps[4]["date"])

    def test_new_and_closed_timeline_states(self):
        issue_new = self._issue_with_history(
            Issue.Status.NEW, [Issue.Status.NEW]
        )
        steps = timeline_context(issue_new)["steps"]
        self.assertEqual(
            [s["state"] for s in steps],
            ["current", "upcoming", "upcoming", "upcoming", "upcoming"],
        )

        issue_closed = self._issue_with_history(
            Issue.Status.CLOSED,
            [
                Issue.Status.NEW,
                Issue.Status.VALIDATED,
                Issue.Status.IN_PROGRESS,
                Issue.Status.RESOLVED,
                Issue.Status.CLOSED,
            ],
        )
        ctx = timeline_context(issue_closed)
        self.assertEqual([s["state"] for s in ctx["steps"]], ["done"] * 5)
        self.assertIsNone(ctx["terminal"])
        html = render_to_string(
            "includes/issue_timeline.html", {"issue": issue_closed}
        )
        self.assertEqual(html.count('aria-current="step"'), 0)
        self.assertIn("Clôturé", html)

    def test_rejected_terminal_branch(self):
        issue = self._issue_with_history(
            Issue.Status.REJECTED,
            [Issue.Status.NEW, Issue.Status.REJECTED],
        )
        ctx = timeline_context(issue)
        self.assertEqual(ctx["steps"][0]["state"], "done")
        self.assertTrue(
            all(s["state"] == "upcoming" for s in ctx["steps"][1:])
        )
        self.assertTrue(
            all(
                not s["before_active"] and not s["after_active"]
                for s in ctx["steps"]
            )
        )
        self.assertTrue(ctx["terminal"]["is_rejected"])
        self.assertEqual(ctx["terminal"]["label"], "Rejeté")
        self.assertIsNone(ctx["terminal"]["duplicate_of"])

        with self.assertNumQueries(0):
            html = render_to_string(
                "includes/issue_timeline.html", {"issue": issue}
            )
        self.assertIn("Parcours interrompu : signalement rejeté", html)
        self.assertIn("ec-timeline-terminal--danger", html)

    def test_duplicate_terminal_links_to_original_without_extra_queries(self):
        target = Issue.objects.create(
            author=self.author,
            title="Fuite principale",
            description="Description du signalement d'origine.",
            category=self.category,
            location=self.location,
        )
        issue = self._issue_with_history(
            Issue.Status.DUPLICATE,
            [Issue.Status.NEW, Issue.Status.DUPLICATE],
            duplicate_of=target,
        )
        with self.assertNumQueries(0):
            ctx = timeline_context(issue)
            html = render_to_string(
                "includes/issue_timeline.html", {"issue": issue}
            )
        self.assertFalse(ctx["terminal"]["is_rejected"])
        self.assertEqual(ctx["terminal"]["duplicate_of"].pk, target.pk)
        self.assertIn("Parcours interrompu : doublon", html)
        self.assertIn(
            reverse("campus_issues:detail", args=[target.pk]), html
        )

    def test_duplicate_without_target_is_safe(self):
        issue = self._issue_with_history(
            Issue.Status.DUPLICATE,
            [Issue.Status.NEW, Issue.Status.DUPLICATE],
            duplicate_of=None,
        )
        ctx = timeline_context(issue)
        self.assertIsNone(ctx["terminal"]["duplicate_of"])
        html = render_to_string(
            "includes/issue_timeline.html", {"issue": issue}
        )
        self.assertIn("Parcours interrompu : doublon", html)

    def test_status_and_level_filters(self):
        expected_status_tones = {
            "NEW": "primary",
            "VALIDATED": "info",
            "IN_PROGRESS": "warning",
            "RESOLVED": "success",
            "CLOSED": "neutral",
            "REJECTED": "danger",
            "DUPLICATE": "neutral",
        }
        for code, tone in expected_status_tones.items():
            self.assertEqual(status_tone(code), tone)
            self.assertTrue(status_icon(code).startswith("bi-"))
        self.assertEqual(status_tone("UNKNOWN"), "neutral")
        self.assertEqual(status_icon("UNKNOWN"), "bi-circle")

        expected_level_tones = {
            "CRITICAL": "danger",
            "HIGH": "warning",
            "MEDIUM": "primary",
            "LOW": "neutral",
        }
        for code, tone in expected_level_tones.items():
            self.assertEqual(level_tone(code), tone)
            self.assertTrue(level_icon(code).startswith("bi-"))
        self.assertEqual(level_tone("UNKNOWN"), "neutral")

    def test_reopen_remaining_durations(self):
        now = timezone.now()
        issue = Issue(resolved_at=None)
        self.assertEqual(reopen_remaining(issue), "")

        issue.resolved_at = now - timedelta(days=8)
        self.assertEqual(reopen_remaining(issue), "")

        issue.resolved_at = now - timedelta(days=4, hours=10, minutes=20)
        self.assertEqual(reopen_remaining(issue), "2 jours et 13 h")

        issue.resolved_at = now - timedelta(days=5, hours=3, minutes=40)
        self.assertEqual(reopen_remaining(issue), "1 jour et 20 h")

        issue.resolved_at = now - timedelta(days=6, hours=20, minutes=30)
        self.assertEqual(reopen_remaining(issue), "3 heures")

        issue.resolved_at = now - timedelta(days=6, hours=23, minutes=20)
        self.assertEqual(reopen_remaining(issue), "1 heure")
