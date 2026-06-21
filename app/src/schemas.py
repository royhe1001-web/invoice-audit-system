"""核心数据容器"""
from dataclasses import dataclass, field
from datetime import date
from enum import Enum
from typing import Optional


class ApprovalStatus(Enum):
    PENDING = "待审核"
    APPROVED = "已通过"
    REJECTED = "已驳回"
    REVIEW = "人工复核"


# 数电发票类型名称
DIGITAL_INVOICE_TYPES = {"数电发票", "全电发票", "数字化电子发票", "数电票"}


@dataclass
class InvoiceRecord:
    """发票记录，18 个核心字段"""
    # 身份标识
    invoice_code: str = ""          # 发票代码，12位数字（数电发票为空）
    invoice_no: str = ""            # 发票号码，8位数字（数电发票为20位）
    check_code: str = ""            # 校验码，6-20位字符
    # 交易主体
    buyer_name: str = ""            # 购买方名称
    buyer_tax_id: str = ""          # 购买方税号，18位
    seller_name: str = ""           # 销售方名称
    seller_tax_id: str = ""         # 销售方税号，18位
    # 票种信息
    invoice_type: str = ""          # 发票类型
    item_name: str = ""             # 货物或服务名称
    # 金额
    amount: float = 0.0             # 不含税金额
    tax_rate: float = 0.0           # 税率
    tax_amount: float = 0.0         # 税额
    total_amount: float = 0.0       # 价税合计
    # 日期
    invoice_date: Optional[date] = None   # 开票日期
    reimbursement_date: Optional[date] = None  # 报销日期
    # 业务
    reimbursee: str = ""            # 报销人
    department: str = ""            # 报销部门
    category: str = ""              # 报销类别

    @property
    def is_digital(self) -> bool:
        """是否为数电发票（无发票代码，号码为20位）"""
        return (
            self.invoice_type in DIGITAL_INVOICE_TYPES
            or (not self.invoice_code and len(self.invoice_no) == 20)
        )


@dataclass
class AuthResult:
    """真伪校验结果"""
    record: InvoiceRecord
    issues: list[str] = field(default_factory=list)
    is_suspected_fake: bool = False
    image_bytes: bytes = b""  # 查验结果截图（仅在线查验返回）


@dataclass
class ExactDup:
    """完全重复对"""
    idx_a: int
    idx_b: int
    reason: str


@dataclass
class NearDup:
    """疑似重复对"""
    idx_a: int
    idx_b: int
    reason: str


@dataclass
class RiskScore:
    """风险评分"""
    index: int
    score: int
    reasons: str
    level: str  # 高风险 / 中风险 / 低风险


@dataclass
class ApprovalRecord:
    """审批记录"""
    invoice_code: str
    invoice_no: str
    status: ApprovalStatus
    operator: str
    comment: str
    timestamp: str
