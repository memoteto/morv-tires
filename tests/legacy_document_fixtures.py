"""Build explicitly synthetic legacy return states for recognition/report refusal tests."""
from morv.infra import document_seals
from morv.infra.db.connection import transaction


def seed_legacy_return(con, sale_id, number, key, day, reason="synthetic"):
    # Deliberately retain the historical interest inconsistency under test,
    # but provide the matching zero-value line required by document sealing.
    with transaction(con):
        entry = con.execute("SELECT journal_entry_id FROM sales WHERE id=?", (sale_id,)).fetchone()[0]
        line = con.execute("SELECT id FROM sale_lines WHERE sale_id=? ORDER BY line_no LIMIT 1",
                           (sale_id,)).fetchone()[0]
        rid = con.execute("SELECT coalesce(max(id),0)+1 FROM sale_returns").fetchone()[0]
        document_seals.prepare(con, "sale_return", rid, 1)
        con.execute("INSERT INTO sale_returns (id, number, request_key, payload_hash, sale_id, return_date, "
                    "total, cost_total, reason, refund_method, journal_entry_id) "
                    "VALUES (?,?,?,'legacy',?,?,0,0,?,'installment',?)",
                    (rid, number, key, sale_id, day, reason, entry))
        con.execute("INSERT INTO sale_return_lines (return_id,line_no,sale_line_id,qty,condition,value,cost) "
                    "VALUES (?,1,?,1,'sound',0,0)", (rid, line))
        document_seals.seal(con, "sale_return", rid)
