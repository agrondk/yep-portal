# Protecting main

The local JSON file is an import template, not an active GitHub rule. First review and
merge the bootstrap PR once both CI jobs pass. Verify that `.github/CODEOWNERS` on
`main` assigns every path to `@agrondk`. Then, as repository administrator, open
[Rulesets](https://github.com/agrondk/yep-portal/settings/rules), select **New ruleset →
Import a ruleset**, and import `.github/main-approval.ruleset.json`. Confirm that
enforcement is **Active** and the bypass list is empty before saving. Do not replace
unrelated rulesets. If this named rule already exists, inspect or update it instead.

Confirm via the [effective rules on main](https://api.github.com/repos/agrondk/yep-portal/rules/branches/main):
pull requests, code-owner review, dismissal of stale approvals, both GitHub Actions
checks, no deletion, and no force pushes. As a behavioral check, open a test PR from a
different contributor: it should wait for Agron's approval even after CI passes. A
subsequent change to the diff should require fresh approval. No test push to main is needed.

After activation, even admins must use PRs. GitHub does not allow PR authors to approve
their own PRs, so another contributor must author PRs that Agron will approve. Do not
share the owner's credentials. Limit repository admin access: an administrator with
permission to edit rules could disable this policy.

CI validates PRs without deployment credentials and repeats on approved main updates.
No production host is configured by this change. When connecting hosting, deploy only
the approved main revision, never a PR branch or an arbitrary ref.
