# Permission matrix

Generated from module permission declarations.

| Role | M00 Foundation | M01 Catalog | M02 Families | M03 Scheduling | M04 Learning | M05 Partners | M06 Ledger | M07 Staff |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `owner_admin` | `core.*` | `catalog.*` | `admissions.care.manage`, `admissions.export`, `admissions.household.invite`, `admissions.policy`, `admissions.review` | `scheduling.calendar.view`, `scheduling.cohort.edit`, `scheduling.cohort.view` | `learning.attendance.correct`, `learning.certify`, `learning.curriculum`, `learning.work` | `partners.crm` | `finance.ledger.manage` | staff.manage, staff.rates |
| `operations_coordinator` | `core.file.create`, `core.file.view`, `core.invitation.create`, `core.invitation.view`, `core.job.view`, `core.location.create`, `core.location.edit`, `core.location.view`, `core.user.create`, `core.user.edit`, `core.user.view` | `catalog.faq.create`, `catalog.faq.edit`, `catalog.faq.view`, `catalog.inquiry.assign`, `catalog.inquiry.transition`, `catalog.inquiry.view`, `catalog.offering.create`, `catalog.offering.edit`, `catalog.offering.view`, `catalog.program.confirm`, `catalog.program.create`, `catalog.program.edit`, `catalog.program.view`, `catalog.room.create`, `catalog.room.edit`, `catalog.room.view`, `catalog.trial.schedule`, `catalog.trial.transition`, `catalog.trial.view` | `admissions.care.manage`, `admissions.household.invite`, `admissions.review` | `scheduling.calendar.view`, `scheduling.cohort.edit`, `scheduling.cohort.view` | `learning.attendance.correct`, `learning.certify`, `learning.curriculum`, `learning.work` | `partners.crm` | — | staff.manage |
| `finance_officer` | `core.file.create`, `core.file.view`, `core.job.view`, `core.user.view` | `catalog.offering.view`, `catalog.program.confirm_price`, `catalog.program.view` | — | — | — | — | `finance.ledger.manage` | staff.rates |
| `instructor` | `core.file.create`, `core.file.view` | — | — | `scheduling.calendar.view`, `scheduling.cohort.view` | `learning.session.record`, `learning.work` | — | — | — |
| `marketing_coordinator` | — | — | — | — | — | — | — | — |
| `guardian` | `core.file.create`, `core.file.view` | — | `admissions.family.manage` | `scheduling.calendar.view` | — | — | — | — |
| `student` | — | — | — | — | — | — | — | — |
| `school_coordinator` | — | — | — | `scheduling.calendar.view` | — | `partners.school` | — | — |
| `sponsor` | — | — | — | — | — | — | — | — |

M13: an organization-scoped owner admin or operations coordinator can view and manage that
organization's historical location imports, including review, error downloads and rollback.
Other roles do not receive access to the location import center.

M16-A: only organization-scoped owners and operations coordinators manage survey designs
and campaigns. Campaign APIs return counts, not recipient identities or invitation secrets.
