# Open items

Every assumption the code makes that nobody has confirmed yet, and who must answer it. The code
marks these as `PROPOSED_UNCONFIRMED` or flags them; it never treats them as settled.

| # | Item | What the code does now | Who answers |
|---|---|---|---|
| 1 | Pass boundary: is demand exactly on the curve a pass? Ian says "below"; the research note says "on or under". | Equal passes (`PASS_MARGIN_MIN_KPA = 0`) and is flagged `BOUNDARY_EQUAL`. | Ian |
| 2 | Curve that stops short of the demand flow, or starts above it. | Fail with no margin, flagged `CURVE_STOPS_SHORT` or `CURVE_STARTS_ABOVE_DEMAND`. Never extended. | Ian |
| 3 | How Ian's sheet draws the line between readings. | Linear interpolation. | Ian |
| 4 | Sprinkler sheet: which column is which supply curve. One sampled sheet has its plain DISCHARGE KPA reading placed under pump 1 in Ian's workbook. | `mappings/curves.toml`: DISCHARGE KPA is the town main, PUMP 1 and PUMP 2 DISCHARGE KPA are the pumps. | Ian |
| 5 | Hydrant (and sprinkler test report) curve construction. | Static pressure at zero flow, then the flow and pressure in Result; the pump curve when pressures say "with pump". A blank Result leaves one point, so the suggestion fails. | Ian |
| 6 | Pumps fitted but no pump curve has readings. | Blocking flag `PUMP_CURVE_MISSING`; the suggestion itself still follows the tested curves, so it can read PASS with this flag. | Macky, then Ian |
| 7 | Flow coefficients for annubar sizes other than 50 mm (80 and 150 mm seen). | No flow, blocking flag `UNSUPPORTED_ANNUBAR_SIZE`. | Ian, Stefan |
| 8 | Duplicate flow readings on one curve. | Flagged `CURVE_SUSPECT`; the lower pressure is used at that flow. | Ian |
