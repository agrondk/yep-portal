# Audit actions

## M00 Foundation

`auth.login.succeeded`, `auth.login.failed`, `auth.logout`, `user.registered`, `user.invited`,
`invitation.accepted`, `invitation.expired`, `invitation.revoked`, `role.granted`, `role.revoked`,
`mfa.enabled`, `mfa.disabled`, `password.reset`, `file.uploaded`, `file.downloaded`,
`file.deleted`, `setting.changed`, `job.run`.

Denied and failed actions are persisted through a separate database transaction so request rollbacks cannot remove them.

## M01 Catalog

`program.created`, `program.edited`, `program.confirmed`, `program.archived`,
`offering.created`, `offering.edited`, `offering.published`, `offering.unpublished`,
`inquiry.received`, `inquiry.assigned`, `inquiry.transitioned`, `trial.scheduled`,
`trial.transitioned`, `faq.created`, `faq.edited`.

## M02-A Families

`household.created`, `household.edited`, `household.invited`, `household.linked`,
`household.unlinked`, `child.created`, `child.edited`, `child.archived`, `child.care_edited`.
Family events record the household and actor IDs. Care notes and invitation codes are excluded.

## M02 admissions and enrollment

The application timeline records draft, submission, review, information requests and responses,
withdrawal and decline. Internal notes and eligibility overrides are visible only to scoped staff.
Offer creation, acceptance, decline, withdrawal and expiry are audited, as are waitlist addition,
reordering and promotion. Automatic expiry and promotion use a system actor.
Enrollment events cover creation, document receipt, confirmation, return to pending requirements,
activation, completion, cancellation and transfer. Consent decisions are append-only; withdrawal
adds a decision instead of changing history. Publication and renewal invitation/acceptance are audited.

## M03-A Cohorts and rosters

`cohort.created`, `cohort.edited`, `cohort.started`, `cohort.finished`, `cohort.cancelled`,
`cohort.instructor_assigned`, `cohort.instructor_removed`, `learner.assigned`,
`learner.transferred`, `learner.left`. Transfers reference both cohorts and the enrollment.
Closing a cohort retains its roster history and revokes the teaching grants it issued.

## M03-B and M03-C Scheduling

M03 scheduling also records `rule.created`, `rule.changed`, `sessions.generated`,
`session.created`, `session.cancelled`, `session.moved`, `session.replaced`, and
`holiday.changed`. A room or instructor conflict override records
`conflict.overridden` with the owner's reason.

## M04-A Attendance and delivery


`session.created` records a manually scheduled class. `attendance.recorded` records the
original mark; `attendance.corrected` references an appended revision. `delivery.recorded`
identifies who finalized what was actually taught. Audit events contain identifiers, not
the free-text observations or correction reason. Correction reasons are in the staff log.

M04-C records `completion_rule.saved`, `certificate.issued`, `certificate.revoked` and
`report.generated`. Repeating issuance for an existing enrollment or revoking an already
revoked certificate does not create another transition. Revocation reasons stay private.

M05 records partner creation, updates, status changes, archives, contact changes and
activities; proposal creation, editing, sending, versioning, rejection, acceptance and PDF
generation; and agreement creation, edits, signatures, activation, draft disposal and ending.
Roster preview and commit events reference the batch and partner, not names or birth dates.
Session decisions are recorded as `session.confirmed`, `session.disputed` or
`session.confirmed_by_staff`. Offline decisions require a reason. Retrying an already
completed activation, import or confirmation does not create a second transition.

M06-A records `account.created`, `party.created`, `document.created` and
`document.edited`. Issuance records `numbering.reserved` and `document.issued`
in the same database transaction as the number and financial snapshot. Retrying the
issue action returns the issued document without consuming a new number. Audit
events contain identifiers, not bank details, tax numbers or line descriptions.

M06-B–E adds `payment.recorded|allocated|reversed`, `refund.requested|approved|paid`,
`document.credited|voided`, `account.transferred`, `discount.created|approved|applied`,
`tax_setting.changed`, `fee_schedule.created`, `funding.committed`, and
`institutional_billing.previewed|committed`. Payment idempotency and audit records
share the posting transaction; retrying a successful request does not post again.

M07 records `staff.created|edited|ended`, `qualification.changed`, `availability.changed`,
`rate.changed`, `timesheet.submitted|approved|rejected`, `pay_statement.generated|submitted|approved|paid`
and `export.payroll`. Posting and disbursement also record shared-ledger events.

M13 location import records `import.uploaded`, `import.mapped`, `import.previewed`,
`import.duplicate_resolved`, `import.committed`, and `import.rolled_back` by job and organization.
Source rows are not copied into audit messages.

M16-A: `survey.template_changed`, `survey.campaign_created`, `survey.campaign_opened` and
`survey.invitations_sent` record the actor, organization and design/campaign identity only.
