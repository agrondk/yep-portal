# Communications

Open Communications from the portal, or visit `/en/communications` or `/sq/communications`.

- Everyone can review their own inbox and notification preferences. Marketing requires explicit consent. Essential email cannot be switched off. Consent withdrawal is checked again before queued email leaves the worker.
- Guardians message staff about their household; school coordinators message staff about their assigned school. Staff can open a conversation by household or partner ID. Students have no conversation access. Only current authorized participants can read or reply; a closed thread is read-only. Attachments require the existing private object store.
- A global owner manages the bilingual template library and broadcasts. Templates accept plain named placeholders such as `{{title}}`, not executable expressions. Updates create new versions; already queued messages keep their original text. Preview the audience, choose essential or marketing, then send or schedule. Sent broadcasts mean queued for eligible recipients, not confirmed email delivery.
- The delivery log distinguishes in-app availability, queued email, SMTP acceptance, failed, suppressed, and development capture. After three failed worker attempts an owner may retry. SMTP acceptance is not proof the message reached a mailbox.
- Run Alembic through `20261214_0024`, restart the API and Celery worker/Beat, and build the web frontend. Beat checks scheduled announcements and queued email every minute. With development mode or missing SMTP credentials, email is captured, never marked sent. For real email set a non-development `APP_ENV`, `SMTP_HOST`, `SMTP_PORT`, `SMTP_FROM`, `SMTP_USERNAME` and `SMTP_PASSWORD` via deployment secrets. The relay must support STARTTLS. SMS/Viber are not implemented.

Quick test: create a test household; create a draft announcement for all guardians in Albanian and English, preview its recipient count, send it twice, then sign in as the guardian. Expect one notification in the saved locale. Repeat with marketing consent off and verify the marketing message is absent. Test broadcasts only with synthetic recipients in an isolated environment.
