# M03: Class scheduling

Sign in and open **Class schedule** ([English](http://127.0.0.1:3000/en/schedule) · [Shqip](http://127.0.0.1:3000/sq/schedule)).

Staff can create a cohort for an offering, assign its instructors and enrollments, and set equipment notes. In the cohort detail, add a weekly rule (Monday is 0 in the API), choose the date range, and generate sessions. Times follow the rule's IANA time zone. Repeating generation does not duplicate classes. Generation skips organization, location and partner holidays; after changing a holiday, regenerate the affected date range. Editing a rule reconciles future sessions within previously generated windows and preserves completed classes and manual exceptions.

Use the weekly location grid to check bookings. Staff can create a one-off class, cancel, move or replace a session. Room and instructor overlaps are blocked; an owner can explicitly override those conflicts with an audited reason. Instructors see their teaching week, guardians see only their children's classes, and school coordinators see only their partner's timetable.

Changes within `SCHEDULE_NOTICE_DAYS` (default: 7) enqueue a localized email for each affected active guardian and school coordinator. Actual delivery requires the configured outbox worker and mail adapter; development capture does not send to real inboxes.

For automation, use the authenticated scheduling command `POST /api/v1/cohorts/{cohort_id}/generate-sessions?from=YYYY-MM-DD&to=YYYY-MM-DD`. The normal session cookie, CSRF token and staff permissions apply. See the [local API documentation](http://127.0.0.1:8001/docs) for inputs and results.
