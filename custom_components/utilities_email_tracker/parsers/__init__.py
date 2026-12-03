"""Email parsing helpers for Utilities Email Tracker."""
from __future__ import annotations

import logging
from typing import Any

from .duke_energy import parse_duke_energy
from .enbridge_gas import parse_enbridge_gas
from .ewa_bahrain import parse_ewa_bahrain
from .psnc_energy import parse_psnc_energy
from .raleigh_water import parse_raleigh_water
from .truist_mortgage import parse_truist_mortgage

_LOGGER = logging.getLogger(__name__)

PARSERS = [
    ("duke_energy", parse_duke_energy),
    ("enbridge_gas", parse_enbridge_gas),
    ("ewa_bahrain", parse_ewa_bahrain),
    ("psnc_energy", parse_psnc_energy),
    ("raleigh_water", parse_raleigh_water),
    ("truist_mortgage", parse_truist_mortgage),
]


def extract_bills(emails: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Run available parsers over the provided emails."""
    bills: list[dict[str, Any]] = []

    for email in emails:
        for parser_name, parser in PARSERS:
            try:
                parsed = parser(email)
            except Exception as err:  # pragma: no cover - defensive
                _LOGGER.debug("Parser %s failed: %s", parser_name, err)
                continue

            if not parsed:
                continue

            # Each parser can return a single bill or list of bills
            if isinstance(parsed, dict):
                parsed = [parsed]

            if not isinstance(parsed, list):
                _LOGGER.debug(
                    "Parser %s returned unsupported payload for message %s",
                    parser_name,
                    email.get("message_id"),
                )
                continue

            bills.extend(parsed)

    return bills
