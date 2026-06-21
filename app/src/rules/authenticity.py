"""发票真伪校验 + 验证器抽象层（策略模式）"""
import logging
import re
from abc import ABC, abstractmethod

from src.config import InvoiceConfig
from src.schemas import AuthResult, InvoiceRecord

log = logging.getLogger("invoice.rules.authenticity")


# ============================================================
# 验证器抽象层
# ============================================================

class InvoiceVerifier(ABC):
    """发票真伪验证器接口"""

    @abstractmethod
    def verify(self, record: InvoiceRecord) -> AuthResult:
        ...

    def check_batch(self, records: list[InvoiceRecord]) -> list[AuthResult]:
        results = [self.verify(r) for r in records]
        fake_count = sum(1 for r in results if r.is_suspected_fake)
        log.info("真伪校验完成: 疑似假发票 %d 条 (%.2f%%)",
                 fake_count, fake_count / len(records) * 100 if records else 0)
        return results


class FormatVerifier(InvoiceVerifier):
    """纯格式校验，零外部依赖"""

    def __init__(self, config: InvoiceConfig):
        self.config = config

    def verify(self, record: InvoiceRecord) -> AuthResult:
        issues = []
        tol = self.config.tax_tolerance
        valid_rates = set(self.config.valid_tax_rates)
        is_digital = record.is_digital

        # 发票代码: 传统发票12位数字，数电发票为空
        if is_digital:
            if record.invoice_code:
                issues.append(f"数电发票不应有发票代码: '{record.invoice_code}'")
        else:
            if not re.fullmatch(r"\d{12}", record.invoice_code):
                issues.append(f"发票代码格式异常: '{record.invoice_code}' (应为12位数字)")

        # 发票号码: 传统发票8位数字，数电发票20位
        if is_digital:
            if not re.fullmatch(r"\d{20}", record.invoice_no):
                issues.append(f"数电发票号码格式异常: '{record.invoice_no}' (应为20位数字)")
        else:
            if not re.fullmatch(r"\d{8}", record.invoice_no):
                issues.append(f"发票号码格式异常: '{record.invoice_no}' (应为8位数字)")

        # 购买方税号: 18位字母数字
        if not re.fullmatch(r"[A-Za-z0-9]{18}", record.buyer_tax_id):
            issues.append(f"购买方税号格式异常: '{record.buyer_tax_id}'")

        # 销售方税号: 18位字母数字
        if not re.fullmatch(r"[A-Za-z0-9]{18}", record.seller_tax_id):
            issues.append(f"销售方税号格式异常: '{record.seller_tax_id}'")

        # 校验码: 传统发票至少4位，数电发票可以为空
        if not is_digital and len(record.check_code) < 4:
            issues.append(f"校验码异常: '{record.check_code}'")

        # 税额一致性
        expected_tax = round(record.amount * record.tax_rate, 2)
        if abs(record.tax_amount - expected_tax) > tol:
            issues.append(f"税额不一致: 期望 {expected_tax:.2f}, 实际 {record.tax_amount:.2f}")

        # 价税合计一致性
        expected_total = round(record.amount + record.tax_amount, 2)
        if abs(record.total_amount - expected_total) > tol:
            issues.append(f"价税合计不一致: 期望 {expected_total:.2f}, 实际 {record.total_amount:.2f}")

        # 税率合理性
        if record.tax_rate not in valid_rates:
            issues.append(f"税率不合理: {record.tax_rate} (有效: {sorted(valid_rates)})")

        return AuthResult(record=record, issues=issues, is_suspected_fake=len(issues) > 0)


class TaxBureauVerifier(InvoiceVerifier):
    """税务总局查验 — 批量模式（第三方打码平台）

    使用方式:
        config.verifier_type = "tax_bureau"
        config 需额外提供 captcha_api_url, captcha_username, captcha_password 等
    """

    def __init__(self, config: InvoiceConfig):
        self.config = config

    def verify(self, record: InvoiceRecord) -> AuthResult:
        raise NotImplementedError(
            "批量查验请使用 check_batch()，或改用 TaxBureauManualVerifier 单张查验"
        )

    def check_batch(self, records: list[InvoiceRecord]) -> list[AuthResult]:
        from src.rules.tax_bureau import verify_invoice_batch, ThirdPartyCaptchaSolver

        cfg = self.config
        solver = ThirdPartyCaptchaSolver(
            api_url=getattr(cfg, "captcha_api_url", ""),
            username=getattr(cfg, "captcha_username", ""),
            password=getattr(cfg, "captcha_password", ""),
            soft_id=getattr(cfg, "captcha_soft_id", ""),
            captcha_type=getattr(cfg, "captcha_type", "1902"),
        )
        headless = getattr(cfg, "tax_bureau_headless", True)
        delay = getattr(cfg, "tax_bureau_delay", 3.0)
        return verify_invoice_batch(records, solver, headless=headless, delay=delay)


class TaxBureauManualVerifier(InvoiceVerifier):
    """税务总局查验 — 单张模式（人工输入验证码）

    使用 PersistentBrowserSession 在后台线程中保持浏览器存活，
    彻底解决 Streamlit 重跑脚本导致 Playwright 线程死亡的问题。
    """

    def __init__(self, config: InvoiceConfig):
        self.config = config
        self._session = None
        self._current_record = None
        self._captcha_bytes = None
        self._captcha_hint = ""

    def _ensure_session(self):
        """确保后台浏览器会话可用"""
        if self._session and self._session.is_alive():
            return
        from src.rules.tax_bureau import PersistentBrowserSession
        headless = getattr(self.config, "tax_bureau_headless", False)
        self._session = PersistentBrowserSession(headless=headless)
        self._session.start()

    def close_session(self):
        """关闭浏览器会话"""
        if self._session:
            try:
                self._session.close()
            except Exception:
                pass
            self._session = None

    def prepare(self, record: InvoiceRecord) -> tuple[bytes, str]:
        """填写表单并截取验证码图片，返回 (PNG bytes, 验证码要求文字)"""
        self._ensure_session()
        self._session.reload()
        self._session.fill_form(record)
        self._captcha_bytes, self._captcha_hint = self._session.get_captcha_image()
        self._current_record = record
        return self._captcha_bytes, self._captcha_hint

    def submit(self, captcha_text: str) -> AuthResult:
        """提交人工输入的验证码，返回查验结果"""
        self._ensure_session()
        if not self._current_record:
            raise RuntimeError("请先调用 prepare() 填写表单")

        self._session.submit_captcha(captcha_text)
        vr = self._session.parse_result()

        issues = []
        if not vr.success:
            issues.append(f"查验失败: {vr.message}")
        elif not vr.is_valid:
            issues.append(f"税务总局查验不通过: {vr.message}")

        record = self._current_record
        self._current_record = None
        return AuthResult(
            record=record, issues=issues,
            is_suspected_fake=len(issues) > 0,
            image_bytes=vr.image_bytes,
        )

    def verify(self, record: InvoiceRecord) -> AuthResult:
        raise NotImplementedError("单张模式请使用 prepare() + submit() 流程")


class ThirdPartyVerifier(InvoiceVerifier):
    """第三方 API 查验（预留，需企业账号）"""

    def __init__(self, config: InvoiceConfig):
        self.config = config

    def verify(self, record: InvoiceRecord) -> AuthResult:
        raise NotImplementedError(
            "第三方查验暂未实现。需要接入百望云/航信等 API"
        )


# ============================================================
# 工厂函数
# ============================================================

_VERIFIER_MAP = {
    "format": FormatVerifier,
    "tax_bureau": TaxBureauVerifier,
    "tax_bureau_manual": TaxBureauManualVerifier,
    "third_party": ThirdPartyVerifier,
}


def create_verifier(config: InvoiceConfig) -> InvoiceVerifier:
    """根据配置创建验证器实例"""
    vtype = config.verifier_type
    cls = _VERIFIER_MAP.get(vtype)
    if cls is None:
        raise ValueError(f"未知验证器类型: {vtype} (可选: {list(_VERIFIER_MAP.keys())})")
    return cls(config)
