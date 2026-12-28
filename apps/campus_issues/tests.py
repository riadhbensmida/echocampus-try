import io
import shutil
import tempfile
from unittest.mock import patch

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, connection, transaction
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from PIL import Image

from .models import (
    Category,
    Feedback,
    Issue,
    IssueComment,
    IssueHistory,
    IssueSupport,
    Location,
)
from .services import create_issue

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
