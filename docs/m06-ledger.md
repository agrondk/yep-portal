# M06-A: ledger foundation

The finance API is under `/api/v1/finance`. Owners and finance officers need an
organization-wide assignment or one for the specific organization. Other portal
roles have no access to this staff register. No accounts or documents are seeded.

- `GET/POST /accounts`: create or list cash/bank accounts with a currency, dated
  opening balance and optional bank IBAN. This is not a bank connection.
- `GET/POST /parties`: register counterparties. Household and institutional parties
  reference existing records; partner IDs must belong to the selected organization.
- `GET/POST /documents`: filter the register by party, type, status and issue date
  range, or create an unnumbered customer invoice draft. Monetary values are
  decimal strings. Tax is off; no tax or fiscal-compliance assumption is made.
- `GET/PUT /documents/{id}`: inspect or replace a draft. Optional installments
  must equal the invoice total and end on its due date.
- `POST /documents/{id}/issue`: issue once. Numbering is shared by document type
  and year, not per user or party. Failed transactions do not consume numbers.
  Posted totals, line items and installment terms cannot be rewritten.

This step does not collect money, create financial entries from enrollments or
school sessions, or send invoices. Payments/corrections, automatic billing, PDFs
and the bilingual finance screens are subsequent M06 sub-steps.
