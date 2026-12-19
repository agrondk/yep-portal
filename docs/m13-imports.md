# Historical import center (M13)
Sign in as an owner or organization-scoped operations coordinator and open **Historical imports**. This release imports inactive locations only. It never creates accounts, seats, consents, messages, invoices or ledger entries.

Start with a synthetic CSV:
```csv
source_key,name,type,address
test-site-1,Synthetic historic venue,center,Example street
```

1. Select the organization and file. For spreadsheets choose the sheet and 1-based header row if needed. For delimited text choose encoding/delimiter if automatic detection is incorrect. ZIPs create a separate job per member.
2. Map three required fields: stable source key, location name and type (center, school, kindergarten, other). Address is optional. Column names need not match the template. A value alias such as `{"type":{"Qendra":"center"}}` translates the source vocabulary before validation.
3. Preview. Compare proposed values to prior values for corrected keys. Accept reviewed corrections or skip rows, including ambiguous name matches. Never use a person's name as a source key. PDF extraction is best-effort; review required.
4. Check the confirmation box and commit. Each file is one atomic batch (500 rows, 64 columns, 2 MB). Exact re-uploads with the same reader settings return the existing job.
5. Roll back an uncommitted job or reverse an unchanged import. Referenced locations cannot be deleted. A newer correction must be undone before its predecessor.

The source binary is discarded after parsing; staging data is authenticated and organization-scoped. Automatic staging retention, summary history, financial reconciliation and other profile adapters are not part of this increment. Use synthetic files in development.
