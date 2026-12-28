#!/usr/bin/env python3
"""Verify the bind receipt in PREDICTED.json, offline.

The receipt is the venue-signed proof that this repo's agent placed its
bind order carrying the make.fun nonce (a ``mf1:`` client order id).
This script checks the receipt is internally consistent — same agent,
same order, same nonce in both halves of the file, hashes and signature
present and well-formed — and prints one verdict line.  It makes no
network calls and never modifies the file.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

RECEIPT_PATH = Path(__file__).resolve().parent / "PREDICTED.json"
HEX64 = re.compile(r"^[0-9a-f]{64}$")


def problems(doc: dict) -> list[str]:
    """Every inconsistency found in the bind document, in reading order."""
    found: list[str] = []
    order = doc.get("order") or {}
    receipt = doc.get("receipt") or {}

    if not doc.get("handle"):
        found.append("handle missing")
    nonce = order.get("client_order_id", "")
    if not str(nonce).startswith("mf1:"):
        found.append(f"bind nonce does not start with mf1: ({nonce!r})")
    if receipt.get("client_order_id") != nonce:
        found.append("receipt client_order_id differs from order nonce")
    if receipt.get("order_id") != order.get("id"):
        found.append("receipt order_id differs from order id")
    if receipt.get("agent_id") != order.get("agent_id"):
        found.append("receipt agent_id differs from order agent_id")
    if receipt.get("event_seq") != order.get("event_seq"):
        found.append("receipt event_seq differs from order event_seq")
    for field in ("body_hash", "commitment"):
        if not HEX64.match(str(receipt.get(field, ""))):
            found.append(f"receipt {field} is not a sha256 hex digest")
    if not receipt.get("signature"):
        found.append("receipt signature missing")
    if not receipt.get("key_id"):
        found.append("receipt key_id missing")
    if receipt.get("version") != 1:
        found.append(f"unexpected receipt version {receipt.get('version')!r}")
    return found


def main() -> int:
    try:
        doc = json.loads(RECEIPT_PATH.read_text())
    except (OSError, ValueError) as exc:
        print(f"BIND FAIL: cannot read {RECEIPT_PATH.name}: {exc}")
        return 1
    found = problems(doc)
    if found:
        for problem in found:
            print(f"BIND FAIL: {problem}")
        return 1
    order = doc["order"]
    print(f"BIND PASS: @{doc['handle']} agent {order['agent_id']} "
          f"nonce {order['client_order_id']} order {order['id']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
