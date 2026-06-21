"""重复报销检测"""
import logging
from collections import defaultdict

from src.schemas import InvoiceRecord, ExactDup, NearDup

log = logging.getLogger("invoice.rules.duplicate")


class DuplicateDetector:
    """检测重复报销：完全相同 + 高度疑似"""

    def detect(self, records: list[InvoiceRecord]) -> tuple[list[ExactDup], list[NearDup]]:
        """返回 (完全重复对列表, 疑似重复对列表)"""
        exact_dups = self._detect_exact(records)
        near_dups = self._detect_near(records)

        log.info("重复检测完成: 完全重复 %d 对, 疑似重复 %d 对",
                 len(exact_dups), len(near_dups))
        return exact_dups, near_dups

    @staticmethod
    def _detect_exact(records: list[InvoiceRecord]) -> list[ExactDup]:
        """完全重复: 相同发票代码 + 发票号码"""
        invoice_map: dict[tuple[str, str], list[int]] = defaultdict(list)
        for i, r in enumerate(records):
            key = (r.invoice_code, r.invoice_no)
            invoice_map[key].append(i)

        dups = []
        for key, indices in invoice_map.items():
            if len(indices) > 1:
                for j in range(1, len(indices)):
                    dups.append(ExactDup(
                        idx_a=indices[0],
                        idx_b=indices[j],
                        reason=f"发票代码+号码完全相同: {key[0]}/{key[1]}",
                    ))
        return dups

    @staticmethod
    def _detect_near(records: list[InvoiceRecord]) -> list[NearDup]:
        """疑似重复: 相同金额(整数)+开票日期+销售方名称+销售方税号, 不同发票号"""
        near_map: dict[tuple, list[int]] = defaultdict(list)
        for i, r in enumerate(records):
            amt_key = round(r.amount, 0)
            key = (amt_key, str(r.invoice_date), r.seller_name, r.seller_tax_id)
            near_map[key].append(i)

        dups = []
        for key, indices in near_map.items():
            if len(indices) <= 1:
                continue
            # 检查发票号是否不同
            seen = {(records[i].invoice_code, records[i].invoice_no) for i in indices}
            if len(seen) <= 1:
                continue
            for j in range(1, len(indices)):
                i0, i1 = indices[0], indices[j]
                extra = ""
                if records[i0].reimbursee != records[i1].reimbursee:
                    extra = f" (不同报销人: {records[i0].reimbursee} vs {records[i1].reimbursee})"
                dups.append(NearDup(
                    idx_a=i0,
                    idx_b=i1,
                    reason=f"高度疑似重复: 金额≈{key[0]:.0f}, 日期={key[1]}, 销售方={key[2]}{extra}",
                ))
        return dups
