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
