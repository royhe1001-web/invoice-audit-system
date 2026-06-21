"""CSV 导出"""
import csv
import logging
from pathlib import Path

from src.schemas import InvoiceRecord, AuthResult, ExactDup, NearDup, RiskScore

log = logging.getLogger("invoice.reporting.csv")


def export_abnormal_csv(
    path: Path,
    records: list[InvoiceRecord],
    risk_scores: list[RiskScore],
    auth_results: list[AuthResult],
    compliance_issues: list[list[str]],
    dup_indices: set[int],
):
    """导出中高风险发票异常清单"""
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=[
            "发票代码", "发票号码", "发票类型", "销售方名称",
            "不含税金额", "税额", "价税合计", "开票日期",
            "报销人", "报销部门", "报销类别",
            "真伪问题", "合规问题", "重复标记", "风险评分", "风险等级",
        ])
        writer.writeheader()
        for s in risk_scores:
            if s.level not in ("高风险", "中风险"):
                continue
            r = records[s.index]
            ar = auth_results[s.index]
            ci = compliance_issues[s.index]
            writer.writerow({
                "发票代码": r.invoice_code,
                "发票号码": r.invoice_no,
                "发票类型": r.invoice_type,
                "销售方名称": r.seller_name,
                "不含税金额": r.amount,
                "税额": r.tax_amount,
                "价税合计": r.total_amount,
                "开票日期": str(r.invoice_date),
                "报销人": r.reimbursee,
                "报销部门": r.department,
                "报销类别": r.category,
                "真伪问题": "; ".join(ar.issues) if ar.issues else "无",
                "合规问题": "; ".join(ci) if ci else "无",
                "重复标记": "是" if s.index in dup_indices else "否",
                "风险评分": s.score,
                "风险等级": s.level,
            })
    log.info("异常清单已保存: %s", path)


def export_duplicate_csv(
    path: Path,
    records: list[InvoiceRecord],
    exact_dups: list[ExactDup],
    near_dups: list[NearDup],
):
    """导出重复报销详情"""
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=[
            "类型", "记录A_发票号", "记录A_报销人", "记录A_金额",
            "记录B_发票号", "记录B_报销人", "记录B_金额", "原因",
        ])
        writer.writeheader()
        for d in exact_dups:
            a, b = records[d.idx_a], records[d.idx_b]
            writer.writerow({
                "类型": "完全重复",
                "记录A_发票号": f"{a.invoice_code}/{a.invoice_no}",
                "记录A_报销人": a.reimbursee,
                "记录A_金额": a.total_amount,
                "记录B_发票号": f"{b.invoice_code}/{b.invoice_no}",
                "记录B_报销人": b.reimbursee,
                "记录B_金额": b.total_amount,
                "原因": d.reason,
            })
        for d in near_dups:
            a, b = records[d.idx_a], records[d.idx_b]
            writer.writerow({
                "类型": "疑似重复",
                "记录A_发票号": f"{a.invoice_code}/{a.invoice_no}",
                "记录A_报销人": a.reimbursee,
                "记录A_金额": a.total_amount,
                "记录B_发票号": f"{b.invoice_code}/{b.invoice_no}",
                "记录B_报销人": b.reimbursee,
                "记录B_金额": b.total_amount,
                "原因": d.reason,
            })
    log.info("重复详情已保存: %s", path)
