from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from apps.accounts.models import User
from apps.campus_issues.models import Category, Issue, Location
from apps.campus_issues.services import (
    add_comment,
    create_issue,
    submit_feedback,
    support_issue,
    transition_issue,
)

DEMO_PASSWORD = "DemoPassword123!"


class Command(BaseCommand):
    help = "Populate development database with idempotent demo data (DEBUG=True only)."

    def _get_or_create_user(self, *, email, first_name, last_name, role, program="", level=""):
        user = User.objects.filter(email=email.lower()).first()
        if user is not None:
            return user, False

        if role == User.Role.SUPERADMIN:
            user = User.objects.create_superuser(
                email=email,
                password=DEMO_PASSWORD,
                first_name=first_name,
                last_name=last_name,
                program=program,
                level=level,
            )
        else:
            user = User.objects.create_user(
                email=email,
                password=DEMO_PASSWORD,
                first_name=first_name,
                last_name=last_name,
                role=role,
                program=program,
                level=level,
            )
        return user, True

    def _backdate_issue(self, issue, *, created_at=None, resolved_at=None):
        updates = {}
        if created_at is not None:
            updates["created_at"] = created_at
        if resolved_at is not None:
            updates["resolved_at"] = resolved_at
        if updates:
            Issue.objects.filter(pk=issue.pk).update(**updates)
            issue.refresh_from_db()

    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError(
                "La commande seed_demo est réservée au développement (DEBUG=True)."
            )

        now = timezone.now()

        # Users (all 4 roles)
        admin_user, _ = self._get_or_create_user(
            email="admin@univ.example",
            first_name="Amel",
            last_name="Admin",
            role=User.Role.SUPERADMIN,
        )
        staff_user, _ = self._get_or_create_user(
            email="staff@univ.example",
            first_name="Nadia",
            last_name="Ben Salem",
            role=User.Role.STAFF,
        )
        club_user, _ = self._get_or_create_user(
            email="club@univ.example",
            first_name="Lina",
            last_name="Club",
            role=User.Role.CLUB_MANAGER,
            program="Génie Logiciel",
            level=User.Level.ING2,
        )
        alice, _ = self._get_or_create_user(
            email="alice@univ.example",
            first_name="Alice",
            last_name="Mansour",
            role=User.Role.STUDENT,
            program="Informatique",
            level=User.Level.L3,
        )
        bob, _ = self._get_or_create_user(
            email="bob@univ.example",
            first_name="Bob",
            last_name="Trabelsi",
            role=User.Role.STUDENT,
            program="Réseaux",
            level=User.Level.M1,
        )
        salma, _ = self._get_or_create_user(
            email="salma@univ.example",
            first_name="Salma",
            last_name="Haddad",
            role=User.Role.STUDENT,
            program="Génie Industriel",
            level=User.Level.ING1,
        )
        omar, _ = self._get_or_create_user(
            email="omar@univ.example",
            first_name="Omar",
            last_name="Khelifi",
            role=User.Role.STUDENT,
            program="Systèmes Embarqués",
            level=User.Level.L2,
        )

        # Categories
        cat_wifi, _ = Category.objects.get_or_create(name="Wi-Fi et réseau")
        cat_elec, _ = Category.objects.get_or_create(name="Électricité")
        cat_clean, _ = Category.objects.get_or_create(name="Propreté")
        cat_equip, _ = Category.objects.get_or_create(name="Équipement pédagogique")

        # Locations
        loc_amphi, _ = Location.objects.get_or_create(
            building="Bâtiment A", room_or_zone="Amphi 1"
        )
        loc_lab, _ = Location.objects.get_or_create(
            building="Bâtiment A", room_or_zone="Laboratoire 1"
        )
        loc_cafe, _ = Location.objects.get_or_create(
            building="Bâtiment B", room_or_zone="Cafétéria"
        )
        loc_salle_b, _ = Location.objects.get_or_create(
            building="Bâtiment B", room_or_zone="Salle 102"
        )
        loc_salle_c, _ = Location.objects.get_or_create(
            building="Bâtiment C", room_or_zone="Salle 204"
        )

        created_issues = 0

        def ensure_issue(*, title, author, description, category, location, gravity):
            nonlocal created_issues
            existing = Issue.objects.filter(title=title, author=author).first()
            if existing is not None:
                return existing, False
            issue = create_issue(
                author=author,
                title=title,
                description=description,
                category=category,
                location=location,
                gravity=gravity,
            )
            created_issues += 1
            return issue, True

        # 1. NEW — Critique (gravity 4)
        issue_crit, is_new = ensure_issue(
            title="Prise électrique défectueuse avec étincelles",
            author=alice,
            description="La prise du premier rang produit des étincelles lorsqu'un chargeur est branché.",
            category=cat_elec,
            location=loc_lab,
            gravity=4,
        )
        if is_new:
            support_issue(issue_id=issue_crit.pk, user=bob)
            support_issue(issue_id=issue_crit.pk, user=club_user)
            add_comment(
                issue_id=issue_crit.pk,
                author=staff_user,
                text="Merci pour l'alerte, la zone a été signalée en urgence au service technique.",
            )
            self._backdate_issue(issue_crit, created_at=now - timedelta(hours=12))

        # 2. IN_PROGRESS — Élevé (g3 + 4 supports + 2 similar + 5 days = 30+4+8+5 = 47)
        issue_high, high_new = ensure_issue(
            title="Coupures fréquentes du Wi-Fi en Amphi 1",
            author=alice,
            description="Le réseau se déconnecte toutes les dix minutes pendant les cours magistraux.",
            category=cat_wifi,
            location=loc_amphi,
            gravity=3,
        )
        # 3. VALIDATED — Moyen (g2 + 3 supports + 2 similar + 3 days = 20+3+8+3 = 34)
        issue_medium, med_new = ensure_issue(
            title="Débit Wi-Fi très lent au fond de l'amphi",
            author=bob,
            description="Impossible d'accéder à la plateforme pédagogique depuis les rangées du haut.",
            category=cat_wifi,
            location=loc_amphi,
            gravity=2,
        )
        # 4. DUPLICATE (points to issue_medium; also counts toward R for Wi-Fi + Amphi 1)
        issue_dup, dup_new = ensure_issue(
            title="Wi-Fi instable pendant le cours d'algorithmique",
            author=salma,
            description="Même problème de connexion dans l'Amphi 1 cet après-midi.",
            category=cat_wifi,
            location=loc_amphi,
            gravity=2,
        )

        if high_new:
            transition_issue(
                issue_id=issue_high.pk,
                new_status=Issue.Status.VALIDATED,
                actor=staff_user,
                gravity=3,
                comment="Problème confirmé par plusieurs enseignants.",
            )
            transition_issue(
                issue_id=issue_high.pk,
                new_status=Issue.Status.IN_PROGRESS,
                actor=staff_user,
                comment="Intervention réseau planifiée.",
            )
            for supporter in (bob, salma, omar, club_user):
                support_issue(issue_id=issue_high.pk, user=supporter)
            add_comment(
                issue_id=issue_high.pk,
                author=alice,
                text="Les coupures ont aussi eu lieu pendant le TP de ce matin.",
            )
            add_comment(
                issue_id=issue_high.pk,
                author=staff_user,
                text="Le point d'accès de remplacement est en cours d'installation.",
            )
            self._backdate_issue(issue_high, created_at=now - timedelta(days=5))

        if med_new:
            transition_issue(
                issue_id=issue_medium.pk,
                new_status=Issue.Status.VALIDATED,
                actor=staff_user,
                gravity=2,
                comment="Validé pour diagnostic de couverture.",
            )
            for supporter in (alice, salma, club_user):
                support_issue(issue_id=issue_medium.pk, user=supporter)
            self._backdate_issue(issue_medium, created_at=now - timedelta(days=3))

        if dup_new:
            transition_issue(
                issue_id=issue_dup.pk,
                new_status=Issue.Status.DUPLICATE,
                actor=staff_user,
                duplicate_of_id=issue_medium.pk,
                comment="Regroupé avec le signalement principal sur l'Amphi 1.",
            )
            self._backdate_issue(issue_dup, created_at=now - timedelta(days=2))

        # 5. NEW — Faible (g1 + 1 support + 0 similar + 0 days = 11)
        issue_low, low_new = ensure_issue(
            title="Marqueur tableau vide en salle 204",
            author=club_user,
            description="Les deux marqueurs du tableau blanc n'écrivent presque plus.",
            category=cat_equip,
            location=loc_salle_c,
            gravity=1,
        )
        if low_new:
            support_issue(issue_id=issue_low.pk, user=omar)

        # 6. RESOLVED (within 7 days -> reopen & feedback enabled)
        issue_resolved, res_new = ensure_issue(
            title="Fuite d'eau sous le lavabo de la cafétéria",
            author=salma,
            description="Une petite flaque se forme devant le lavabo côté entrée.",
            category=cat_clean,
            location=loc_cafe,
            gravity=2,
        )
        if res_new:
            transition_issue(
                issue_id=issue_resolved.pk,
                new_status=Issue.Status.VALIDATED,
                actor=staff_user,
                gravity=2,
            )
            transition_issue(
                issue_id=issue_resolved.pk,
                new_status=Issue.Status.IN_PROGRESS,
                actor=staff_user,
                comment="Plombier dépêché.",
            )
            transition_issue(
                issue_id=issue_resolved.pk,
                new_status=Issue.Status.RESOLVED,
                actor=staff_user,
                comment="Joint remplacé, fuite arrêtée.",
            )
            submit_feedback(issue_id=issue_resolved.pk, user=salma, rating=4)
            self._backdate_issue(
                issue_resolved,
                created_at=now - timedelta(days=6),
                resolved_at=now - timedelta(days=2),
            )

        # 7. CLOSED (> 7 days after resolution, closed by system)
        issue_closed, closed_new = ensure_issue(
            title="Vidéoprojecteur hors service en salle 102",
            author=bob,
            description="La lampe du vidéoprojecteur ne s'allume plus.",
            category=cat_equip,
            location=loc_salle_b,
            gravity=3,
        )
        if closed_new:
            transition_issue(
                issue_id=issue_closed.pk,
                new_status=Issue.Status.VALIDATED,
                actor=staff_user,
                gravity=3,
            )
            transition_issue(
                issue_id=issue_closed.pk,
                new_status=Issue.Status.IN_PROGRESS,
                actor=staff_user,
            )
            transition_issue(
                issue_id=issue_closed.pk,
                new_status=Issue.Status.RESOLVED,
                actor=staff_user,
                comment="Lampe remplacée et testée.",
            )
            self._backdate_issue(
                issue_closed,
                created_at=now - timedelta(days=12),
                resolved_at=now - timedelta(days=9),
            )
            transition_issue(
                issue_id=issue_closed.pk,
                new_status=Issue.Status.CLOSED,
                actor=None,
                comment="Fermeture automatique après 7 jours sans réouverture.",
                is_system=True,
            )
            submit_feedback(issue_id=issue_closed.pk, user=bob, rating=5)

        # 8. REJECTED (ordinary rejection)
        issue_rejected, rej_new = ensure_issue(
            title="Éclairage public éteint devant la gare",
            author=omar,
            description="Le lampadaire de la rue en face de la gare ne fonctionne plus.",
            category=cat_elec,
            location=loc_salle_c,
            gravity=1,
        )
        if rej_new:
            transition_issue(
                issue_id=issue_rejected.pk,
                new_status=Issue.Status.REJECTED,
                actor=staff_user,
                comment="Hors périmètre du campus : à signaler à la municipalité.",
                is_abusive=False,
            )

        self.stdout.write(
            self.style.SUCCESS(
                f"Données de démonstration prêtes ({created_issues} nouveau(x) signalement(s) créé(s))."
            )
        )
        self.stdout.write(
            f"Comptes de démo (mot de passe : {DEMO_PASSWORD}) : "
            f"{admin_user.email}, {staff_user.email}, {club_user.email}, "
            f"{alice.email}, {bob.email}, {salma.email}, {omar.email}"
        )
