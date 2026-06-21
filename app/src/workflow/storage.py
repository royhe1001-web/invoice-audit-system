"""审批记录持久化（SQLite）"""
import logging
import sqlite3
from pathlib import Path

from src.schemas import ApprovalRecord, ApprovalStatus

log = logging.getLogger("invoice.workflow.storage")

_CREATE_TABLE = """
CREATE TABLE IF NOT EXISTS approvals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice_code TEXT NOT NULL,
    invoice_no TEXT NOT NULL,
    status TEXT NOT NULL,
    operator TEXT NOT NULL,
    comment TEXT DEFAULT '',
    timestamp TEXT NOT NULL
)
"""

_INSERT = """
INSERT INTO approvals (invoice_code, invoice_no, status, operator, comment, timestamp)
VALUES (?, ?, ?, ?, ?, ?)
"""

_QUERY_BY_INVOICE = """
SELECT invoice_code, invoice_no, status, operator, comment, timestamp
FROM approvals
WHERE invoice_code = ? AND invoice_no = ?
ORDER BY timestamp
"""

_QUERY_ALL = """
SELECT invoice_code, invoice_no, status, operator, comment, timestamp
FROM approvals
ORDER BY timestamp DESC
"""

_QUERY_LATEST_STATUS = """
SELECT invoice_code, invoice_no, status, operator, comment, timestamp
FROM approvals
WHERE id IN (
    SELECT MAX(id) FROM approvals GROUP BY invoice_code, invoice_no
)
"""

_QUERY_BY_STATUS = """
SELECT invoice_code, invoice_no, status, operator, comment, timestamp
FROM approvals
WHERE id IN (
    SELECT MAX(id) FROM approvals GROUP BY invoice_code, invoice_no
)
AND status = ?
"""


class ApprovalStore:
    """SQLite 审批记录存储"""

    def __init__(self, db_path: Path = Path("approvals.db")):
        self.db_path = db_path
        self._init_db()

    def _init_db(self):
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(_CREATE_TABLE)
        log.info("审批数据库初始化: %s", self.db_path)

    def save(self, record: ApprovalRecord):
        """保存一条审批记录"""
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(_INSERT, (
                record.invoice_code,
                record.invoice_no,
                record.status.value,
                record.operator,
                record.comment,
                record.timestamp,
            ))

    def query_by_invoice(self, invoice_code: str, invoice_no: str) -> list[ApprovalRecord]:
        """查询某张发票的审批历史"""
        with sqlite3.connect(self.db_path) as conn:
            rows = conn.execute(_QUERY_BY_INVOICE, (invoice_code, invoice_no)).fetchall()
        return [self._row_to_record(r) for r in rows]

    def query_all(self, limit: int = 100) -> list[ApprovalRecord]:
        """查询最近的审批记录"""
        with sqlite3.connect(self.db_path) as conn:
            rows = conn.execute(_QUERY_ALL + " LIMIT ?", (limit,)).fetchall()
        return [self._row_to_record(r) for r in rows]

    def query_latest_status_map(self) -> dict[tuple[str, str], ApprovalRecord]:
        """查询每张发票的最新审批状态，返回 {(code, no): ApprovalRecord}"""
        with sqlite3.connect(self.db_path) as conn:
            rows = conn.execute(_QUERY_LATEST_STATUS).fetchall()
        return {(r[0], r[1]): self._row_to_record(r) for r in rows}

    def query_by_status(self, status: ApprovalStatus) -> list[ApprovalRecord]:
        """查询指定状态的发票（最新记录）"""
        with sqlite3.connect(self.db_path) as conn:
            rows = conn.execute(_QUERY_BY_STATUS, (status.value,)).fetchall()
        return [self._row_to_record(r) for r in rows]

    @staticmethod
    def _row_to_record(row: tuple) -> ApprovalRecord:
        return ApprovalRecord(
            invoice_code=row[0],
            invoice_no=row[1],
            status=ApprovalStatus(row[2]),
            operator=row[3],
            comment=row[4],
            timestamp=row[5],
        )
