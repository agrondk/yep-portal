# Only @agrondk can merge to main

Contributors can open PRs. Only **@agrondk** (GitHub user ID **45521115**)
can merge them, including PRs authored by @agrondk. The owner's merge is the
approval. Another contributor cannot merge a PR even if the owner reviewed it.

Two **active** GitHub rulesets must target `refs/heads/main`:

| Import file | Rule | Bypass |
| --- | --- | --- |
| `.github/main-owner-merge.ruleset.json` | Restrict updates | Only user 45521115, **for pull requests only** |
| `.github/main-approval.ruleset.json` | Require a PR, both up-to-date portal CI checks, resolved conversations; block deletion and force pushes | **Nobody**, including the owner |

Keep these separate: the owner's exception to the update restriction must never
allow skipping CI or pushing directly to main. Required review count is zero
because authors cannot approve their own PR. CODEOWNERS requests reviews; it is
not the merge restriction. Never add a whole role, app or team to either bypass list.

## Activation and verification

Committing JSON does not activate it. As repository administrator, import each
file in [Settings → Rules → Rulesets](https://github.com/agrondk/yep-portal/settings/rules).
Enable the owner-only gate first, then the CI gate. Do not remove unrelated
protections. If the earlier "main - Agron approval and CI" rule was installed,
replace its review requirement with the mandatory PR/CI configuration; leaving
both review policies active will block owner-authored PRs.

Check the [effective main rules](https://api.github.com/repos/agrondk/yep-portal/rules/branches/main)
and inspect each ruleset's bypass list as admin. An ordinary collaborator should
not be able to merge even a green PR. The owner should be able to merge a green,
up-to-date PR (including their own) but not push directly or merge failing checks.
No destructive test push is necessary. Anyone with authority to edit repository
rules could change the policy; keep administrative access and owner credentials private.

CI does not deploy to a production host. If hosting is configured later, deploy
only the approved main revision.
