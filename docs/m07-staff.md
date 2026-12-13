# M07: staff and hours

Open **Staff and hours** from the portal, or visit `/en/staff` or `/sq/staff`. Register an existing user in the relevant organization; qualifications and dated availability feed scheduling warnings. Bank details are optional and require a separately provisioned Fernet key in `STAFF_IBAN_KEY`.

1. Finance or the owner configures effective-dated hourly, per-session or monthly fixed rates. Matching staff rates take priority over organization defaults, and program-specific rates over general rates within each level. No pay amounts are seeded.
2. Recording delivery credits the person who actually taught, once per session. Delivered sessions appear submitted; enter prep, training and event minutes separately and submit them. Operations approves or rejects the hours. The sync-hours API can recover historical deliveries after registering a profile.
3. Pick a person and month. Preview, save the draft, then submit it. Drafts can be regenerated without duplicates. Outstanding reviews, missing rates or mixed currencies block generation. Late deliveries after submission post to the next open month at the rate effective on the work date.
4. Operations or the owner approves the submitted statement. Nobody may approve their own statement. Approval posts one numbered cost document in the shared ledger; it does not move money.
5. Finance records the actual payout against a matching cash or bank account and exports approved/paid statements for the accountant. Recording a payout does not initiate a bank transfer. Tax withholding and social contributions are outside M07.

Instructors can see only their own hours and approved/paid statements. Operations-only accounts review hours without access to compensation amounts. Use the finance role for rates, amounts, payout records and CSV export.
