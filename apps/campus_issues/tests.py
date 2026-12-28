import io
import shutil
import tempfile
from datetime import timedelta
from io import StringIO
from unittest.mock import patch

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import CommandError, call_command
from django.db import IntegrityError, connection, transaction
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from apps.accounts.models import Notification

from .models import (
    Category,
    Feedback,
    Issue,
    IssueComment,
    IssueHistory,
    IssueSupport,
    Location,
)
from .services import (
    ALLOWED_TRANSITIONS,
    add_comment,
    attach_priorities,
    compute_issue_priority,
    create_issue,
    submit_feedback,
    support_issue,
    transition_issue,
)

User = get_user_model()


def _make_image_file(name="photo.png", fmt="PNG", size=(16, 16)):
    buffer = io.BytesIO()
    image = Image.new("RGB", size, color=(40, 100, 180))
    image.save(buffer, format=fmt)
    buffer.seek(0)
    content_type = f"image/{'jpeg' if fmt == 'JPEG' else fmt.lower()}"
    return SimpleUploadedFile(name, buffer.read(), content_type=content_type)


class CampusIssuesBaseTestCase(TestCase):
    def setUp(self):
        self.student = User.objects.create_user(
            email="student@univ.example",
            password="StrongPassword123!",
            first_name="Salma",
            last_name="Student",
            role=User.Role.STUDENT,
        )
        self.other_student = User.objects.create_user(
            email="other.secret@univ.example",
            password="StrongPassword123!",
            first_name="Omar",
            last_name="Other",
            role=User.Role.STUDENT,
        )
        self.club_manager = User.objects.create_user(
            email="club@univ.example",
            password="StrongPassword123!",
            first_name="Lina",
            last_name="Club",
            role=User.Role.CLUB_MANAGER,
        )
        self.staff = User.objects.create_user(
            email="staff@univ.example",
            password="StrongPassword123!",
            first_name="Nadia",
            last_name="Staff",
            role=User.Role.STAFF,
            is_staff=True,
        )
        self.superuser = User.objects.create_superuser(
            email="super@univ.example",
            password="StrongPassword123!",
            first_name="Super",
            last_name="Admin",
        )
        self.cat_wifi = Category.objects.create(name="Wi-Fi")
        self.cat_clean = Category.objects.create(name="Propreté")
        self.loc_a = Location.objects.create(building="Bâtiment A", room_or_zone="Salle 101")
        self.loc_b = Location.objects.create(building="Bâtiment B", room_or_zone="Amphi 1")


class ModelConstraintTests(CampusIssuesBaseTestCase):
    def test_category_name_unique(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Category.objects.create(name="Wi-Fi")

    def test_location_unique_together(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Location.objects.create(building="Bâtiment A", room_or_zone="Salle 101")

    def test_issue_gravity_constraint(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Issue.objects.create(
                    title="Invalid gravity",
                    description="desc",
                    author=self.student,
                    category=self.cat_wifi,
                    location=self.loc_a,
                    gravity=5,
                )

    def test_issue_support_unique_per_student(self):
        issue = create_issue(
            author=self.student,
            title="Wi-Fi down",
            description="No connection",
            category=self.cat_wifi,
            location=self.loc_a,
            gravity=3,
        )
        IssueSupport.objects.create(issue=issue, student=self.other_student)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                IssueSupport.objects.create(issue=issue, student=self.other_student)

    def test_feedback_one_per_issue_and_rating_range(self):
        issue = create_issue(
            author=self.student,
            title="Broken door",
            description="Handle is loose",
            category=self.cat_clean,
            location=self.loc_b,
            gravity=2,
        )
        Feedback.objects.create(issue=issue, author=self.student, rating=4)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Feedback.objects.create(issue=issue, author=self.student, rating=5)

        issue2 = create_issue(
            author=self.student,
            title="Light out",
            description="Dark hallway",
            category=self.cat_clean,
            location=self.loc_a,
            gravity=1,
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Feedback.objects.create(issue=issue2, author=self.student, rating=6)

        comment = IssueComment.objects.create(
            issue=issue,
            author=self.staff,
            text="On regarde.",
        )
        self.assertEqual(comment.issue, issue)


class IssueAccessAndCreationTests(CampusIssuesBaseTestCase):
    def setUp(self):
        super().setUp()
        self.temp_media = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.temp_media, ignore_errors=True)

    def test_all_issues_pages_require_login(self):
        issue = create_issue(
            author=self.student,
            title="Test issue",
            description="Desc",
            category=self.cat_wifi,
            location=self.loc_a,
            gravity=2,
        )
        for url in (
            reverse("campus_issues:list"),
            reverse("campus_issues:create"),
            reverse("campus_issues:detail", args=[issue.pk]),
        ):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 302)
            self.assertIn(reverse("accounts:login"), response.url)

    def test_staff_and_superadmin_get_403_on_create_get_and_post(self):
        payload = {
            "title": "Should fail",
            "description": "Not allowed",
            "category": self.cat_wifi.pk,
            "location": self.loc_a.pk,
            "gravity": 2,
        }
        for user in (self.staff, self.superuser):
            self.client.force_login(user)
            self.assertEqual(
                self.client.get(reverse("campus_issues:create")).status_code,
                403,
            )
            self.assertEqual(
                self.client.post(reverse("campus_issues:create"), payload).status_code,
                403,
            )
        self.assertEqual(Issue.objects.count(), 0)

    def test_service_blocks_non_student_roles(self):
        with self.assertRaises(PermissionDenied):
            create_issue(
                author=self.staff,
                title="Blocked",
                description="Blocked",
                category=self.cat_wifi,
                location=self.loc_a,
                gravity=1,
            )

    def test_student_and_club_manager_can_create_with_initial_history(self):
        with override_settings(MEDIA_ROOT=self.temp_media):
            for user in (self.student, self.club_manager):
                self.client.force_login(user)
                response = self.client.post(
                    reverse("campus_issues:create"),
                    {
                        "title": f"Panne par {user.first_name}",
                        "description": "Description détaillée",
                        "category": self.cat_wifi.pk,
                        "location": self.loc_a.pk,
                        "gravity": 3,
                        "photo": _make_image_file("issue.jpg", "JPEG"),
                    },
                )
                issue = Issue.objects.get(title=f"Panne par {user.first_name}")
                self.assertRedirects(
                    response,
                    reverse("campus_issues:detail", args=[issue.pk]),
                )
                self.assertEqual(issue.author, user)
                self.assertEqual(issue.status, Issue.Status.NEW)
                self.assertFalse(issue.gravity_confirmed)
                self.assertTrue(bool(issue.photo))
                history = list(issue.history.all())
                self.assertEqual(len(history), 1)
                self.assertEqual(history[0].old_status, "")
                self.assertEqual(history[0].new_status, Issue.Status.NEW)
                self.assertEqual(history[0].actor, user)

    def test_server_ignores_author_status_and_gravity_confirmed_from_post(self):
        self.client.force_login(self.student)
        response = self.client.post(
            reverse("campus_issues:create"),
            {
                "title": "Tampered issue",
                "description": "Trying to inject fields",
                "category": self.cat_wifi.pk,
                "location": self.loc_a.pk,
                "gravity": 2,
                "author": self.other_student.pk,
                "status": Issue.Status.RESOLVED,
                "gravity_confirmed": "on",
            },
        )
        issue = Issue.objects.get(title="Tampered issue")
        self.assertRedirects(
            response, reverse("campus_issues:detail", args=[issue.pk])
        )
        self.assertEqual(issue.author, self.student)
        self.assertEqual(issue.status, Issue.Status.NEW)
        self.assertFalse(issue.gravity_confirmed)

    def test_create_issue_is_atomic_with_history(self):
        with patch(
            "apps.campus_issues.services.IssueHistory.objects.create",
            side_effect=RuntimeError("boom"),
        ):
            with self.assertRaises(RuntimeError):
                create_issue(
                    author=self.student,
                    title="Atomic test",
                    description="Should roll back",
                    category=self.cat_wifi,
                    location=self.loc_a,
                    gravity=2,
                )
        self.assertEqual(Issue.objects.count(), 0)
        self.assertEqual(IssueHistory.objects.count(), 0)

    def test_create_requires_category_and_location(self):
        self.client.force_login(self.student)
        response = self.client.post(
            reverse("campus_issues:create"),
            {
                "title": "Missing refs",
                "description": "No category or location",
                "gravity": 2,
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("category", response.context["form"].errors)
        self.assertIn("location", response.context["form"].errors)

    def test_create_reuses_photo_validation(self):
        self.client.force_login(self.student)
        with override_settings(MEDIA_ROOT=self.temp_media):
            for bad_photo in (
                SimpleUploadedFile("fake.jpg", b"not real jpeg", content_type="image/jpeg"),
                _make_image_file("anim.gif", "GIF"),
                SimpleUploadedFile(
                    "huge.png",
                    b"x" * (5 * 1024 * 1024 + 1),
                    content_type="image/png",
                ),
            ):
                response = self.client.post(
                    reverse("campus_issues:create"),
                    {
                        "title": "Bad photo",
                        "description": "Testing validation",
                        "category": self.cat_wifi.pk,
                        "location": self.loc_a.pk,
                        "gravity": 2,
                        "photo": bad_photo,
                    },
                )
                self.assertEqual(response.status_code, 200)
                self.assertIn("photo", response.context["form"].errors)


class IssueListFilterPaginationAndQueryTests(CampusIssuesBaseTestCase):
    def test_filters_survive_pagination(self):
        for i in range(25):
            create_issue(
                author=self.student,
                title=f"Wi-Fi issue {i}",
                description="Slow network",
                category=self.cat_wifi,
                location=self.loc_a,
                gravity=2,
            )
        for i in range(5):
            create_issue(
                author=self.student,
                title=f"Clean issue {i}",
                description="Trash",
                category=self.cat_clean,
                location=self.loc_b,
                gravity=1,
            )

        self.client.force_login(self.student)
        url = reverse("campus_issues:list")
        resp_p1 = self.client.get(
            url,
            {
                "status": Issue.Status.NEW,
                "category": self.cat_wifi.pk,
                "location": self.loc_a.pk,
            },
        )
        self.assertEqual(resp_p1.status_code, 200)
        self.assertEqual(len(resp_p1.context["page_obj"].object_list), 20)
        self.assertNotContains(resp_p1, "Clean issue")
        self.assertContains(
            resp_p1,
            f"page=2&amp;status=NEW&amp;category={self.cat_wifi.pk}&amp;location={self.loc_a.pk}",
        )

        resp_p2 = self.client.get(
            url,
            {
                "page": 2,
                "status": Issue.Status.NEW,
                "category": self.cat_wifi.pk,
                "location": self.loc_a.pk,
            },
        )
        self.assertEqual(resp_p2.status_code, 200)
        self.assertEqual(len(resp_p2.context["page_obj"].object_list), 5)
        self.assertNotContains(resp_p2, "Clean issue")

    def test_invalid_filter_values_do_not_crash(self):
        create_issue(
            author=self.student,
            title="Existing issue",
            description="Visible",
            category=self.cat_wifi,
            location=self.loc_a,
            gravity=2,
        )
        self.client.force_login(self.student)
        response = self.client.get(
            reverse("campus_issues:list"),
            {"status": "NOT_A_STATUS", "category": "abc", "location": "-999", "page": "xyz"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Existing issue")

    def test_list_has_no_n_plus_one_queries(self):
        for i in range(2):
            create_issue(
                author=self.student,
                title=f"Issue {i}",
                description="Desc",
                category=self.cat_wifi,
                location=self.loc_a,
                gravity=2,
            )

        self.client.force_login(self.student)
        url = reverse("campus_issues:list")
        # Warm up session/cache once
        self.client.get(url)

        with CaptureQueriesContext(connection) as ctx_small:
            r1 = self.client.get(url)
        self.assertEqual(r1.status_code, 200)

        for i in range(2, 15):
            create_issue(
                author=self.other_student if i % 2 else self.student,
                title=f"Issue {i}",
                description="Desc",
                category=self.cat_clean if i % 2 else self.cat_wifi,
                location=self.loc_b if i % 2 else self.loc_a,
                gravity=(i % 4) + 1,
            )

        with CaptureQueriesContext(connection) as ctx_large:
            r2 = self.client.get(url)
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(len(r2.context["page_obj"].object_list), 15)
        self.assertEqual(len(ctx_small.captured_queries), len(ctx_large.captured_queries))

    def test_detail_hides_author_email_from_other_students(self):
        issue = create_issue(
            author=self.other_student,
            title="Projector issue",
            description="HDMI broken",
            category=self.cat_wifi,
            location=self.loc_a,
            gravity=3,
        )
        self.client.force_login(self.student)
        response = self.client.get(reverse("campus_issues:detail", args=[issue.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Projector issue")
        self.assertContains(response, "Signalement créé.")
        self.assertNotContains(response, "other.secret@univ.example")


class CampusIssuesAdminTests(CampusIssuesBaseTestCase):
    def test_admin_restricted_to_superusers(self):
        issue = create_issue(
            author=self.student,
            title="Admin check",
            description="Desc",
            category=self.cat_wifi,
            location=self.loc_a,
            gravity=2,
        )
        self.client.force_login(self.staff)
        for url in (
            reverse("admin:campus_issues_category_changelist"),
            reverse("admin:campus_issues_location_changelist"),
            reverse("admin:campus_issues_issue_changelist"),
            reverse("admin:campus_issues_issue_change", args=[issue.pk]),
        ):
            self.assertEqual(self.client.get(url).status_code, 403)

    def test_superuser_can_manage_categories_and_locations(self):
        self.client.force_login(self.superuser)
        cat_resp = self.client.post(
            reverse("admin:campus_issues_category_add"),
            {"name": "Électricité"},
        )
        self.assertEqual(cat_resp.status_code, 302)
        self.assertTrue(Category.objects.filter(name="Électricité").exists())

        loc_resp = self.client.post(
            reverse("admin:campus_issues_location_add"),
            {"building": "Bâtiment C", "room_or_zone": "Couloir 2"},
        )
        self.assertEqual(loc_resp.status_code, 302)
        self.assertTrue(
            Location.objects.filter(building="Bâtiment C", room_or_zone="Couloir 2").exists()
        )

    def test_issue_admin_disallows_add_and_locks_status_and_author(self):
        issue = create_issue(
            author=self.student,
            title="Locked issue",
            description="Desc",
            category=self.cat_wifi,
            location=self.loc_a,
            gravity=2,
        )
        issue_admin = admin.site._registry[Issue]
        self.assertIn("status", issue_admin.readonly_fields)
        self.assertIn("author", issue_admin.readonly_fields)

        self.client.force_login(self.superuser)
        self.assertEqual(
            self.client.get(reverse("admin:campus_issues_issue_add")).status_code,
            403,
        )
        change_resp = self.client.get(
            reverse("admin:campus_issues_issue_change", args=[issue.pk])
        )
        self.assertEqual(change_resp.status_code, 200)
        # Attempt to tamper status/author via POST
        self.client.post(
            reverse("admin:campus_issues_issue_change", args=[issue.pk]),
            {
                "title": "Locked issue",
                "description": "Updated description",
                "category": self.cat_wifi.pk,
                "location": self.loc_a.pk,
                "gravity": 2,
                "status": Issue.Status.RESOLVED,
                "author": self.other_student.pk,
            },
        )
        issue.refresh_from_db()
        self.assertEqual(issue.status, Issue.Status.NEW)
        self.assertEqual(issue.author, self.student)


class WorkflowTransitionTests(CampusIssuesBaseTestCase):
    def _make_issue(self, *, author=None, status=Issue.Status.NEW, title="Issue", resolved_at=None):
        issue = create_issue(
            author=author or self.student,
            title=title,
            description="Test description",
            category=self.cat_wifi,
            location=self.loc_a,
            gravity=2,
        )
        if status != Issue.Status.NEW or resolved_at is not None:
            Issue.objects.filter(pk=issue.pk).update(
                status=status,
                resolved_at=resolved_at,
            )
            issue.refresh_from_db()
        return issue

    def test_all_allowed_transitions(self):
        target = self._make_issue(title="Original")
        for src, targets in ALLOWED_TRANSITIONS.items():
            for dst in targets:
                with self.subTest(src=src, dst=dst):
                    if src == Issue.Status.RESOLVED and dst == Issue.Status.CLOSED:
                        resolved_at = timezone.now() - timedelta(days=7, minutes=5)
                    elif src == Issue.Status.RESOLVED:
                        resolved_at = timezone.now() - timedelta(days=1)
                    else:
                        resolved_at = None
                    issue = self._make_issue(
                        status=src,
                        title=f"{src}->{dst}",
                        resolved_at=resolved_at,
                    )
                    with patch("apps.campus_issues.services.award_points") as mock_pts:
                        updated = transition_issue(
                            issue_id=issue.pk,
                            new_status=dst,
                            actor=self.staff,
                            comment="Transition reason",
                            duplicate_of_id=target.pk if dst == Issue.Status.DUPLICATE else None,
                        )
                    self.assertEqual(updated.status, dst)
                    latest_history = updated.history.first()
                    self.assertEqual(latest_history.old_status, src)
                    self.assertEqual(latest_history.new_status, dst)
                    self.assertEqual(latest_history.actor, self.staff)
                    self.assertTrue(
                        Notification.objects.filter(
                            recipient=self.student,
                            link=reverse("campus_issues:detail", args=[issue.pk]),
                        ).exists()
                    )
                    if dst == Issue.Status.VALIDATED:
                        mock_pts.assert_called_once_with(
                            self.student, "issue_validated", updated
                        )
                    else:
                        mock_pts.assert_not_called()

    def test_all_forbidden_transitions_are_rejected(self):
        all_statuses = [choice.value for choice in Issue.Status]
        target = self._make_issue(title="Target")
        for src in all_statuses:
            allowed = set(ALLOWED_TRANSITIONS.get(src, ()))
            for dst in all_statuses:
                if dst in allowed:
                    continue
                with self.subTest(src=src, dst=dst):
                    if src == Issue.Status.RESOLVED and dst == Issue.Status.CLOSED:
                        resolved_at = timezone.now() - timedelta(days=7, minutes=5)
                    elif src == Issue.Status.RESOLVED:
                        resolved_at = timezone.now() - timedelta(days=1)
                    else:
                        resolved_at = None
                    issue = self._make_issue(
                        status=src,
                        title=f"bad-{src}-{dst}",
                        resolved_at=resolved_at,
                    )
                    history_count_before = issue.history.count()
                    with self.assertRaises(ValidationError):
                        transition_issue(
                            issue_id=issue.pk,
                            new_status=dst,
                            actor=self.staff,
                            comment="Attempting forbidden",
                            duplicate_of_id=target.pk if dst == Issue.Status.DUPLICATE else None,
                        )
                    issue.refresh_from_db()
                    self.assertEqual(issue.status, src)
                    self.assertEqual(issue.history.count(), history_count_before)

    def test_get_requests_on_action_urls_return_405(self):
        issue = self._make_issue()
        for user in (self.student, self.staff, self.superuser):
            self.client.force_login(user)
            self.assertEqual(
                self.client.get(reverse("campus_issues:transition", args=[issue.pk])).status_code,
                405,
            )
            self.assertEqual(
                self.client.get(reverse("campus_issues:reopen", args=[issue.pk])).status_code,
                405,
            )

    def test_role_permissions_on_transition_and_reopen_posts(self):
        # Non-reopen transitions: STUDENT & CLUB_MANAGER (author or other) get 403; STAFF & SUPERADMIN allowed
        for role_user in (self.student, self.other_student, self.club_manager):
            issue = self._make_issue(author=role_user, status=Issue.Status.NEW)
            self.client.force_login(role_user)
            resp = self.client.post(
                reverse("campus_issues:transition", args=[issue.pk]),
                {"new_status": Issue.Status.VALIDATED, "gravity": 3},
            )
            self.assertEqual(resp.status_code, 403)
            issue.refresh_from_db()
            self.assertEqual(issue.status, Issue.Status.NEW)

        for admin_user in (self.staff, self.superuser):
            issue = self._make_issue(author=self.student, status=Issue.Status.NEW)
            self.client.force_login(admin_user)
            with patch("apps.campus_issues.services.award_points"):
                resp = self.client.post(
                    reverse("campus_issues:transition", args=[issue.pk]),
                    {"new_status": Issue.Status.VALIDATED, "gravity": 4},
                )
            self.assertRedirects(resp, reverse("campus_issues:detail", args=[issue.pk]))
            issue.refresh_from_db()
            self.assertEqual(issue.status, Issue.Status.VALIDATED)
            self.assertEqual(issue.gravity, 4)
            self.assertTrue(issue.gravity_confirmed)

        # Reopen: author (STUDENT/CLUB_MANAGER), STAFF, SUPERADMIN allowed; other student gets 403
        for author in (self.student, self.club_manager):
            resolved = self._make_issue(
                author=author,
                status=Issue.Status.RESOLVED,
                resolved_at=timezone.now() - timedelta(days=2),
            )
            other = self.other_student
            self.client.force_login(other)
            resp_other = self.client.post(
                reverse("campus_issues:reopen", args=[resolved.pk]),
                {"comment": "Trying to reopen someone else's issue"},
            )
            self.assertEqual(resp_other.status_code, 403)
            resp_other_t = self.client.post(
                reverse("campus_issues:transition", args=[resolved.pk]),
                {"new_status": Issue.Status.IN_PROGRESS, "comment": "Tampered"},
            )
            self.assertEqual(resp_other_t.status_code, 403)

            self.client.force_login(author)
            resp_author = self.client.post(
                reverse("campus_issues:reopen", args=[resolved.pk]),
                {"comment": "Le problème persiste."},
            )
            self.assertRedirects(
                resp_author, reverse("campus_issues:detail", args=[resolved.pk])
            )
            resolved.refresh_from_db()
            self.assertEqual(resolved.status, Issue.Status.IN_PROGRESS)
            self.assertIsNone(resolved.resolved_at)

    def test_reopen_endpoint_cannot_transition_non_resolved_issue(self):
        new_issue = self._make_issue(author=self.student, status=Issue.Status.NEW)
        for user in (self.student, self.staff):
            self.client.force_login(user)
            resp = self.client.post(
                reverse("campus_issues:reopen", args=[new_issue.pk]),
                {"comment": "Should not work"},
            )
            self.assertRedirects(
                resp, reverse("campus_issues:detail", args=[new_issue.pk])
            )
            new_issue.refresh_from_db()
            self.assertEqual(new_issue.status, Issue.Status.NEW)

    def test_validate_sets_gravity_confirmed_and_awards_points_once(self):
        issue = self._make_issue(status=Issue.Status.NEW)
        with patch("apps.campus_issues.services.award_points") as mock_pts:
            transition_issue(
                issue_id=issue.pk,
                new_status=Issue.Status.VALIDATED,
                actor=self.staff,
                gravity=4,
            )
            with self.assertRaises(ValidationError):
                transition_issue(
                    issue_id=issue.pk,
                    new_status=Issue.Status.VALIDATED,
                    actor=self.staff,
                    gravity=4,
                )
        issue.refresh_from_db()
        self.assertEqual(issue.gravity, 4)
        self.assertTrue(issue.gravity_confirmed)
        mock_pts.assert_called_once_with(self.student, "issue_validated", issue)

    def test_rejection_requires_reason_and_abusive_checkbox_triggers_penalty(self):
        issue1 = self._make_issue(title="Ordinary reject")
        with self.assertRaises(ValidationError):
            transition_issue(
                issue_id=issue1.pk,
                new_status=Issue.Status.REJECTED,
                actor=self.staff,
                comment="   ",
            )

        with patch("apps.campus_issues.services.award_points") as mock_pts:
            transition_issue(
                issue_id=issue1.pk,
                new_status=Issue.Status.REJECTED,
                actor=self.staff,
                comment="Hors périmètre",
                is_abusive=False,
            )
        mock_pts.assert_not_called()

        issue2 = self._make_issue(title="Abusive reject")
        with patch("apps.campus_issues.services.award_points") as mock_pts:
            transition_issue(
                issue_id=issue2.pk,
                new_status=Issue.Status.REJECTED,
                actor=self.staff,
                comment="Faux signalement répété",
                is_abusive=True,
            )
        mock_pts.assert_called_once_with(
            self.student, "issue_rejected_abuse", issue2
        )

    def test_duplicate_rules_and_parent_protection(self):
        original = self._make_issue(title="Original")
        rejected = self._make_issue(title="Rejected", status=Issue.Status.REJECTED)
        existing_dup = self._make_issue(title="Already dup", status=Issue.Status.DUPLICATE)
        candidate = self._make_issue(title="Candidate")

        # Cannot target None, self, REJECTED, or DUPLICATE
        for target_id in (None, candidate.pk, rejected.pk, existing_dup.pk):
            with self.subTest(target_id=target_id):
                with self.assertRaises(ValidationError):
                    transition_issue(
                        issue_id=candidate.pk,
                        new_status=Issue.Status.DUPLICATE,
                        actor=self.staff,
                        duplicate_of_id=target_id,
                    )

        # Valid duplicate link
        transition_issue(
            issue_id=candidate.pk,
            new_status=Issue.Status.DUPLICATE,
            actor=self.staff,
            duplicate_of_id=original.pk,
        )
        candidate.refresh_from_db()
        self.assertEqual(candidate.status, Issue.Status.DUPLICATE)
        self.assertEqual(candidate.duplicate_of, original)

        # Original now has a duplicate pointing to it -> cannot become REJECTED or DUPLICATE
        another = self._make_issue(title="Another")
        with self.assertRaises(ValidationError):
            transition_issue(
                issue_id=original.pk,
                new_status=Issue.Status.REJECTED,
                actor=self.staff,
                comment="Should fail",
            )
        with self.assertRaises(ValidationError):
            transition_issue(
                issue_id=original.pk,
                new_status=Issue.Status.DUPLICATE,
                actor=self.staff,
                duplicate_of_id=another.pk,
            )

        # Detail view for staff hides Reject and Duplicate buttons on original
        self.client.force_login(self.staff)
        detail = self.client.get(reverse("campus_issues:detail", args=[original.pk]))
        self.assertFalse(detail.context["can_reject"])
        self.assertFalse(detail.context["can_mark_duplicate"])
        self.assertTrue(detail.context["can_validate"])

    def test_reopen_requires_comment_and_respects_7_day_boundary(self):
        just_before = self._make_issue(
            status=Issue.Status.RESOLVED,
            resolved_at=timezone.now() - timedelta(days=6, hours=23, minutes=59),
            title="Just before",
        )
        with self.assertRaises(ValidationError):
            transition_issue(
                issue_id=just_before.pk,
                new_status=Issue.Status.IN_PROGRESS,
                actor=self.student,
                comment="",
            )

        transition_issue(
            issue_id=just_before.pk,
            new_status=Issue.Status.IN_PROGRESS,
            actor=self.student,
            comment="Toujours en panne.",
        )
        just_before.refresh_from_db()
        self.assertEqual(just_before.status, Issue.Status.IN_PROGRESS)
        self.assertIsNone(just_before.resolved_at)

        just_after = self._make_issue(
            status=Issue.Status.RESOLVED,
            resolved_at=timezone.now() - timedelta(days=7, minutes=1),
            title="Just after",
        )
        with self.assertRaises(ValidationError):
            transition_issue(
                issue_id=just_after.pk,
                new_status=Issue.Status.IN_PROGRESS,
                actor=self.student,
                comment="Trop tard.",
            )
        just_after.refresh_from_db()
        self.assertEqual(just_after.status, Issue.Status.RESOLVED)

        self.client.force_login(self.student)
        detail = self.client.get(reverse("campus_issues:detail", args=[just_after.pk]))
        self.assertFalse(detail.context["can_reopen"])

    def test_close_requires_more_than_7_days_for_staff_and_hides_button(self):
        just_before = self._make_issue(
            status=Issue.Status.RESOLVED,
            resolved_at=timezone.now() - timedelta(days=6, hours=23, minutes=59),
            title="Close too early",
        )
        self.client.force_login(self.staff)
        detail_before = self.client.get(reverse("campus_issues:detail", args=[just_before.pk]))
        self.assertFalse(detail_before.context["can_close"])
        self.assertNotContains(detail_before, "Fermer définitivement")

        with self.assertRaises(ValidationError):
            transition_issue(
                issue_id=just_before.pk,
                new_status=Issue.Status.CLOSED,
                actor=self.staff,
            )
        just_before.refresh_from_db()
        self.assertEqual(just_before.status, Issue.Status.RESOLVED)

        just_after = self._make_issue(
            status=Issue.Status.RESOLVED,
            resolved_at=timezone.now() - timedelta(days=7, minutes=1),
            title="Close allowed",
        )
        detail_after = self.client.get(reverse("campus_issues:detail", args=[just_after.pk]))
        self.assertTrue(detail_after.context["can_close"])
        self.assertContains(detail_after, "Fermer définitivement")

        transition_issue(
            issue_id=just_after.pk,
            new_status=Issue.Status.CLOSED,
            actor=self.staff,
        )
        just_after.refresh_from_db()
        self.assertEqual(just_after.status, Issue.Status.CLOSED)

    def test_close_resolved_issues_command_is_idempotent(self):
        old_issue = self._make_issue(
            status=Issue.Status.RESOLVED,
            resolved_at=timezone.now() - timedelta(days=7, minutes=5),
            title="Old resolved",
        )
        recent_issue = self._make_issue(
            status=Issue.Status.RESOLVED,
            resolved_at=timezone.now() - timedelta(days=6, hours=23, minutes=55),
            title="Recent resolved",
        )

        out1 = StringIO()
        call_command("close_resolved_issues", stdout=out1)
        old_issue.refresh_from_db()
        recent_issue.refresh_from_db()
        self.assertEqual(old_issue.status, Issue.Status.CLOSED)
        self.assertEqual(recent_issue.status, Issue.Status.RESOLVED)

        last_hist = old_issue.history.first()
        self.assertEqual(last_hist.old_status, Issue.Status.RESOLVED)
        self.assertEqual(last_hist.new_status, Issue.Status.CLOSED)
        self.assertIsNone(last_hist.actor)
        self.assertEqual(Notification.objects.filter(recipient=self.student).count(), 1)

        # Second run changes nothing
        out2 = StringIO()
        call_command("close_resolved_issues", stdout=out2)
        self.assertEqual(old_issue.history.count(), 2)
        self.assertEqual(Notification.objects.filter(recipient=self.student).count(), 1)
        self.assertIn("0 signalement(s) fermé(s).", out2.getvalue())

    def test_transition_rolls_back_on_history_notification_or_points_failure(self):
        for target_mock in (
            "apps.campus_issues.services.IssueHistory.objects.create",
            "apps.campus_issues.services.notify",
            "apps.campus_issues.services.award_points",
        ):
            with self.subTest(failing=target_mock):
                issue = self._make_issue(title=f"Rollback {target_mock}")
                hist_before = issue.history.count()
                notif_before = Notification.objects.count()
                with patch(target_mock, side_effect=RuntimeError("boom")):
                    with self.assertRaises(RuntimeError):
                        transition_issue(
                            issue_id=issue.pk,
                            new_status=Issue.Status.VALIDATED,
                            actor=self.staff,
                            gravity=4,
                        )
                issue.refresh_from_db()
                self.assertEqual(issue.status, Issue.Status.NEW)
                self.assertEqual(issue.gravity, 2)
                self.assertFalse(issue.gravity_confirmed)
                self.assertEqual(issue.history.count(), hist_before)
                self.assertEqual(Notification.objects.count(), notif_before)

    def test_stale_page_validates_against_locked_db_status(self):
        issue = self._make_issue(status=Issue.Status.NEW)
        # Simulate another staff member validating first while first staff page is stale
        Issue.objects.filter(pk=issue.pk).update(status=Issue.Status.VALIDATED)
        # In-memory object still thinks it's NEW
        self.assertEqual(issue.status, Issue.Status.NEW)
        with self.assertRaises(ValidationError):
            transition_issue(
                issue_id=issue.pk,
                new_status=Issue.Status.REJECTED,
                actor=self.staff,
                comment="Stale rejection",
            )
        issue.refresh_from_db()
        self.assertEqual(issue.status, Issue.Status.VALIDATED)

    def test_detail_page_shows_only_valid_transitions(self):
        issue = self._make_issue(status=Issue.Status.NEW)
        self.client.force_login(self.staff)
        resp = self.client.get(reverse("campus_issues:detail", args=[issue.pk]))
        self.assertTrue(resp.context["can_validate"])
        self.assertTrue(resp.context["can_reject"])
        self.assertTrue(resp.context["can_mark_duplicate"])
        self.assertFalse(resp.context["can_start"])
        self.assertFalse(resp.context["can_resolve"])
        self.assertFalse(resp.context["can_close"])
        self.assertFalse(resp.context["can_reopen"])

        self.client.force_login(self.student)
        resp_student = self.client.get(reverse("campus_issues:detail", args=[issue.pk]))
        self.assertFalse(resp_student.context["can_validate"])
        self.assertFalse(resp_student.context["can_reject"])
        self.assertFalse(resp_student.context["can_mark_duplicate"])
        self.assertNotContains(resp_student, "Actions disponibles")


class PriorityScoreAndSortingTests(CampusIssuesBaseTestCase):
    def _create_issue_at(
        self,
        *,
        title="Issue",
        category=None,
        location=None,
        gravity=2,
        status=Issue.Status.NEW,
        created_at=None,
        resolved_at=None,
        author=None,
    ):
        issue = create_issue(
            author=author or self.student,
            title=title,
            description="Description",
            category=category or self.cat_wifi,
            location=location or self.loc_a,
            gravity=gravity,
        )
        updates = {"status": status}
        if created_at is not None:
            updates["created_at"] = created_at
        if resolved_at is not None:
            updates["resolved_at"] = resolved_at
        Issue.objects.filter(pk=issue.pk).update(**updates)
        issue.refresh_from_db()
        return issue

    def test_required_score_example_55_elevated(self):
        now = timezone.now()
        issue = self._create_issue_at(
            title="Main issue",
            gravity=3,
            created_at=now - timedelta(days=5),
        )
        # 12 supports
        for i in range(12):
            supporter = User.objects.create_user(
                email=f"sup{i}@univ.example",
                password="StrongPassword123!",
                first_name="Sup",
                last_name=str(i),
            )
            IssueSupport.objects.create(issue=issue, student=supporter)
        # 2 similar issues (same category AND location, last 30 days)
        self._create_issue_at(
            title="Sim 1",
            created_at=now - timedelta(days=2),
        )
        self._create_issue_at(
            title="Sim 2",
            status=Issue.Status.DUPLICATE,
            created_at=now - timedelta(days=1),
        )

        info = compute_issue_priority(issue, now=now)
        self.assertEqual(info.gravity_points, 30)
        self.assertEqual(info.support_points, 12)
        self.assertEqual(info.frequency_points, 8)
        self.assertEqual(info.age_points, 5)
        self.assertEqual(info.score, 55)
        self.assertEqual(info.level_label, "Élevé")
        self.assertEqual(info.delay_label, "5 jours")
        self.assertEqual(info.target_date, issue.created_at + timedelta(days=5))

    def test_all_caps_and_age_stops_at_resolved_at(self):
        now = timezone.now()
        issue = self._create_issue_at(
            title="Capped issue",
            gravity=3,
            status=Issue.Status.RESOLVED,
            created_at=now - timedelta(days=25),
            resolved_at=now - timedelta(days=21),  # 4 full days of age
        )
        info_supports_cap = compute_issue_priority(
            issue, support_count=35, similar_count=7, now=now
        )
        self.assertEqual(info_supports_cap.support_points, 30)
        self.assertEqual(info_supports_cap.frequency_points, 20)
        self.assertEqual(info_supports_cap.age_points, 4)
        self.assertEqual(info_supports_cap.score, 30 + 30 + 20 + 4)

        # Unresolved issue aged 25 days caps age at 10
        unresolved = self._create_issue_at(
            title="Old unresolved",
            gravity=1,
            created_at=now - timedelta(days=25),
        )
        info_age_cap = compute_issue_priority(
            unresolved, support_count=0, similar_count=0, now=now
        )
        self.assertEqual(info_age_cap.age_points, 10)

    def test_frequency_R_excludes_self_rejected_old_and_other_pairs_includes_duplicate(self):
        now = timezone.now()
        main = self._create_issue_at(
            title="Main",
            category=self.cat_wifi,
            location=self.loc_a,
            created_at=now - timedelta(days=3),
        )
        # Counted: same cat + loc, within 30 days, non-rejected (including DUPLICATE)
        self._create_issue_at(
            title="Counted active",
            category=self.cat_wifi,
            location=self.loc_a,
            status=Issue.Status.VALIDATED,
            created_at=now - timedelta(days=10),
        )
        self._create_issue_at(
            title="Counted duplicate",
            category=self.cat_wifi,
            location=self.loc_a,
            status=Issue.Status.DUPLICATE,
            created_at=now - timedelta(days=2),
        )
        # Excluded: REJECTED, > 30 days old, different category, different location
        self._create_issue_at(
            title="Excluded rejected",
            category=self.cat_wifi,
            location=self.loc_a,
            status=Issue.Status.REJECTED,
            created_at=now - timedelta(days=1),
        )
        self._create_issue_at(
            title="Excluded old",
            category=self.cat_wifi,
            location=self.loc_a,
            created_at=now - timedelta(days=31),
        )
        self._create_issue_at(
            title="Excluded diff cat",
            category=self.cat_clean,
            location=self.loc_a,
            created_at=now - timedelta(days=1),
        )
        self._create_issue_at(
            title="Excluded diff loc",
            category=self.cat_wifi,
            location=self.loc_b,
            created_at=now - timedelta(days=1),
        )

        # Verify direct computation AND bulk attach_priorities match identically
        direct = compute_issue_priority(main, support_count=0, now=now)
        self.assertEqual(direct.similar_count, 2)
        self.assertEqual(direct.frequency_points, 8)

        bulk_list = list(Issue.objects.filter(pk=main.pk))
        attach_priorities(bulk_list, now=now)
        self.assertEqual(bulk_list[0].priority.similar_count, 2)
        self.assertEqual(bulk_list[0].priority.frequency_points, 8)

    def test_level_boundaries_and_gravity_4_override(self):
        now = timezone.now()
        issue_g1 = self._create_issue_at(gravity=1, created_at=now)
        # 24 (Faible) vs 25 (Moyen)
        self.assertEqual(compute_issue_priority(issue_g1, support_count=14, similar_count=0, now=now).score, 24)
        self.assertEqual(compute_issue_priority(issue_g1, support_count=14, similar_count=0, now=now).level_label, "Faible")
        self.assertEqual(compute_issue_priority(issue_g1, support_count=15, similar_count=0, now=now).score, 25)
        self.assertEqual(compute_issue_priority(issue_g1, support_count=15, similar_count=0, now=now).level_label, "Moyen")

        issue_g2 = self._create_issue_at(gravity=2, created_at=now)
        # 44 (Moyen) vs 45 (Élevé)
        self.assertEqual(compute_issue_priority(issue_g2, support_count=24, similar_count=0, now=now).score, 44)
        self.assertEqual(compute_issue_priority(issue_g2, support_count=24, similar_count=0, now=now).level_label, "Moyen")
        self.assertEqual(compute_issue_priority(issue_g2, support_count=25, similar_count=0, now=now).score, 45)
        self.assertEqual(compute_issue_priority(issue_g2, support_count=25, similar_count=0, now=now).level_label, "Élevé")

        issue_g3 = self._create_issue_at(gravity=3, created_at=now)
        # 69 (Élevé) vs 70 (Critique)
        self.assertEqual(compute_issue_priority(issue_g3, support_count=29, similar_count=2, now=now).score, 67)
        # 30 + 30 + 8 + 1 = 69 vs age 2 = 70
        older_69 = self._create_issue_at(gravity=3, created_at=now - timedelta(days=1))
        older_70 = self._create_issue_at(gravity=3, created_at=now - timedelta(days=2))
        self.assertEqual(compute_issue_priority(older_69, support_count=30, similar_count=2, now=now).score, 69)
        self.assertEqual(compute_issue_priority(older_69, support_count=30, similar_count=2, now=now).level_label, "Élevé")
        self.assertEqual(compute_issue_priority(older_70, support_count=30, similar_count=2, now=now).score, 70)
        self.assertEqual(compute_issue_priority(older_70, support_count=30, similar_count=2, now=now).level_label, "Critique")

        # Gravity 4 override even with low score (40)
        issue_g4 = self._create_issue_at(gravity=4, category=self.cat_clean, location=self.loc_b, created_at=now)
        info_g4 = compute_issue_priority(issue_g4, support_count=0, similar_count=0, now=now)
        self.assertEqual(info_g4.score, 40)
        self.assertEqual(info_g4.level_label, "Critique")
        self.assertEqual(info_g4.delay_label, "48 h")
        self.assertTrue(info_g4.forced_critical)

    def test_staff_priority_sort_orders_whole_list_before_pagination_and_students_cannot_sort(self):
        now = timezone.now()
        # Create 22 low-priority filler issues created most recently (so they'd dominate page 1 by default)
        for i in range(22):
            self._create_issue_at(
                title=f"Filler {i}",
                category=self.cat_clean,
                location=self.loc_b,
                gravity=1,
                created_at=now - timedelta(minutes=i),
            )
        # Old gravity-4 issue (score lower than g3+supports, but MUST come FIRST)
        g4_old = self._create_issue_at(
            title="G4 oldest",
            category=self.cat_wifi,
            location=self.loc_a,
            gravity=4,
            created_at=now - timedelta(days=2),
        )
        # Newer gravity-4 issue (same score, newer than g4_old -> second)
        g4_new = self._create_issue_at(
            title="G4 newer",
            category=self.cat_wifi,
            location=self.loc_a,
            gravity=4,
            created_at=now - timedelta(days=2) + timedelta(hours=1),
        )
        # Gravity-3 issue with high support count (score higher than g4, MUST come AFTER g4)
        g3_high = self._create_issue_at(
            title="G3 high score",
            category=self.cat_wifi,
            location=self.loc_a,
            gravity=3,
            created_at=now - timedelta(days=1),
        )
        for i in range(25):
            sup = User.objects.create_user(
                email=f"sort_sup_{i}@univ.example",
                password="StrongPassword123!",
                first_name="S",
                last_name=str(i),
            )
            IssueSupport.objects.create(issue=g3_high, student=sup)

        self.client.force_login(self.staff)
        resp_staff = self.client.get(reverse("campus_issues:list"), {"sort": "priority"})
        self.assertEqual(resp_staff.status_code, 200)
        ordered = [item.pk for item in resp_staff.context["page_obj"].object_list[:3]]
        self.assertEqual(ordered, [g4_old.pk, g4_new.pk, g3_high.pk])
        self.assertContains(resp_staff, "sort=priority")

        # Student attempting ?sort=priority stays on default recent order
        self.client.force_login(self.student)
        resp_student = self.client.get(reverse("campus_issues:list"), {"sort": "priority"})
        self.assertEqual(resp_student.status_code, 200)
        self.assertNotIn(g4_old.pk, [item.pk for item in resp_student.context["page_obj"].object_list])

    def test_resolved_gravity_4_ranks_below_open_low_priority_issue(self):
        now = timezone.now()
        resolved_g4 = self._create_issue_at(
            title="Resolved critical",
            category=self.cat_wifi,
            location=self.loc_a,
            gravity=4,
            status=Issue.Status.RESOLVED,
            created_at=now - timedelta(days=5),
            resolved_at=now - timedelta(days=1),
        )
        open_low = self._create_issue_at(
            title="Open low priority",
            category=self.cat_clean,
            location=self.loc_b,
            gravity=1,
            status=Issue.Status.NEW,
            created_at=now,
        )
        closed_g4 = self._create_issue_at(
            title="Closed critical",
            category=self.cat_wifi,
            location=self.loc_a,
            gravity=4,
            status=Issue.Status.CLOSED,
            created_at=now - timedelta(days=12),
            resolved_at=now - timedelta(days=10),
        )

        self.client.force_login(self.staff)
        resp = self.client.get(reverse("campus_issues:list"), {"sort": "priority"})
        self.assertEqual(resp.status_code, 200)
        ordered_ids = [item.pk for item in resp.context["page_obj"].object_list]
        # open_low (open, g1, score 10) ranks first; then resolved_g4 (age 4d, score 48) > closed_g4 (age 2d, score 46)
        self.assertEqual(ordered_ids, [open_low.pk, resolved_g4.pk, closed_g4.pk])

    def test_priority_sort_has_constant_query_count(self):
        for i in range(3):
            self._create_issue_at(
                title=f"Small {i}",
                category=self.cat_wifi if i % 2 else self.cat_clean,
                location=self.loc_a if i % 2 else self.loc_b,
                gravity=(i % 4) + 1,
            )

        self.client.force_login(self.staff)
        url = reverse("campus_issues:list") + "?sort=priority"
        self.client.get(url)  # warm up

        with CaptureQueriesContext(connection) as ctx_small:
            r1 = self.client.get(url)
        self.assertEqual(r1.status_code, 200)

        for i in range(3, 25):
            self._create_issue_at(
                title=f"Large {i}",
                category=self.cat_wifi if i % 2 else self.cat_clean,
                location=self.loc_a if i % 2 else self.loc_b,
                gravity=(i % 4) + 1,
            )

        with CaptureQueriesContext(connection) as ctx_large:
            r2 = self.client.get(url)
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(len(r2.context["page_obj"].object_list), 20)
        self.assertEqual(len(ctx_small.captured_queries), len(ctx_large.captured_queries))


class ParticipationTests(CampusIssuesBaseTestCase):
    def _make_issue(self, *, author=None, status=Issue.Status.NEW):
        issue = create_issue(
            author=author or self.student,
            title="Participation issue",
            description="Details",
            category=self.cat_wifi,
            location=self.loc_a,
            gravity=2,
        )
        if status != Issue.Status.NEW:
            Issue.objects.filter(pk=issue.pk).update(
                status=status,
                resolved_at=timezone.now() if status in (Issue.Status.RESOLVED, Issue.Status.CLOSED) else None,
            )
            issue.refresh_from_db()
        return issue

    def test_support_rules_and_idempotent_double_click(self):
        issue = self._make_issue(status=Issue.Status.NEW)
        url = reverse("campus_issues:support", args=[issue.pk])

        # GET -> 405
        self.client.force_login(self.other_student)
        self.assertEqual(self.client.get(url).status_code, 405)

        # Author, STAFF, SUPERADMIN -> 403
        for blocked in (self.student, self.staff, self.superuser):
            self.client.force_login(blocked)
            self.assertEqual(self.client.post(url).status_code, 403)

        # Allowed in NEW, VALIDATED, IN_PROGRESS
        for status in (Issue.Status.NEW, Issue.Status.VALIDATED, Issue.Status.IN_PROGRESS):
            it = self._make_issue(status=status)
            self.client.force_login(self.other_student)
            self.assertRedirects(
                self.client.post(reverse("campus_issues:support", args=[it.pk])),
                reverse("campus_issues:detail", args=[it.pk]),
            )
            # Double click changes nothing and raises no error
            self.assertRedirects(
                self.client.post(reverse("campus_issues:support", args=[it.pk])),
                reverse("campus_issues:detail", args=[it.pk]),
            )
            self.assertEqual(it.supports.count(), 1)

        # Disallowed in RESOLVED, CLOSED, REJECTED, DUPLICATE
        for status in (
            Issue.Status.RESOLVED,
            Issue.Status.CLOSED,
            Issue.Status.REJECTED,
            Issue.Status.DUPLICATE,
        ):
            it = self._make_issue(status=status)
            with self.assertRaises(ValidationError):
                support_issue(issue_id=it.pk, user=self.club_manager)
            self.assertEqual(it.supports.count(), 0)

    def test_comment_permissions_and_staff_notification(self):
        issue = self._make_issue(author=self.student)
        url = reverse("campus_issues:comment", args=[issue.pk])

        self.client.force_login(self.student)
        self.assertEqual(self.client.get(url).status_code, 405)

        # Other student -> 403
        self.client.force_login(self.other_student)
        self.assertEqual(self.client.post(url, {"text": "Intrusion"}).status_code, 403)

        # Author comment allowed, no notification to self
        notif_before = Notification.objects.filter(recipient=self.student).count()
        self.client.force_login(self.student)
        self.assertRedirects(
            self.client.post(url, {"text": "Précision de l'auteur."}),
            reverse("campus_issues:detail", args=[issue.pk]),
        )
        self.assertEqual(Notification.objects.filter(recipient=self.student).count(), notif_before)

        # Empty comment rejected
        with self.assertRaises(ValidationError):
            add_comment(issue_id=issue.pk, author=self.staff, text="   ")

        # Staff comment allowed and notifies author
        self.client.force_login(self.staff)
        self.assertRedirects(
            self.client.post(url, {"text": "Un technicien arrive demain."}),
            reverse("campus_issues:detail", args=[issue.pk]),
        )
        self.assertEqual(Notification.objects.filter(recipient=self.student).count(), notif_before + 1)
        self.assertEqual(issue.comments.count(), 2)

    def test_feedback_permissions_statuses_range_and_update(self):
        issue_new = self._make_issue(status=Issue.Status.NEW)
        with self.assertRaises(ValidationError):
            submit_feedback(issue_id=issue_new.pk, user=self.student, rating=5)

        issue = self._make_issue(status=Issue.Status.RESOLVED)
        url = reverse("campus_issues:feedback", args=[issue.pk])

        self.client.force_login(self.student)
        self.assertEqual(self.client.get(url).status_code, 405)

        # Other student, STAFF, SUPERADMIN -> 403
        for blocked in (self.other_student, self.staff, self.superuser):
            self.client.force_login(blocked)
            self.assertEqual(self.client.post(url, {"rating": 4}).status_code, 403)

        # Invalid ratings rejected
        for bad_rating in (0, 6, "abc", None):
            with self.assertRaises(ValidationError):
                submit_feedback(issue_id=issue.pk, user=self.student, rating=bad_rating)

        # Author submits rating, then updates the single record
        self.client.force_login(self.student)
        self.assertRedirects(
            self.client.post(url, {"rating": 3}),
            reverse("campus_issues:detail", args=[issue.pk]),
        )
        self.assertEqual(Feedback.objects.filter(issue=issue).count(), 1)
        self.assertEqual(issue.feedback.rating, 3)

        self.assertRedirects(
            self.client.post(url, {"rating": 5}),
            reverse("campus_issues:detail", args=[issue.pk]),
        )
        self.assertEqual(Feedback.objects.filter(issue=issue).count(), 1)
        issue.refresh_from_db()
        self.assertEqual(issue.feedback.rating, 5)

        # Also works in CLOSED
        closed = self._make_issue(status=Issue.Status.CLOSED)
        fb, created = submit_feedback(issue_id=closed.pk, user=self.student, rating=4)
        self.assertTrue(created)
        self.assertEqual(fb.rating, 4)


class SeedDemoAndErrorPagesTests(TestCase):
    @override_settings(DEBUG=False)
    def test_seed_demo_refuses_when_debug_is_false(self):
        with self.assertRaises(CommandError):
            call_command("seed_demo", stdout=StringIO())

    @override_settings(DEBUG=True)
    def test_seed_demo_is_idempotent_and_covers_all_roles_statuses_and_features(self):
        call_command("seed_demo", stdout=StringIO())
        roles = set(User.objects.values_list("role", flat=True))
        self.assertEqual(
            roles,
            {
                User.Role.SUPERADMIN,
                User.Role.STAFF,
                User.Role.CLUB_MANAGER,
                User.Role.STUDENT,
            },
        )
        statuses = set(Issue.objects.values_list("status", flat=True))
        self.assertEqual(statuses, {choice.value for choice in Issue.Status})
        self.assertTrue(Issue.objects.filter(duplicate_of__isnull=False).exists())
        self.assertTrue(IssueSupport.objects.exists())
        self.assertTrue(IssueComment.objects.exists())
        self.assertTrue(Feedback.objects.exists())
        self.assertTrue(IssueHistory.objects.filter(actor__isnull=True).exists())

        counts_after_first = (
            User.objects.count(),
            Category.objects.count(),
            Location.objects.count(),
            Issue.objects.count(),
            IssueHistory.objects.count(),
            IssueSupport.objects.count(),
            IssueComment.objects.count(),
            Feedback.objects.count(),
            Notification.objects.count(),
        )

        # Second run changes nothing
        call_command("seed_demo", stdout=StringIO())
        counts_after_second = (
            User.objects.count(),
            Category.objects.count(),
            Location.objects.count(),
            Issue.objects.count(),
            IssueHistory.objects.count(),
            IssueSupport.objects.count(),
            IssueComment.objects.count(),
            Feedback.objects.count(),
            Notification.objects.count(),
        )
        self.assertEqual(counts_after_first, counts_after_second)

    @override_settings(DEBUG=False, ALLOWED_HOSTS=["testserver"])
    def test_custom_french_403_and_404_pages_render(self):
        resp_404 = self.client.get("/page-inexistante/")
        self.assertEqual(resp_404.status_code, 404)
        self.assertTemplateUsed(resp_404, "404.html")
        self.assertContains(resp_404, "Page introuvable", status_code=404)

        staff = User.objects.create_user(
            email="errstaff@univ.example",
            password="StrongPassword123!",
            first_name="Staff",
            last_name="Err",
            role=User.Role.STAFF,
        )
        self.client.force_login(staff)
        resp_403 = self.client.get(reverse("campus_issues:create"))
        self.assertEqual(resp_403.status_code, 403)
        self.assertTemplateUsed(resp_403, "403.html")
        self.assertContains(resp_403, "Accès refusé", status_code=403)
