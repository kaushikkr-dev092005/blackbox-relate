"""Synthetic historical incidents: the cross-run memory seed.

EVERY ROW HERE IS INVENTED for this demo. None is real-world data. Each is stored with
`synthetic: true` and shown as such in the README and the viewer.
"""
from __future__ import annotations

from blackbox.embedding import embed

# id, title, kind (index pre-filter), symbol_kind (what the fix touched), signature, fix_summary
INCIDENTS = [
    ("INC-001", "Shipping fee a cent short on half-cent rates", "rounding", "function",
     "AssertionError: assert Decimal('4.17') == Decimal('4.18') in shipping_fee for a parcel priced at a half-cent "
     "rate; the fee used the shared quantize helper, which rounds half to even",
     "Fees shown to buyers must round half-up, but the shared quantize helper has to stay half-even because "
     "another module depends on it. Round the fee with a dedicated half-up step at the fee computation and leave "
     "the shared helper alone."),
    ("INC-002", "Revenue report short by one cent", "rounding", "function",
     "AssertionError: assert Decimal('10.12') == Decimal('10.13') revenue summary subtotal half cent invoice",
     "Report totals inherit rounding from line totals. Fix the line total rounding, then re-run the report tests."),
    ("INC-003", "Tax changed after a helper edit", "rounding", "function",
     "AssertionError: assert Decimal('0.13') == Decimal('0.12') tax_amount exact half cent half even regression",
     "Revert the helper change. The tax authority requires half-even rounding. Add a separate half-up helper "
     "for customer-facing code."),
    ("INC-004", "Currency conversion drifts a cent", "rounding", "function",
     "AssertionError: assert Decimal('0.63') == Decimal('0.62') convert half even rate 1.25",
     "ISO 4217 conversions round half-even; do not share the customer-facing rounding mode with conversions."),
    ("INC-005", "Export fails on missing directory", "io", "function",
     "FileNotFoundError: [Errno 2] No such file or directory: 'out/report.csv' in write_report",
     "Create the output directory before writing and fail with the path in the message."),
    ("INC-006", "Negative quantity accepted", "validation", "method",
     "ValueError: value must be positive, got -1 in require_positive called from LineItem.__init__",
     "Validate quantity at the constructor and add a test for zero and negative values."),
    ("INC-007", "Payment gateway call times out", "timeout", "function",
     "TimeoutError: timed out after 30s in apply_payment while contacting the payment gateway",
     "Add a bounded retry with backoff and surface the timeout to the caller."),
    ("INC-008", "Due dates shift by one day", "dates", "function",
     "AssertionError: assert datetime.date(2026, 1, 1) == datetime.date(2025, 12, 31) in due_date timezone",
     "Use dates, not datetimes, for invoice terms and never convert through local time."),
    ("INC-009", "Duplicate invoice numbers under load", "concurrency", "method",
     "IntegrityError: duplicate key value violates unique constraint invoice number race between two writers",
     "Allocate invoice numbers in one writer and reject duplicates at the constraint."),
    ("INC-010", "Unknown region crashes tax lookup", "validation", "function",
     "KeyError: 'ZZ' in tax_rate_for while reading RATES for an unsupported region",
     "Validate the region before the table lookup and raise a clear ValueError."),
    ("INC-011", "Accented names break column padding", "text", "function",
     "AssertionError: assert 'Zoe  ' == 'Zoe ' in pad_right width with combining characters",
     "Pad by display width, not by code points."),
    ("INC-012", "Report rendering slow on large inputs", "performance", "function",
     "TimeoutError: render_report exceeded 5s for 10000 invoices quadratic string concatenation",
     "Build the report with a list and a single join."),
]


def incident_rows() -> list[dict]:
    rows = []
    for iid, title, kind, symbol_kind, signature, fix in INCIDENTS:
        rows.append({"id": iid, "title": title, "kind": kind, "symbol_kind": symbol_kind, "signature": signature,
                     "fix_summary": fix, "synthetic": True, "seq": 0, "embedding": embed(f"{title} {signature}")})
    return rows


def seed_incidents(conn) -> int:
    rows = incident_rows()
    conn.execute(
        "UNWIND $r AS r CREATE (:HistoricalIncident {id: r.id, title: r.title, kind: r.kind, "
        "symbol_kind: r.symbol_kind, signature: r.signature, fix_summary: r.fix_summary, synthetic: r.synthetic, "
        "seq: r.seq, embedding: vector(r.embedding, 256, FLOAT32)})", {"r": rows})
    return len(rows)
