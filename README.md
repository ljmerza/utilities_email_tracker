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

Needs Home Assistant 2025.8 or newer. aioimaplib is required as
`>=2.0.1`, so it uses whatever version Home Assistant's built-in IMAP
integration already installed instead of fighting over it.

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
| Max messages     | `100`            | Most bills kept on the sensor, newest first. Every message in the window is still downloaded. |

The setup form asks for Email, Password, IMAP server, IMAP port, Use SSL and
Days old. Folder, Days old, Scan interval and Max messages are options you
change later (see below). Max messages caps how many bills the sensor keeps,
newest first. Every message in the `Days old` window is still downloaded and
parsed.

> **Gmail tip:** create an [app password](https://support.google.com/accounts/answer/185833)
> rather than using your account password, and confirm IMAP is enabled in
> Gmail settings.

### Changing settings later

- **Options** (Days old, Folder, Scan interval, Max messages): open the
  integration and click **Configure**. Saving reloads the integration.
- **Server settings** (IMAP server, port, SSL): click the three dots on the
  integration entry and pick **Reconfigure**. The connection is tested before
  anything is saved.
- **Password:** when the mail server starts rejecting the password, Home
  Assistant shows a **Reauthenticate** prompt for the entry. Enter the new
  (app) password there, no need to remove and re-add the account.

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

## How data updates

Every scan interval (30 minutes unless you change it in the options, anywhere
from 5 to 1440) the integration logs in over IMAP, opens the configured
folder read-only, searches for messages from the last `Days old` days, downloads them
without touching their read state and runs every parser over each one. The whole lookback window
is re-read on each poll, so a bill stays on the sensor until its email ages
out of the window. Nothing is ever marked read, moved or deleted.

To refresh sooner, call `homeassistant.update_entity` on the sensor. To poll
on your own schedule instead, open the entry's three-dot menu, pick **System
options**, turn off **Enable polling for updates**, and call
`homeassistant.update_entity` from an automation with whatever time pattern
you want.

If the server can't be reached the sensor goes unavailable and comes back on
the next successful poll, with one log line each way.

## Use cases

- See every upcoming utility bill and its due date in one card instead of
  digging through email.
- Get a phone notification when a bill is overdue or due in the next few days.
- Track the total owed across providers this month on a dashboard.

## Examples

Notify when any bill is overdue:

```yaml
automation:
  - alias: "Utility bill overdue"
    triggers:
      - trigger: template
        value_template: >
          {{ state_attr('sensor.you_example_com_utility_bills', 'summary')
             .overdue_count | default(0) > 0 }}
    actions:
      - action: notify.notify
        data:
          title: "Bill overdue"
          message: >
            {{ state_attr('sensor.you_example_com_utility_bills', 'summary')
               .overdue_count }} utility bill(s) are past due.
```

Show the total due and the next due date in a Markdown card:

```yaml
type: markdown
content: >
  {% set s = state_attr('sensor.you_example_com_utility_bills', 'summary') %}
  **Total due:** {{ s.total_amount_due }}
  **Next due:** {{ s.next_due_date or 'nothing due' }}
```

Swap `sensor.you_example_com_utility_bills` for your own entity id.

## Known limitations

- Only the bundled providers are recognized. Bills from anyone else are
  ignored until a parser is added for them.
- Parsers match the text of the provider's email, so a redesigned email can
  stop a provider from parsing until the parser is updated.
- Login is username + password only. Servers that only allow OAuth logins
  (Microsoft 365 / Exchange Online, for example) won't work.
- `total_amount_due` adds up the numbers from every provider, so it mixes
  currencies if your bills are in more than one.
- Password-protected or malformed PDF attachments are skipped, and only the
  first 3 PDFs / 5 MB / 10 pages of an email are read.
- With Use SSL on, the server's certificate is checked against Home
  Assistant's certifi CA bundle, not the system trust store. A self-hosted
  mail server whose CA is only in the system store fails the connection, and
  there's no option to skip the check.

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
- **"Mail folder not found" repair:** the folder set in the options doesn't
  exist on the server. Fix the name under **Configure** (for Gmail, use the
  label name).
- **Reauthenticate prompt:** the server rejected the saved password. Enter a
  new app password in the prompt.
- **Can't connect after turning Use SSL off:** a lot of servers won't take a
  password without TLS. Turn Use SSL back on under **Reconfigure**.
- **Reporting a parser bug:** download the diagnostics from the integration's
  three-dot menu and attach them to the issue. Credentials, account numbers,
  names, addresses and email subjects are redacted.

## Removal

1. Go to **Settings → Devices & Services**, open **Utilities Email Tracker**,
   and delete each account entry from its three-dot menu.
2. If you installed through HACS, remove the integration in HACS. For a manual
   install, delete `config/custom_components/utilities_email_tracker/`.
3. Restart Home Assistant.

Removing the integration doesn't touch your mailbox. Revoke the app password
in your email account if you made one just for this.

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
