# Open items

Every assumption the code makes that nobody has confirmed yet, and who must answer it. The code
marks these as `PROPOSED_UNCONFIRMED` or flags them; it never treats them as settled.

"The trial job" is the first real GoFormz job run through the pilot (15 Dec 2026). Its job number,
forms and Ian's workbooks stay in the private trial folder, outside the repository.

| # | Item | What the code does now | Who answers |
|---|---|---|---|
| 1 | Pass boundary: is demand exactly on the curve a pass? Ian says "below"; the research note says "on or under". | DECIDED by Macky, 15 Dec 2026: on the curve is a fail. A pass needs the demand strictly below every tested curve (margin above 0); on the curve is flagged `BOUNDARY_EQUAL` as INFO. | Decided (Macky) |
| 2 | Curve that stops short of the demand flow, or starts above it. | Fail with no margin, flagged `CURVE_STOPS_SHORT` or `CURVE_STARTS_ABOVE_DEMAND`. Never extended. Left as it is after the first real-form trial (15 Dec 2026): the hydrant curve stops at 7.5 L/s against a 15 L/s demand, so it fails. | Waiting on Ian |
| 3 | How Ian's sheet draws the line between readings. | Linear interpolation. | Ian |
| 4 | Sprinkler sheet: which column is which supply curve. Ian's workbook for the trial job puts the plain DISCHARGE KPA reading (650 at 1 inch, the only reading in that row) under pump 1. | DECIDED Ian's way by Macky, 15 Dec 2026: when Pumps is YES, a plain DISCHARGE KPA reading in a row whose PUMP 1 DISCHARGE KPA is blank is pump 1's reading (curve and pre-fill column E); a row with both filled stays as printed and is flagged `DISCHARGE_BESIDE_PUMP_READING`. Still waiting on Ian: whether DISCHARGE KPA is the town main when Pumps is NO (the code keeps it on the town main, as printed). PUMP 1 and PUMP 2 DISCHARGE KPA are the pumps. | Decided (Macky); Pumps NO waiting on Ian |
| 5 | Hydrant (and sprinkler test report) curve construction. | Static pressure at zero flow, then the flow and pressure in Result; the pump curve when pressures say "with pump". A blank Result leaves one point, so the suggestion fails. | Ian |
| 6 | Pumps fitted but no pump curve has readings. | Blocking flag `PUMP_CURVE_MISSING`; the suggestion itself still follows the tested curves, so it can read PASS with this flag. | Macky, then Ian |
| 7 | Flow coefficients for annubar sizes other than 50 mm (80 and 150 mm seen). | No flow, blocking flag `UNSUPPORTED_ANNUBAR_SIZE`. | Ian, Stefan |
| 8 | Duplicate flow readings on one curve. | Flagged `CURVE_SUSPECT`; the lower pressure is used at that flow. | Ian |
| 9 | Which fields are required, and which are blocking or advisory. | `rules/hydrant.toml` and `rules/sprinkler.toml` as proposed; for example tester name and orifice size are advisory, Result is blocking. | Ian (fields), Macky (severity split) |
| 10 | Minimum number of photos per form. | Not set: the count is reported with `THRESHOLD_NOT_SET`. The sampled hydrant forms kept 4 to 7 content photos. | Ian |
| 11 | Blur threshold. | Not set: each photo's score is reported with `THRESHOLD_NOT_SET`. Needs a handful of photos Ian marks acceptable or not; the score depends on image size. | Ian |
| 12 | What each photo must show (photo subject). | Not set; the subject check is the stub and reports `UNCHECKED`. | Ian |
| 13 | Numeric bounds for static and flowing pressure. | Not set: the value is reported with `THRESHOLD_NOT_SET`. | Ian |
| 14 | Sprinkler sheet with Site left blank. | Advisory, not blocking (some sampled sheets leave it blank). | Ian |
| 15 | One PDF carrying both a hydrant and a sprinkler title (Ian says the tests can share a form). | `UNSURE`: goes to a person, not filed. | Ian |
| 16 | A different form with the same job, site, kind and date as one already filed (a corrected form?). | Filed as `-v2` with flag `FILED_AS_VERSION`; nothing overwritten. | Ian |
| 17 | Where the values sit on real GoFormz PDFs. | Header values are read to the right of the label on the same line; when nothing is there, the value in another font is read wrapped just above and below the label line (hydrant Site) or under the label in its column (sprinkler sheet header, hydrant Result). Checked on the trial job (15 Dec 2026); a label not found is a flag, never a guess. | Macky (GoFormz PDFs pulled by Ian's labelled job numbers), then Ian |
| 18 | The sender addresses and subject wording of flow test emails (`HSFT_INTAKE_SENDERS`, `HSFT_INTAKE_SUBJECTS`). | Not set: only the form title is used. | Ian or Macky |
| 19 | Scanned PDFs with no text layer. | `UNSURE`, no OCR in the pilot. | Ian |
| 20 | Can an incomplete decision be reopened? | No: `DECIDED_INCOMPLETE` is final; a corrected form arrives as a new item. | Ian |
| 21 | Report pressures written without a unit (for example "600"). | Not read: `UNIT_MISSING`, so the readable rule raises a blocking flag. kPa is not assumed. | Ian |
| 22 | Which images on a real form are photos. | Images of at least 72 points a side count as photos; smaller ones (logos) are left out, and so is the same image at the same place on more than one page (the GoFormz logo and badge; the trial job now gives Ian's 5 photos, 15 Dec 2026). A photo truly repeated on two pages would be left out too. Unproven beyond the trial job until the shadow run. | Ian, Macky |
| 23 | Layout of the sprinkler sheet readings table on real PDFs. | Read by column under the printed headings, one row per printed row number; rows with no readings are skipped. Unproven until the shadow run. | Macky (GoFormz PDFs pulled by Ian's labelled job numbers), then Ian |
| 24 | Should advisory items appear in the incomplete-form email? | No: the email lists blocking items only. | Ian |
| 25 | Draft recipients (`HSFT_DRAFT_TO`), including which Stefan. | Not set: the draft says "To: to be added by Ian". The greeting uses the first names in the configured addresses. | Macky |
| 26 | How the Pumps field is filled in on the sheet. | Written: yes / no, or a number of pumps (0 means none); anything else is a flag. GoFormz: the tick box right of the printed YES or NO under the label (checked on the trial job, 15 Dec 2026); no box ticked is blank, both ticked is a flag. | Ian |
| 27 | Pre-fill layout (`mappings/prefill.toml`). | Taken from the header cells of Ian's sample workbooks: sprinkler readings at A16:H, hydrant Static and Flow rows at E11:L12, demand points at J16:K17 (sprinkler) and M11:N11 plus O11:P11 (hydrant Demand Pt B, moved from M12:N12 to match Ian's workbook for the trial job, 15 Dec 2026). | Ian |
| 28 | Sprinkler sheet column B (flow) is a formula in Ian's workbook. | The paste block includes the calculated flow (same formula, 2 decimals), which replaces the formula if pasted over it. | Ian |
| 29 | Which pressure goes in the hydrant Flow row. | The Result pressure, as in the curve; the flowing pressure is listed in `not_in_sheet`. | Ian |
| 30 | Sheet columns with no form value (Town Mains suction, pump 2 RPM) and form columns with no sheet column (pump suctions, engine temp, oil pressure, the written flow rate). | Left blank and listed in `not_on_form` / `not_in_sheet`. | Ian |
| 31 | Hydrant pressures noted "with pump". | Placed under pump 1 instead of Towns Main. | Ian |
| 32 | Where the CLI finds `rules/` and `mappings/`. | In the project checkout (`uv run hsft`); packaging them comes with M9 Docker. | Macky |
| 33 | Who may record a decision with `hsft decide`. | Anyone running the CLI, with the reviewer name typed in (free text, not checked against a list); the pilot records Ian's call. | Macky |
| 34 | Re-running `hsft check` after a rule change. | Shows the new result but keeps the suggestion recorded at the first check; the ledger history is not rewritten. | Ian |
| 35 | Incomplete-form draft wording now that forms are pulled from GoFormz by job number: should it still ask for the form to be "sent back to the technical inbox" (`src/hsft/drafts.py:144-145`)? | Unchanged: the draft still says "sent back to the technical inbox". | Ian |
| 36 | How the job number appears in GoFormz form names (labels sheet column "Form name (as shown in GoFormz)"). | `hsft shadow score` takes a run of 5 or more digits as a job number candidate; none or more than one makes the label unmatched, never guessed. If real names do not carry the job number, the shadow run reports it; the matching rule is not changed without a decision. Separately, intake and reading use the leading job number of the form name when a hydrant report's job number field is blank (decision D38, Macky, 15 Dec 2026; flag `JOB_FROM_FORM_NAME`). | Macky (from the shadow run), then Ian |
| 37 | Labels for a job with more than one form of the same Type (a `-v2`, or a sprinkler sheet and a sprinkler test report). | The label is listed as unmatched ("matches N forms"); it is never assigned to one of them. | Macky, Ian |
| 38 | A second hydrant demand point. Ian's workbook for the trial job has Demand Pt B 10 L/s @ 250 kPa, which is not on the form. | Unresolved: the verdict uses the form's duty only (Demand Pt A); Demand Pt B (cells O11:P11) is left blank in the pre-fill. Where the second demand comes from is not known. | Waiting on Ian |
