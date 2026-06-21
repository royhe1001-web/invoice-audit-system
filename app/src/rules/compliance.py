"""合规性检查"""
import datetime
import logging

from src.config import InvoiceConfig
from src.schemas import InvoiceRecord

log = logging.getLogger("invoice.rules.compliance")


class ComplianceChecker:
    """合规性检查：购买方、预算、报销期限、类别匹配"""

    def __init__(self, config: InvoiceConfig):
        self.config = config

    def check(self, record: InvoiceRecord) -> list[str]:
        """单条记录合规检查，返回问题列表"""
        issues = []
        cfg = self.config
        today = datetime.date.today()

        # 购买方名称
        if record.buyer_name != cfg.company_name:
            issues.append(f"购买方名称不匹配: '{record.buyer_name}' (应为 '{cfg.company_name}')")

        # 购买方税号
        if record.buyer_tax_id != cfg.company_tax_id:
            issues.append(f"购买方税号不匹配: '{record.buyer_tax_id}' (应为 '{cfg.company_tax_id}')")

        # 开票日期不能在未来
        if record.invoice_date and record.invoice_date > today:
            issues.append(f"开票日期在未来: {record.invoice_date}")

        # 报销期限
        if record.invoice_date and record.reimbursement_date:
            delta = (record.reimbursement_date - record.invoice_date).days
            if delta > cfg.reimbursement_window_days:
                issues.append(f"报销超期: 开票 {record.invoice_date}, 报销 {record.reimbursement_date} "
                              f"(间隔 {delta} 天, 上限 {cfg.reimbursement_window_days} 天)")
            elif delta < 0:
                issues.append(f"报销日期早于开票日期: 开票 {record.invoice_date}, 报销 {record.reimbursement_date}")

        # 部门预算
        budget = cfg.dept_budget.get(record.department, 50000)
        if record.total_amount > budget:
            issues.append(f"金额超部门预算: {record.total_amount:.2f} > {record.department} 预算 {budget:.2f}")

        # 发票类型与类别匹配
        allowed = cfg.invoice_category_map.get(record.invoice_type, [])
        if allowed and record.category not in allowed:
            issues.append(f"发票类型不匹配: {record.invoice_type} 不能报销 '{record.category}' (允许: {allowed})")

        return issues

    def check_batch(self, records: list[InvoiceRecord]) -> list[list[str]]:
        """批量合规检查"""
        results = [self.check(r) for r in records]
        non_comp = sum(1 for il in results if il)
        log.info("合规检查完成: 不合规 %d 条 (%.2f%%)",
                 non_comp, non_comp / len(records) * 100 if records else 0)
        return results
