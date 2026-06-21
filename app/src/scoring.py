"""风险综合评分"""
import logging

from src.schemas import AuthResult, ExactDup, NearDup, InvoiceRecord, RiskScore

log = logging.getLogger("invoice.scoring")


class RiskScorer:
    """三链风险评分：真伪(40) + 合规(30) + 重复(30) = 100"""

    def score(
        self,
        records: list[InvoiceRecord],
        auth_results: list[AuthResult],
        compliance_issues: list[list[str]],
        exact_dups: list[ExactDup],
        near_dups: list[NearDup],
    ) -> list[RiskScore]:
        total = len(records)

        # 收集命中索引
        fake_indices = {i for i, r in enumerate(auth_results) if r.is_suspected_fake}
        non_comp_indices = {i for i, il in enumerate(compliance_issues) if il}
        dup_indices = set()
        for d in exact_dups:
            dup_indices.add(d.idx_a)
            dup_indices.add(d.idx_b)
        for d in near_dups:
            dup_indices.add(d.idx_a)
            dup_indices.add(d.idx_b)

        scores = []
        for i in range(total):
            score = 0
            reasons = []

            if i in fake_indices:
                score += 40
                reasons.append(f"假发票嫌疑: {'; '.join(auth_results[i].issues[:3])}")

            if i in non_comp_indices:
                score += 30
                reasons.append(f"合规问题: {'; '.join(compliance_issues[i][:3])}")

            if i in dup_indices:
                score += 30
                reasons.append("重复报销嫌疑")

            scores.append(RiskScore(
                index=i,
                score=min(score, 100),
                reasons=" | ".join(reasons) if reasons else "正常",
                level="高风险" if score >= 60 else ("中风险" if score >= 30 else "低风险"),
            ))

        high = sum(1 for s in scores if s.level == "高风险")
        mid = sum(1 for s in scores if s.level == "中风险")
        low = sum(1 for s in scores if s.level == "低风险")
        log.info("评分完成: 高风险 %d, 中风险 %d, 低风险 %d", high, mid, low)

        return scores
