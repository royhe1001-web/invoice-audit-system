"""审批状态机"""
import logging
from datetime import datetime

from src.schemas import ApprovalRecord, ApprovalStatus
from src.workflow.storage import ApprovalStore

log = logging.getLogger("invoice.workflow.engine")


class ApprovalEngine:
    """审批引擎：通过 / 驳回 / 人工复核"""

    def __init__(self, store: ApprovalStore | None = None):
        self.store = store or ApprovalStore()

    def approve(self, invoice_code: str, invoice_no: str,
                operator: str, comment: str = "") -> ApprovalRecord:
        """审批通过"""
        return self._submit(invoice_code, invoice_no, ApprovalStatus.APPROVED, operator, comment)

    def reject(self, invoice_code: str, invoice_no: str,
               operator: str, reason: str = "") -> ApprovalRecord:
        """驳回"""
        return self._submit(invoice_code, invoice_no, ApprovalStatus.REJECTED, operator, reason)

    def mark_review(self, invoice_code: str, invoice_no: str,
                    operator: str, comment: str = "") -> ApprovalRecord:
        """标记人工复核"""
        return self._submit(invoice_code, invoice_no, ApprovalStatus.REVIEW, operator, comment)

    def get_history(self, invoice_code: str, invoice_no: str) -> list[ApprovalRecord]:
        """查询审批历史"""
        return self.store.query_by_invoice(invoice_code, invoice_no)

    def get_recent(self, limit: int = 100) -> list[ApprovalRecord]:
        """查询最近审批记录"""
        return self.store.query_all(limit)

    def get_status_map(self) -> dict[tuple[str, str], ApprovalRecord]:
        """获取每张发票的最新审批状态"""
        return self.store.query_latest_status_map()

    def get_approved_invoices(self) -> list[ApprovalRecord]:
        """获取所有已通过的发票"""
        return self.store.query_by_status(ApprovalStatus.APPROVED)

    def get_rejected_invoices(self) -> list[ApprovalRecord]:
        """获取所有已驳回的发票"""
        return self.store.query_by_status(ApprovalStatus.REJECTED)

    def get_stats(self) -> dict:
        """审批统计"""
        status_map = self.get_status_map()
        total = len(status_map)
        approved = sum(1 for r in status_map.values() if r.status == ApprovalStatus.APPROVED)
        rejected = sum(1 for r in status_map.values() if r.status == ApprovalStatus.REJECTED)
        review = sum(1 for r in status_map.values() if r.status == ApprovalStatus.REVIEW)
        return {
            "已审批总数": total,
            "已通过": approved,
            "已驳回": rejected,
            "待复核": review,
            "通过率": f"{approved / total * 100:.1f}%" if total else "N/A",
            "驳回率": f"{rejected / total * 100:.1f}%" if total else "N/A",
        }

    def _submit(self, invoice_code: str, invoice_no: str,
                status: ApprovalStatus, operator: str, comment: str) -> ApprovalRecord:
        record = ApprovalRecord(
            invoice_code=invoice_code,
            invoice_no=invoice_no,
            status=status,
            operator=operator,
            comment=comment,
            timestamp=datetime.now().isoformat(),
        )
        self.store.save(record)
        log.info("审批: %s/%s -> %s (操作人: %s)",
                 invoice_code, invoice_no, status.value, operator)
        return record
