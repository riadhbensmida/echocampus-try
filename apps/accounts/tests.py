from django.contrib import admin
from django.contrib.auth import authenticate, get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse

from .forms import UserAdminChangeForm, UserAdminCreationForm

User = get_user_model()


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


class UserAdminSmokeTests(TestCase):
    def setUp(self):
        self.superuser = User.objects.create_superuser(
            email="super@univ.example",
            password="StrongPassword123!",
            first_name="Super",
            last_name="Admin",
        )
        self.client.force_login(self.superuser)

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

    def test_admin_pages_render(self):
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
