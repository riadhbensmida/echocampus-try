# Rule Changes

This document records explicit business-rule refinements requested and approved during development of `campus_issues` beyond the initial specification.

## 1. Manual closing requires more than 7 days after resolution

- **Original specification**: Mentioned the 7-day threshold on the `close_resolved_issues` management command; the workflow table listed `RESOLVED -> CLOSED` without specifying a time gate for manual closing by staff.
- **Refined rule (Phase 3)**: `RESOLVED -> CLOSED` is allowed **only** when more than 7 days have passed since `resolved_at`, for **both** staff/superadmins and the `close_resolved_issues` command (`now > resolved_at + 7 days`).
- **Impact**:
  - `apps/campus_issues/permissions.py`: `is_close_window_reached()` is the exact complement of `is_within_reopen_window()`.
  - `apps/campus_issues/services.py`: enforced inside `transition_issue()` (locked DB row) and hidden in `get_available_transitions()` until the 7-day window has passed.
  - Tested just before (`6d 23h 59m`) and just after (`7d 0h 1m`) the 7-day boundary.

## 2. Staff priority sort places open issues first

- **Original specification**: Staff can sort `/issues/` by priority: gravity-4 issues first, then score descending, sorted across the whole filtered list before pagination.
- **Refined rule (Phase 4)**: In the staff priority sort, **open issues** (`NEW`, `VALIDATED`, `IN_PROGRESS`) always appear **first**. All other statuses (`RESOLVED`, `CLOSED`, `REJECTED`, `DUPLICATE`) appear **after** them. Within each group, issues are sorted by:
  1. Gravity 4 first
  2. Priority score descending
  3. Oldest creation date first (`created_at` ascending, then `pk`)
- **Impact**:
  - `apps/campus_issues/services.py`: `OPEN_STATUSES` and `sort_issues_by_priority()`.
  - Tested with a resolved gravity-4 issue and a closed gravity-4 issue ranking below an open low-priority (`NEW`, gravity 1) issue.
