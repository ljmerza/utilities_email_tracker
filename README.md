# Utilities Email Tracker

<p align="center">
<img src="https://img.shields.io/github/stars/ljmerza/utilities_email_tracker?style=for-the-badge&label=Stars&color=orange" alt="Stars">
<a href="https://github.com/ljmerza/utilities_email_tracker/releases"><img src="https://img.shields.io/github/downloads/ljmerza/utilities_email_tracker/total?style=for-the-badge&label=Downloads&color=blue" alt="Downloads"></a>
<a href="https://github.com/ljmerza/utilities_email_tracker/releases/latest"><img src="https://img.shields.io/github/v/release/ljmerza/utilities_email_tracker?style=for-the-badge&color=purple" alt="Version"></a>
<a href="https://github.com/ljmerza/utilities_email_tracker/actions/workflows/release.yml"><img src="https://img.shields.io/github/actions/workflow/status/ljmerza/utilities_email_tracker/release.yml?style=for-the-badge&label=Build" alt="Build"></a>
<a href="https://github.com/ljmerza/utilities_email_tracker/blob/main/LICENSE"><img src="https://img.shields.io/github/license/ljmerza/utilities_email_tracker?style=for-the-badge&label=License&color=green" alt="License"></a>
<a href="https://github.com/hacs/integration"><img src="https://img.shields.io/badge/HACS-Default-41BDF5?style=for-the-badge" alt="HACS Default"></a>
</p>

<p align="center">
<a href="https://www.buymeacoffee.com/JMISm06AD"><img src="https://img.shields.io/badge/Buy%20Me%20A%20Coffee-FFDD00?style=for-the-badge&logo=buy-me-a-coffee&logoColor=black" alt="Buy Me A Coffee"></a>
</p>

A Home Assistant custom integration that polls an IMAP mailbox for utility-bill
emails, parses them with provider-specific extractors, and exposes the results
as a sensor with detailed attributes.

## Features

- IMAP polling over SSL with configurable server, port, folder, and scan interval
- Extracts text from PDF bill attachments (capped at 3 PDFs / 5 MB / 10 pages
  per email), so providers that only attach the bill as a PDF still parse
- Pluggable per-provider parsers — current bundled parsers:
  - Duke Energy
  - Enbridge Gas (eBill notifications)
  - EWA Bahrain (Electricity and Water Authority — PDF bills)
  - PSNC Energy (Piedmont Natural Gas)
  - City of Raleigh Water
  - Truist Mortgage
- Single sensor per account whose state is the count of bills found in the
  configured lookback window
- Attributes expose individual bills, totals/summary, and last-update timestamp
- Fully UI-configured via Home Assistant config flow

## Installation

### HACS (recommended)

1. Open HACS in Home Assistant.
2. Search for **Utilities Email Tracker** under Integrations and install.
3. Restart Home Assistant.

### Manual

Copy `custom_components/utilities_email_tracker/` into your Home Assistant
`config/custom_components/` directory and restart.

## Configuration

After installation, add the integration via **Settings → Devices & Services →
Add Integration → Utilities Email Tracker**.

| Field            | Default          | Notes                                                              |
|------------------|------------------|--------------------------------------------------------------------|
| Email            | —                | Mailbox address used for IMAP login.                               |
| Password         | —                | App password recommended (e.g. Gmail app password).                |
| IMAP server      | `imap.gmail.com` | Hostname of the IMAP server.                                       |
| IMAP port        | `993`            | TLS/SSL port.                                                      |
| Use SSL          | `true`           | Disable only for non-SSL servers.                                  |
| Folder           | `INBOX`          | Mailbox/folder to scan.                                            |
| Days old         | `30`             | Lookback window for messages.                                      |
| Scan interval    | `30` minutes     | How often the coordinator polls.                                   |
| Max messages     | `100`            | Upper bound per poll to avoid expensive scans.                     |

> **Gmail tip:** create an [app password](https://support.google.com/accounts/answer/185833)
> rather than using your account password, and confirm IMAP is enabled in
> Gmail settings.

## UI card

Use the companion Lovelace card to display bills:
[**utilities_email_tracker_card**](https://github.com/ljmerza/utilities_email_tracker_card)
— shows provider, amount due, due date, billing period, masked account number,
and an overdue badge, with per-provider filtering.

## Sensor

The integration creates one sensor per configured account:

- **State:** number of bills detected in the lookback window
- **Attributes:**
  - `bills` — list of parsed bill objects (provider, amount, due date, account
    number, billing date, source email metadata)
  - `summary` — aggregate totals and per-provider rollups
  - `count` — same as the state
  - `last_update` — ISO timestamp of the last successful poll

## Adding a new provider parser

Parsers live in `custom_components/utilities_email_tracker/parsers/`. Each
parser is a pure function that takes a single email dict and returns either:

- a `dict` describing one bill,
- a `list[dict]` of bills, or
- `None` if the email isn't relevant.

The email dict's `body` contains the HTML or plain-text body, with text
extracted from any PDF attachments appended after it — parsers need no
attachment awareness.

To add a parser:

1. Create `parsers/<provider>.py` exporting a `parse_<provider>(email)` function.
2. Register it in `parsers/__init__.py` by appending a `(name, callable)` tuple
   to the `PARSERS` list.
3. Restart Home Assistant.

Parsers should match on sender + subject before doing expensive body parsing,
and should fail closed (return `None`) on anything unexpected — `extract_bills`
already swallows parser exceptions.

## Troubleshooting

- **No bills appear:** raise `Days old` and confirm the matching emails are in
  the configured `Folder`.
- **Auth errors:** verify IMAP is enabled and you're using an app password
  where required (Gmail, Outlook with 2FA, etc.).
- **PDF bill not parsed:** password-protected or malformed PDF attachments are
  skipped; enable debug logging to see why an attachment was ignored.
- **Debug logs:** add the following to `configuration.yaml` and restart:
  ```yaml
  logger:
    default: warning
    logs:
      custom_components.utilities_email_tracker: debug
  ```

## Contributing

Issues and pull requests welcome at
<https://github.com/ljmerza/utilities_email_tracker>. New parsers and bug
reports for existing ones are particularly appreciated — include a redacted
sample of the email subject/body so the regex can be exercised.

To run the tests locally (requires [uv](https://docs.astral.sh/uv/)):

```bash
uv sync --group dev
uv run pytest tests/
```

## License

[MIT](LICENSE)
