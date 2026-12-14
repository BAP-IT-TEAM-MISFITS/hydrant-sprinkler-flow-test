# Synthetic fixtures

Small text specs only. The tests turn them into PDFs and `.eml` files in a temporary folder at test
time (`tests/_fixtures.py`); no PDF, image or `.eml` is stored here. Every job number, site, name
and value is made up. Domains are `example.com`, which is reserved for examples.

- `forms/*.toml`: one form each. `title` is the printed form title; each entry of `rows` is one
  printed line of alternating label and value cells. `scan = true` makes a PDF with no text layer.
- `mailbox.toml`: the synthetic technical inbox: `.eml` messages, a loose PDF and a text file.
