# utilities_email_tracker

Home Assistant custom integration (HACS) that polls an IMAP mailbox, parses
utility-bill emails with per-provider parsers, and exposes bills through one
sensor. The bills list is consumed by the companion Lovelace card
[ljmerza/utilities_email_tracker_card](https://github.com/ljmerza/utilities_email_tracker_card)
(local checkout: `../utilities_email_tracker_card/`), so **every bill dict
must use the exact standardized schema below** — no extra or missing keys.

Card compatibility (from `dist/utilities-email-tracker-card.js`):

- The card renders each entry of the sensor's `bills` attribute; it reads
  `provider`, `status`, `amount_due` (display string shown verbatim — any
  currency works), `amount_due_value` (fallback only), `due_date_iso`/
  `due_date`, `billing_date_iso`/`billing_date`, and `account_number`.
- Its `provider` filter substring-matches against `provider`/`from`/`subject`,
  and `bill_index` selects by list position — so multi-service providers that
  emit several bills per email (e.g. EWA) must keep a common provider prefix
  (`"EWA Bahrain Electricity"`, `"EWA Bahrain Water"`).
- Any change to the bill schema must stay renderable by this card.

## Standardized bill schema

Each parser returns one of: a bill `dict`, a `list[dict]` of bills, or `None`
(not my email). Every bill — from any parser — must contain exactly these keys:

| Key                | Type          | Notes                                                        |
|--------------------|---------------|--------------------------------------------------------------|
| `id`               | str \| int    | Unique per bill. Coordinator dedupes on this — a parser returning multiple bills from one email MUST suffix the message id (e.g. `f"{message_id}-water"`). |
| `provider`         | str           | Display name shown on the card (e.g. `"EWA Bahrain Water"`). |
| `subject`          | str           | Source email subject.                                        |
| `received`         | str \| None   | Email date (ISO string from the coordinator).                |
| `amount_due`       | str \| None   | Display string with currency (`"$123.45"`, `"2.950 BD"`).    |
| `amount_due_value` | float \| None | Numeric value; summed into `summary.total_amount_due`.       |
| `due_date`         | str \| None   | Display string as printed on the bill.                       |
| `due_date_iso`     | str \| None   | `YYYY-MM-DD`.                                                |
| `status`           | str           | `"due"` \| `"overdue"` (\| `"paid"`).                        |
| `snippet`          | str           | Normalized body capped at `DEFAULT_SNIPPET_LENGTH` (240).    |
| `from_address`     | str \| None   | Sender address.                                              |
| `account_number`   | str \| None   | Provider account number.                                     |
| `billing_date`     | str \| None   | Display string.                                              |
| `billing_date_iso` | str \| None   | `YYYY-MM-DD`.                                                |
| `from`             | str           | Sender display name — only included when non-empty (matches existing parsers). |

Provider-specific data (invoice numbers, consumption, meter ids) must NOT be
added as extra keys; the card expects a uniform shape.
`tests/test_ewa_bahrain.py::test_bill_schema_matches_other_parsers` enforces
schema parity — keep it passing.

## Multi-utility bills (single account, several services)

Some providers bill multiple utilities on one invoice (EWA Bahrain:
electricity + water). Convention, modeled by `parsers/ewa_bahrain.py`:

- Return a **list with one standardized bill per service**, so the UI card
  shows each utility separately.
- Shared invoice fields (account number, due date, status, snippet, dates) are
  duplicated onto every item; each item carries its own `amount_due` /
  `amount_due_value` and a distinct `provider` (`"<Provider> <Service>"`).
- Give each item a unique `id` (`f"{base_id}-{service}"`) or the coordinator's
  dedupe drops all but the first.
- Fall back to a single invoice-total bill when per-service amounts can't be
  extracted.

## Architecture notes

- `coordinator.py` fetches mail with aioimaplib on the event loop (the config
  flow's connection test uses the same `async_connect`), then parses the raw
  messages with mail-parser in an executor job since that's CPU work; PDF
  attachment text (extracted by `pdf.py` with pypdf) is appended to the email
  `body`, so parsers never deal with attachments.
- `pdf.py`, `const.py`, and everything under `parsers/` must stay free of
  `homeassistant` imports — `tests/conftest.py` stubs the package so tests run
  without HA installed.
- Parsers gate on distinctive body content, not the sender address. Helper
  functions (`_normalize`, `_derive_status`, …) are intentionally duplicated
  per parser file; don't refactor them into a shared module as part of an
  unrelated change.
- PDF-based parsers should anchor regexes to unambiguous label text — pypdf
  can jumble adjacent table cells (see the EWA detail-section anchors).

## Testing / tooling

- `uv sync --group dev && uv run pytest tests/` (deps in `pyproject.toml`
  dev group + `uv.lock`; the project is `package = false`).
- The dev group installs the latest Home Assistant through core's
  `pytest-homeassistant` (version equals HA), so `tests/ha/` (config flow,
  setup, diagnostics) runs against the real package. The conftest stub above
  only kicks in when Home Assistant isn't installed, and `tests/ha/` is
  skipped then.
- `requirements_test_min.txt` tests the `hacs.json` minimum on Python 3.13
  with `pytest-homeassistant-custom-component` (`uv venv -p 3.13 /tmp/uet-min
  && uv pip install --python /tmp/uet-min/bin/python -r
  requirements_test_min.txt && /tmp/uet-min/bin/pytest`, outside the repo so
  the dev `.venv` survives). Its manifest pins must match the manifest too. Test
  helpers come from `tests/ha/common.py`, which imports from whichever of the
  two plugins is installed; never install both.
- `uv run mypy` checks the integration with `--strict` (config in
  `pyproject.toml`); CI runs it too.
- Rule-by-rule quality scale status lives in
  `custom_components/utilities_email_tracker/quality_scale.yaml`. Keep it
  honest when adding features.
- Fixture PDFs are generated at test time (`tests/pdf_fixtures.py`) — never
  commit binary PDFs or real customer data (bills contain names/addresses;
  redact everything).
- CI: `.github/workflows/validate.yml` — HACS action, hassfest, and
  `ljmerza/misc-actions/actions/python-test@v2.1.0` (uv-based, a minimum and
  latest HA matrix). The repo is
  not ruff-clean, so don't switch to the misc-actions reusable workflow that
  forces ruff.

## Releases

- `manifest.json` `requirements` stay sorted and `==`-pinned, except for
  libraries Home Assistant ships in `requirements_all.txt`. aioimaplib is
  one, so it's a `>=` floor no higher than the version on the `hacs.json`
  minimum (hassfest rejects an `==` there). Keep the `pyproject.toml` dev
  group and `requirements_test_min.txt` in sync with the manifest.
- Version bumps are separate commits; the release workflow requires the git
  tag to equal the manifest version.
