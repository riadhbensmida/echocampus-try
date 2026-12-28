import io
import shutil
import tempfile

from django.contrib import admin
from django.contrib.auth import authenticate, get_user_model
from django.core import mail
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from django.http import HttpResponse
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.views import View
from PIL import Image

from .forms import UserAdminChangeForm, UserAdminCreationForm
from .models import Notification
from .permissions import RoleRequiredMixin, is_staff_role, role_required
from .services import is_allowed_email_domain, notify

User = get_user_model()


def _make_image_file(name="avatar.png", fmt="PNG", size=(10, 10)):
    buffer = io.BytesIO()
    image = Image.new("RGB", size, color=(30, 120, 200))
    image.save(buffer, format=fmt)
    buffer.seek(0)
    content_type = f"image/{'jpeg' if fmt == 'JPEG' else fmt.lower()}"
    return SimpleUploadedFile(name, buffer.read(), content_type=content_type)


class UserModelTests(TestCase):
    def test_create_user_lowercases_full_email_and_defaults_to_student(self):
        user = User.objects.create_user(
            email="  Alice.Dupont@Univ.Example  ",
            password="StrongPassword123!",
            first_name="Alice",
            last_name="Dupont",
        )
        self.assertEqual(user.email, "alice.dupont@univ.example")
        self.assertEqual(user.role, User.Role.STUDENT)
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)
        self.assertIsNone(user.username)
        self.assertTrue(user.check_password("StrongPassword123!"))

    def test_create_user_requires_email(self):
        with self.assertRaises(ValueError):
            User.objects.create_user(
                email="",
                password="StrongPassword123!",
                first_name="Alice",
                last_name="Dupont",
            )

    def test_create_superuser_sets_flags_and_superadmin_role(self):
        admin_user = User.objects.create_superuser(
            email="Admin.User@Univ.Example",
            password="StrongPassword123!",
            first_name="Admin",
            last_name="Echo",
        )
        self.assertEqual(admin_user.email, "admin.user@univ.example")
        self.assertTrue(admin_user.is_staff)
        self.assertTrue(admin_user.is_superuser)
        self.assertEqual(admin_user.role, User.Role.SUPERADMIN)

    def test_create_superuser_rejects_invalid_flags_or_role(self):
        with self.assertRaises(ValueError):
            User.objects.create_superuser(
                email="admin1@univ.example",
                password="StrongPassword123!",
                first_name="Admin",
                last_name="One",
                is_staff=False,
            )
        with self.assertRaises(ValueError):
            User.objects.create_superuser(
                email="admin2@univ.example",
                password="StrongPassword123!",
                first_name="Admin",
                last_name="Two",
                is_superuser=False,
            )
        with self.assertRaises(ValueError):
            User.objects.create_superuser(
                email="admin3@univ.example",
                password="StrongPassword123!",
                first_name="Admin",
                last_name="Three",
                role=User.Role.STAFF,
            )

    def test_role_and_is_superuser_consistency_enforced_in_clean_and_save(self):
        non_super = User(
            email="fake-super@univ.example",
            first_name="Fake",
            last_name="Super",
            role=User.Role.SUPERADMIN,
            is_superuser=False,
        )
        non_super.set_password("StrongPassword123!")
        with self.assertRaises(ValidationError) as ctx:
            non_super.full_clean()
        self.assertIn("role", ctx.exception.message_dict)
        with self.assertRaises(ValidationError):
            non_super.save()

        mismatched_super = User(
            email="bad-super@univ.example",
            first_name="Bad",
            last_name="Super",
            role=User.Role.STAFF,
            is_staff=True,
            is_superuser=True,
        )
        mismatched_super.set_password("StrongPassword123!")
        with self.assertRaises(ValidationError) as ctx:
            mismatched_super.full_clean()
        self.assertIn("role", ctx.exception.message_dict)
        with self.assertRaises(ValidationError):
            mismatched_super.save()

    def test_clean_and_save_lowercase_email(self):
        user = User(
            email="Bob.Martin@Univ.Example",
            first_name="Bob",
            last_name="Martin",
        )
        user.set_password("StrongPassword123!")
        user.full_clean()
        self.assertEqual(user.email, "bob.martin@univ.example")

        user.email = "BOB.MARTIN@UNIV.EXAMPLE"
        user.save()
        user.refresh_from_db()
        self.assertEqual(user.email, "bob.martin@univ.example")

    def test_login_with_uppercase_email(self):
        User.objects.create_user(
            email="alice@univ.example",
            password="StrongPassword123!",
            first_name="Alice",
            last_name="Dupont",
        )
        user = authenticate(
            email="ALICE@UNIV.EXAMPLE",
            password="StrongPassword123!",
        )
        self.assertIsNotNone(user)
        self.assertEqual(user.email, "alice@univ.example")

        self.assertTrue(
            self.client.login(
                email="Alice@UNIV.example",
                password="StrongPassword123!",
            )
        )

    def test_reject_duplicate_email_differing_only_by_case_in_db(self):
        User.objects.create_user(
            email="alice@univ.example",
            password="StrongPassword123!",
            first_name="Alice",
            last_name="Dupont",
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                User.objects.create_user(
                    email="ALICE@UNIV.EXAMPLE",
                    password="AnotherPassword123!",
                    first_name="Alice",
                    last_name="Clone",
                )

    def test_reject_duplicate_email_differing_only_by_case_in_full_clean(self):
        User.objects.create_user(
            email="alice@univ.example",
            password="StrongPassword123!",
            first_name="Alice",
            last_name="Dupont",
        )
        duplicate = User(
            email="ALICE@UNIV.EXAMPLE",
            first_name="Alice",
            last_name="Clone",
        )
        duplicate.set_password("AnotherPassword123!")
        with self.assertRaises(ValidationError) as ctx:
            duplicate.full_clean()
        self.assertIn("email", ctx.exception.message_dict)

    def test_first_name_and_last_name_required(self):
        user = User(email="noname@univ.example", first_name="", last_name="")
        user.set_password("StrongPassword123!")
        with self.assertRaises(ValidationError) as ctx:
            user.full_clean()
        self.assertIn("first_name", ctx.exception.message_dict)
        self.assertIn("last_name", ctx.exception.message_dict)

    def test_level_choices_validation(self):
        user = User(
            email="student@univ.example",
            first_name="Salma",
            last_name="Ben Ali",
            level="ING2",
            program="Génie Logiciel",
        )
        user.set_password("StrongPassword123!")
        user.full_clean()

        user.level = "INVALID"
        with self.assertRaises(ValidationError) as ctx:
            user.full_clean()
        self.assertIn("level", ctx.exception.message_dict)

    def test_required_fields_configuration(self):
        self.assertEqual(User.USERNAME_FIELD, "email")
        self.assertEqual(User.REQUIRED_FIELDS, ["first_name", "last_name"])


@override_settings(ALLOWED_EMAIL_DOMAINS=["univ.example", "etudiant.univ.example"])
class RegistrationAndAuthTests(TestCase):
    def test_allowed_email_domain_matching(self):
        self.assertTrue(is_allowed_email_domain("alice@univ.example"))
        self.assertTrue(is_allowed_email_domain("ALICE@UNIV.EXAMPLE"))
        self.assertTrue(is_allowed_email_domain("bob@Etudiant.Univ.Example"))

        for rejected in (
            "alice@gmail.com",
            "alice@evil-univ.example",
            "alice@univ.example.attacker.com",
            "alice@sub.univ.example",
            "alice@notetudiant.univ.example",
            "alice@univ.example.org",
            "alice@bad@univ.example",
            "invalid-email",
            "",
        ):
            self.assertFalse(is_allowed_email_domain(rejected), f"Should reject {rejected}")

    def test_registration_rejects_lookalike_domains(self):
        for bad_email in (
            "sara@gmail.com",
            "sara@evil-univ.example",
            "sara@univ.example.attacker.com",
            "sara@sub.univ.example",
        ):
            response = self.client.post(
                reverse("accounts:register"),
                {
                    "email": bad_email,
                    "first_name": "Sara",
                    "last_name": "Test",
                    "program": "Informatique",
                    "level": "L2",
                    "password1": "EchoCampus2026!",
                    "password2": "EchoCampus2026!",
                },
            )
            self.assertEqual(response.status_code, 200)
            self.assertFalse(User.objects.filter(email=bad_email.lower()).exists())

    def test_registration_enforces_password_validators(self):
        response = self.client.post(
            reverse("accounts:register"),
            {
                "email": "weak@univ.example",
                "first_name": "Weak",
                "last_name": "Pass",
                "password1": "password",
                "password2": "password",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.filter(email="weak@univ.example").exists())
        self.assertTrue(response.context["form"].errors.get("password2"))

    def test_registration_ignores_role_and_privilege_injection(self):
        response = self.client.post(
            reverse("accounts:register"),
            {
                "email": "Hacker@UNIV.Example",
                "first_name": "Eve",
                "last_name": "Student",
                "program": "Sécurité",
                "level": "M1",
                "role": User.Role.SUPERADMIN,
                "is_staff": "on",
                "is_superuser": "on",
                "password1": "EchoCampus2026!",
                "password2": "EchoCampus2026!",
            },
        )
        self.assertRedirects(response, reverse("accounts:profile"))
        user = User.objects.get(email="hacker@univ.example")
        self.assertEqual(user.role, User.Role.STUDENT)
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)

    def test_registration_rejects_duplicate_case_insensitive_email(self):
        User.objects.create_user(
            email="dup@univ.example",
            password="StrongPassword123!",
            first_name="Dup",
            last_name="One",
        )
        response = self.client.post(
            reverse("accounts:register"),
            {
                "email": "DUP@UNIV.EXAMPLE",
                "first_name": "Dup",
                "last_name": "Two",
                "password1": "EchoCampus2026!",
                "password2": "EchoCampus2026!",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(User.objects.filter(email="dup@univ.example").count(), 1)

    def test_login_page_accepts_uppercase_email_and_logout_requires_post(self):
        User.objects.create_user(
            email="login@univ.example",
            password="StrongPassword123!",
            first_name="Amine",
            last_name="Ben",
        )
        login_response = self.client.post(
            reverse("accounts:login"),
            {"username": "LOGIN@UNIV.EXAMPLE", "password": "StrongPassword123!"},
        )
        self.assertRedirects(login_response, reverse("accounts:profile"))

        get_logout = self.client.get(reverse("accounts:logout"))
        self.assertEqual(get_logout.status_code, 405)

        post_logout = self.client.post(reverse("accounts:logout"))
        self.assertRedirects(post_logout, reverse("home"))

    def test_password_change_and_reset_flow(self):
        user = User.objects.create_user(
            email="reset@univ.example",
            password="OldStrongPassword123!",
            first_name="Youssef",
            last_name="K.",
        )
        self.client.force_login(user)

        change_resp = self.client.post(
            reverse("accounts:password_change"),
            {
                "old_password": "OldStrongPassword123!",
                "new_password1": "NewStrongPassword456!",
                "new_password2": "NewStrongPassword456!",
            },
        )
        self.assertRedirects(change_resp, reverse("accounts:password_change_done"))
        user.refresh_from_db()
        self.assertTrue(user.check_password("NewStrongPassword456!"))

        self.client.logout()
        reset_resp = self.client.post(
            reverse("accounts:password_reset"),
            {"email": "RESET@UNIV.EXAMPLE"},
        )
        self.assertRedirects(reset_resp, reverse("accounts:password_reset_done"))
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("/accounts/reset/", mail.outbox[0].body)


class ProfileTests(TestCase):
    def setUp(self):
        self.temp_media = tempfile.mkdtemp()
        self.student_a = User.objects.create_user(
            email="alice@univ.example",
            password="StrongPassword123!",
            first_name="Alice",
            last_name="A.",
            program="GL",
            level="ING1",
        )
        self.student_b = User.objects.create_user(
            email="bob.secret@univ.example",
            password="StrongPassword123!",
            first_name="Bob",
            last_name="B.",
            program="RT",
            level="L3",
        )
        self.staff_user = User.objects.create_user(
            email="staff@univ.example",
            password="StrongPassword123!",
            first_name="Nadia",
            last_name="Staff",
            role=User.Role.STAFF,
        )

    def tearDown(self):
        shutil.rmtree(self.temp_media, ignore_errors=True)

    def test_profile_requires_login(self):
        for url_name, kwargs in (
            ("accounts:profile", {}),
            ("accounts:profile_edit", {}),
            ("accounts:public_profile", {"pk": self.student_b.pk}),
        ):
            response = self.client.get(reverse(url_name, kwargs=kwargs))
            self.assertEqual(response.status_code, 302)
            self.assertIn(reverse("accounts:login"), response.url)

    def test_other_student_never_sees_email(self):
        self.client.force_login(self.student_a)
        own = self.client.get(reverse("accounts:profile"))
        self.assertContains(own, "alice@univ.example")

        other = self.client.get(
            reverse("accounts:public_profile", args=[self.student_b.pk])
        )
        self.assertEqual(other.status_code, 200)
        self.assertContains(other, "Bob B.")
        self.assertNotContains(other, "bob.secret@univ.example")

    def test_staff_role_can_see_email_on_profile(self):
        self.client.force_login(self.staff_user)
        resp = self.client.get(
            reverse("accounts:public_profile", args=[self.student_b.pk])
        )
        self.assertContains(resp, "bob.secret@univ.example")

    def test_profile_edit_cannot_change_email_or_role(self):
        self.client.force_login(self.student_a)
        with override_settings(MEDIA_ROOT=self.temp_media):
            response = self.client.post(
                reverse("accounts:profile_edit"),
                {
                    "first_name": "Alicia",
                    "last_name": "Updated",
                    "program": "Data Science",
                    "level": "M2",
                    "email": "hacked@univ.example",
                    "role": User.Role.STAFF,
                    "is_staff": "on",
                    "is_superuser": "on",
                    "photo": _make_image_file("valid.png", "PNG"),
                },
            )
        self.assertRedirects(response, reverse("accounts:profile"))
        self.student_a.refresh_from_db()
        self.assertEqual(self.student_a.first_name, "Alicia")
        self.assertEqual(self.student_a.program, "Data Science")
        self.assertEqual(self.student_a.level, "M2")
        self.assertEqual(self.student_a.email, "alice@univ.example")
        self.assertEqual(self.student_a.role, User.Role.STUDENT)
        self.assertFalse(self.student_a.is_staff)
        self.assertFalse(self.student_a.is_superuser)
        self.assertTrue(bool(self.student_a.photo))

    def test_profile_edit_rejects_fake_gif_and_oversized_photos(self):
        self.client.force_login(self.student_a)
        with override_settings(MEDIA_ROOT=self.temp_media):
            fake = SimpleUploadedFile(
                "fake.jpg", b"not an image at all", content_type="image/jpeg"
            )
            resp_fake = self.client.post(
                reverse("accounts:profile_edit"),
                {
                    "first_name": "Alice",
                    "last_name": "A.",
                    "photo": fake,
                },
            )
            self.assertEqual(resp_fake.status_code, 200)
            self.assertIn("photo", resp_fake.context["form"].errors)

            gif = _make_image_file("anim.gif", "GIF")
            resp_gif = self.client.post(
                reverse("accounts:profile_edit"),
                {
                    "first_name": "Alice",
                    "last_name": "A.",
                    "photo": gif,
                },
            )
            self.assertEqual(resp_gif.status_code, 200)
            self.assertIn("photo", resp_gif.context["form"].errors)

            huge = SimpleUploadedFile(
                "big.png",
                b"x" * (5 * 1024 * 1024 + 1),
                content_type="image/png",
            )
            resp_huge = self.client.post(
                reverse("accounts:profile_edit"),
                {
                    "first_name": "Alice",
                    "last_name": "A.",
                    "photo": huge,
                },
            )
            self.assertEqual(resp_huge.status_code, 200)
            self.assertIn("photo", resp_huge.context["form"].errors)


class PermissionsAndAdminTests(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.django_staff_student = User.objects.create_user(
            email="djangostaff@univ.example",
            password="StrongPassword123!",
            first_name="Django",
            last_name="Staff",
            role=User.Role.STUDENT,
            is_staff=True,
        )
        self.uni_staff = User.objects.create_user(
            email="unistaff@univ.example",
            password="StrongPassword123!",
            first_name="Uni",
            last_name="Staff",
            role=User.Role.STAFF,
            is_staff=False,
        )
        self.uni_staff_with_admin_flag = User.objects.create_user(
            email="unistaff2@univ.example",
            password="StrongPassword123!",
            first_name="Uni",
            last_name="Staff2",
            role=User.Role.STAFF,
            is_staff=True,
        )
        self.superuser = User.objects.create_superuser(
            email="super@univ.example",
            password="StrongPassword123!",
            first_name="Super",
            last_name="Admin",
        )

    def test_role_checks_use_role_not_is_staff(self):
        self.assertFalse(is_staff_role(self.django_staff_student))
        self.assertTrue(is_staff_role(self.uni_staff))

        @role_required(User.Role.STAFF, User.Role.SUPERADMIN)
        def protected_view(request):
            return HttpResponse("ok")

        req_student = self.factory.get("/")
        req_student.user = self.django_staff_student
        with self.assertRaises(PermissionDenied):
            protected_view(req_student)

        req_staff = self.factory.get("/")
        req_staff.user = self.uni_staff
        self.assertEqual(protected_view(req_staff).status_code, 200)

        class ProtectedCBV(RoleRequiredMixin, View):
            allowed_roles = (User.Role.STAFF, User.Role.SUPERADMIN)

            def get(self, request):
                return HttpResponse("ok")

        with self.assertRaises(PermissionDenied):
            ProtectedCBV.as_view()(req_student)
        self.assertEqual(ProtectedCBV.as_view()(req_staff).status_code, 200)

    def test_user_admin_restricted_to_superusers(self):
        self.client.force_login(self.uni_staff_with_admin_flag)
        for url in (
            reverse("admin:accounts_user_changelist"),
            reverse("admin:accounts_user_add"),
            reverse("admin:accounts_user_change", args=[self.uni_staff.pk]),
        ):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 403)

    def test_admin_does_not_reference_username(self):
        model_admin = admin.site._registry[User]
        self.assertIs(model_admin.add_form, UserAdminCreationForm)
        self.assertIs(model_admin.form, UserAdminChangeForm)
        self.assertEqual(model_admin.ordering, ("email",))
        self.assertNotIn("username", model_admin.list_display)
        self.assertNotIn("username", model_admin.search_fields)
        self.assertNotIn("username", model_admin.ordering)
        for _, opts in model_admin.fieldsets:
            self.assertNotIn("username", opts["fields"])
        for _, opts in model_admin.add_fieldsets:
            self.assertNotIn("username", opts["fields"])

    def test_superuser_admin_pages_render(self):
        self.client.force_login(self.superuser)
        changelist = self.client.get(reverse("admin:accounts_user_changelist"))
        add_view = self.client.get(reverse("admin:accounts_user_add"))
        change_view = self.client.get(
            reverse("admin:accounts_user_change", args=[self.superuser.pk])
        )
        self.assertEqual(changelist.status_code, 200)
        self.assertEqual(add_view.status_code, 200)
        self.assertEqual(change_view.status_code, 200)

    def test_home_page_renders(self):
        response = self.client.get(reverse("home"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "EchoCampus")


class NotificationTests(TestCase):
    def setUp(self):
        self.alice = User.objects.create_user(
            email="alice@univ.example",
            password="StrongPassword123!",
            first_name="Alice",
            last_name="A.",
        )
        self.bob = User.objects.create_user(
            email="bob@univ.example",
            password="StrongPassword123!",
            first_name="Bob",
            last_name="B.",
        )

    def test_notify_accepts_internal_links_and_empty(self):
        n1 = notify(self.alice, "Issue validated", "/issues/1/")
        n2 = notify(self.alice, "General update", "")
        n3 = notify(self.alice, "Filtered link", "/issues/?status=NEW#top")
        self.assertEqual(n1.link, "/issues/1/")
        self.assertEqual(n2.link, "")
        self.assertEqual(n3.link, "/issues/?status=NEW#top")

    def test_notify_and_model_reject_external_or_unsafe_links(self):
        for unsafe_link in (
            "https://evil.com/phish",
            "http://evil.com",
            "//evil.com/phish",
            "///evil.com",
            "/\\evil.com",
            "javascript:alert(1)",
            "relative/path",
            "/issues/1/\r\nSet-Cookie: bad=1",
        ):
            with self.assertRaises(ValidationError, msg=f"Should reject {unsafe_link}"):
                notify(self.alice, "Bad link", unsafe_link)
            notif = Notification(recipient=self.alice, message="Bad", link=unsafe_link)
            with self.assertRaises(ValidationError, msg=f"Model should reject {unsafe_link}"):
                notif.full_clean()

    def test_user_sees_only_own_notifications_and_pagination(self):
        for i in range(25):
            notify(self.alice, f"Alice notif {i}", "/accounts/profile/")
        notify(self.bob, "Bob secret notif", "/accounts/profile/")

        self.client.force_login(self.alice)
        page1 = self.client.get(reverse("accounts:notifications"))
        self.assertEqual(page1.status_code, 200)
        self.assertEqual(len(page1.context["page_obj"].object_list), 20)
        self.assertEqual(page1.context["unread_notifications_count"], 25)
        self.assertNotContains(page1, "Bob secret notif")

        page2 = self.client.get(reverse("accounts:notifications") + "?page=2")
        self.assertEqual(len(page2.context["page_obj"].object_list), 5)

    def test_user_cannot_mark_other_users_notification_as_read(self):
        bob_notif = notify(self.bob, "Bob private", "/accounts/profile/")
        self.client.force_login(self.alice)

        get_resp = self.client.get(
            reverse("accounts:notification_mark_read", args=[bob_notif.pk])
        )
        self.assertEqual(get_resp.status_code, 405)

        post_resp = self.client.post(
            reverse("accounts:notification_mark_read", args=[bob_notif.pk])
        )
        self.assertEqual(post_resp.status_code, 404)
        bob_notif.refresh_from_db()
        self.assertFalse(bob_notif.is_read)

    def test_mark_own_notification_and_mark_all_as_read(self):
        n1 = notify(self.alice, "First", "/accounts/profile/")
        n2 = notify(self.alice, "Second", "")
        bob_notif = notify(self.bob, "Bob unread", "")

        self.client.force_login(self.alice)
        resp = self.client.post(
            reverse("accounts:notification_mark_read", args=[n1.pk])
        )
        self.assertRedirects(resp, "/accounts/profile/")
        n1.refresh_from_db()
        self.assertTrue(n1.is_read)

        resp_all = self.client.post(reverse("accounts:notification_mark_all_read"))
        self.assertRedirects(resp_all, reverse("accounts:notifications"))
        n2.refresh_from_db()
        bob_notif.refresh_from_db()
        self.assertTrue(n2.is_read)
        self.assertFalse(bob_notif.is_read)
