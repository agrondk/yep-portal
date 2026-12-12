# M05: Schools and partners

Open **Schools and partners** from the dashboard, or visit `/en/partners` or `/sq/partners`.

1. An owner or operations coordinator registers the institution, assigns contacts, logs
   follow-ups, and moves the partner through the pipeline. A partner must be active, within
   its effective dates and explicitly marked citeable to appear in the proposal reference list.
2. Build one or more options. In each option enter one group per line as
   `grade|class label|expected children`. The server compares weekly and projected prices;
   promotions stop at their date or session cap, whichever occurs first. Per-child/month
   projections count calendar months touched. VAT mode is a label; the portal does not
   infer a tax rate. Upload an organization logo in Partner details before exporting the PDF.
3. Download a PDF in either language. **Mark as sent** records delivery by staff; it does
   not email the proposal. Revise a sent proposal by creating a new version. Accept one
   option to create a draft agreement, or enter a directly negotiated agreement.
4. Set terms, record the signature, and activate. The selected terms create an internal
   offering and one cohort per group. Schedule actual sessions in M03.
5. Upload UTF-8 CSV or single-sheet XLSX with this header:
   `external_id,first_name,last_name,date_of_birth,grade`. Use text IDs in Excel and
   ISO dates or real Excel dates. Preview, review warnings, then explicitly confirm within
   one hour. An existing school ID blocks import; names alone never merge learners.
6. Assign a coordinator the school coordinator role **scoped to that partner ID**.
   They can see timetable and attendance aggregates and confirm or dispute delivered
   sessions. Staff recording an offline decision must give a reason.

M06 can read `GET /api/v1/session-confirmations/billable`. Its items are delivered and
confirmed; the session ID is the stable key for future invoice-line deduplication. M05
does not create invoices or deliver email. The school invoice screen explicitly reports
when M06 is not enabled.
