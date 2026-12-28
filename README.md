# EchoCampus

University web platform where students report campus problems, propose ideas, join events, and help each other.

This repository currently implements the project setup plus the **`accounts`** and **`campus_issues`** apps (and a contract stub for `community`). Other modules (`ideas`, `events`, `community`, `analytics`) are built separately by teammates.

- **Code, identifiers, and commits**: English
- **User-facing interface**: French (`LANGUAGE_CODE = "fr-fr"`, `TIME_ZONE = "Africa/Tunis"`, `USE_TZ = True`)
- **No AI / ML**: Every priority score and deadline is computed by an explicit formula.

---

## Tech Stack

- Python 3.12+ (developed and tested with Python 3.14.2)
- Django 5.2 LTS (`Django>=5.2.8,<5.3`)
- SQLite for development (PostgreSQL-compatible queries and constraints)
- Django Templates + Bootstrap 5 (CDN)
- Pillow (real image content validation)
- python-dotenv (environment configuration)

---

## Windows Installation (PowerShell)

1. **Clone or open the repository**:
   ```powershell
   cd echocampus
   ```

2. **Create and activate a virtual environment**:
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\activate
   ```

3. **Install dependencies**:
   ```powershell
   pip install -r requirements.txt
   ```

4. **Create `.env` from `.env.example`**:
   ```powershell
   Copy-Item .env.example .env
   ```
   Generate a random `SECRET_KEY`:
   ```powershell
   python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"
   ```
   Paste the output into `SECRET_KEY=...` inside `.env`.

5. **Apply migrations**:
   ```powershell
   python manage.py migrate
   ```

6. **Create a superuser**:
   ```powershell
   python manage.py createsuperuser
   ```
   This automatically sets `is_staff=True`, `is_superuser=True`, and `role=SUPERADMIN`.

7. **(Optional, development only) Load demo data**:
   ```powershell
   python manage.py seed_demo
   ```

8. **Run the development server**:
   ```powershell
   python manage.py runserver
   ```
   Open `http://127.0.0.1:8000/`.

---

## Environment Variables (`.env`)

| Variable | Required | Default | Description |
|---|---|---|---|
| `SECRET_KEY` | **Yes** | *(none — raises `ImproperlyConfigured`)* | Django cryptographic signing key |
| `DEBUG` | No | `False` | Enable debug mode (`True` only in development) |
| `ALLOWED_HOSTS` | No | `""` (empty list) | Comma-separated allowed hostnames (e.g. `localhost,127.0.0.1`) |
| `ALLOWED_EMAIL_DOMAINS` | No | `""` (empty list) | Comma-separated exact university email domains allowed for registration (e.g. `univ.example,etudiant.univ.example`) |

Never commit `.env`, `db.sqlite3`, `media/`, or `.venv/`.

---

## Management Commands

- **`python manage.py close_resolved_issues`**
  Closes all issues in `RESOLVED` status where more than 7 days have passed since `resolved_at`. Uses `transition_issue(..., is_system=True)`, records `actor=None` in history, notifies the author, and is safe to run repeatedly (idempotent).

- **`python manage.py seed_demo`** *(development only)*
  Refuses to run when `DEBUG=False`. Idempotent (safe to run twice). Creates demo data through the service layer covering all 4 roles, all 7 statuses, different priority levels, a duplicate link, supports, comments, and feedback.
  Demo password: `DemoPassword123!`
  Demo emails: `admin@univ.example`, `staff@univ.example`, `club@univ.example`, `alice@univ.example`, `bob@univ.example`, `salma@univ.example`, `omar@univ.example`.

---

## Running Checks & Tests

```powershell
python manage.py check
python manage.py makemigrations --check --dry-run
python manage.py test
```

Tests automatically use `MD5PasswordHasher` (only when `"test" in sys.argv`) to keep the test suite fast (~2 seconds). Development and production always use Django's default password hashers.

---

## Teammate Contract: `apps/community/services.py`

Currently [apps/community/services.py](apps/community/services.py) contains only a no-op stub:

```python
def award_points(user, action: str, source) -> None:
    """Implemented later by the community owner."""
```

When implementing the `community` app, keep this **exact signature** and support these actions called by `campus_issues`:

| `action` string | Points | When it is called |
|---|---|---|
| `"issue_validated"` | `+10` | Once, when staff transitions an issue `NEW → VALIDATED` |
| `"issue_rejected_abuse"` | `-10` | Once, when staff transitions an issue `NEW → REJECTED` **with** the "abusive report" checkbox checked |

Important integration notes for the `community` owner:
- `award_points()` is called **inside** `transaction.atomic()` while the `Issue` row is locked with `select_for_update()`.
- Do **not** swallow unexpected database errors: if `award_points()` raises an exception, `campus_issues` intentionally rolls back the entire status transition, history entry, and notification.
- `source` is the `Issue` model instance (e.g., store a reference via `GenericForeignKey` or `source.__class__.__name__` / `source.pk` if you need auditability or idempotency).
- Do not make slow external network calls inside `award_points()`, because it runs inside the locked DB transaction.

---

## Git Branching

- `main`: stable releases (contains initial `.gitignore` and `README.md`)
- `develop`: integration branch
- `feature/<app>-<topic>`: phase/feature branches created locally (no push/merge without review)
