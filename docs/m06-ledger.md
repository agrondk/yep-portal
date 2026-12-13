# M06: billing and payments

The finance API is under `/api/v1/finance`. Owners and finance officers need an
organization-wide assignment or one for the specific organization. Other portal
roles have no access to this staff register. No accounts or documents are seeded.

- `GET/POST /accounts`: create or list cash/bank accounts with a currency, dated
  opening balance and optional bank IBAN. This is not a bank connection.
- `GET/POST /parties`: register counterparties. Household and institutional parties
  reference existing records; partner IDs must belong to the selected organization.
- `GET/POST /documents`: filter the register by party, type, status and issue date
  range, or create an unnumbered customer invoice draft. Monetary values are
  decimal strings. No tax rate is assumed: finance must explicitly confirm and
  enable a rate before it applies. Posted documents retain their original amounts.
- `GET/PUT /documents/{id}`: inspect or replace a draft. Optional installments
  must equal the invoice total and end on its due date.
- `POST /documents/{id}/issue`: issue once. Numbering is shared by document type
  and year, not per user or party. Failed transactions do not consume numbers.
  Posted totals, line items and installment terms cannot be rewritten.

Open **Invoices and payments** on the dashboard, or visit `/sq/finance` or
`/en/finance`. Guardians see their own household's invoices and receipts; the
school view lists only invoices for the coordinator's assigned institution.

- For family billing, select the enrollment and effective fee schedule. A free
  seat creates no invoice. A sponsored seat needs an eligible, funded commitment;
  its invoice goes to the sponsor, never to the guardian. Required discounts must
  be approved before use. For installment plans, the first and currently due
  installments must be settled to satisfy the enrollment payment requirement.
- For schools, preview the month, check the session counts and agreed prices,
  then explicitly commit. The run takes only confirmed, delivered sessions
  for active per-group/session agreements. Each session can be billed once.
  Other contract price bases are flagged for manual billing, not silently
  billed by session. No monthly invoices are issued automatically at startup.
- Record a cash payment or bank transfer against an account of the same currency.
  Split allocations across invoices, apply remaining credit later, or record an
  account-to-account transfer. Payment operations require an `Idempotency-Key`:
  reuse it only when retrying the same request.
- Correct a posted invoice with a full credit note. To return available credit,
  request a refund against the original payment; a scoped finance officer approves
  it, creating a refund document and outgoing ledger entry. Recording a refund
  does not initiate an external bank transfer. The provider adapter is test-only.
- View receivables by due date and aging bucket. Run the existing Celery **worker
  and beat** services for unattended daily overdue-status updates. No worker or
  scheduler is required to preview a billing run or to manually record a payment.
- Invoice PDFs and payment receipts can be downloaded in Albanian or English.
  The portal neither emails these documents nor claims fiscal certification.
