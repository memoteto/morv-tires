-- The audit trail is append-only: rows can be neither changed nor removed, even by direct SQL.
CREATE TRIGGER audit_log_immutable BEFORE UPDATE ON audit_log
BEGIN SELECT RAISE(ABORT, 'سجل العمليات لا يُعدَّل'); END;
CREATE TRIGGER audit_log_no_delete BEFORE DELETE ON audit_log
BEGIN SELECT RAISE(ABORT, 'سجل العمليات لا يُحذف'); END;
