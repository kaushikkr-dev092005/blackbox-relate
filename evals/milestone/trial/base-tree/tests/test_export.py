from ledger import export
from ledger.invoice import Invoice


def test_export_csv_header():
    assert export.export_csv(Invoice([])).splitlines()[0] == "sku,qty,total"


def test_export_csv_row_has_three_columns():
    """A spreadsheet reads one cell per comma: every data row must stay at three columns, including large totals."""
    out = export.export_csv(Invoice([("BULK-1", 10, 12345)]))
    row = out.splitlines()[1]
    assert row.startswith("BULK-1,10,")
    assert len(row.split(",")) == 3
