"""OCR 发票字段提取（可选依赖，懒加载）

使用方式:
    pip install paddleocr paddlepaddle
    然后调用 extract_from_image() 或 extract_from_pdf_scan()

不安装 PaddleOCR 时，调用会抛出 RuntimeError 提示安装。
"""
import logging
import re
from pathlib import Path

from src.schemas import InvoiceRecord

log = logging.getLogger("invoice.ocr")

# ---- 懒加载 PaddleOCR ----
try:
    from paddleocr import PaddleOCR as _PaddleOCR
    _ocr_engine = _PaddleOCR(use_angle_cls=True, lang="ch", show_log=False)
    OCR_AVAILABLE = True
except ImportError:
    _ocr_engine = None
    OCR_AVAILABLE = False


def is_available() -> bool:
    """检查 OCR 是否可用"""
    return OCR_AVAILABLE


def extract_from_image(image_path: str | Path) -> InvoiceRecord:
    """从发票图片提取字段"""
    _check_available()
    image_path = str(image_path)
    log.info("OCR 识别: %s", image_path)

    results = _ocr_engine.ocr(image_path, cls=True)
    lines = _extract_text_lines(results)
    return _parse_invoice_lines(lines)


def extract_from_pdf_scan(pdf_path: str | Path) -> list[InvoiceRecord]:
    """从扫描件 PDF 提取发票（逐页 OCR）"""
    _check_available()

    try:
        from pdf2image import convert_from_path
    except ImportError:
        raise RuntimeError("扫描件 PDF 需要 pdf2image。请安装: pip install pdf2image")

    pdf_path = str(pdf_path)
    log.info("PDF 扫描件 OCR: %s", pdf_path)

    images = convert_from_path(pdf_path, dpi=300)
    records = []
    for i, img in enumerate(images):
        import tempfile
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
            img.save(tmp.name)
            record = extract_from_image(tmp.name)
            records.append(record)
            log.info("  第 %d 页识别完成", i + 1)

    return records


def _check_available():
    if not OCR_AVAILABLE:
        raise RuntimeError(
            "OCR 未启用。请先安装: pip install paddleocr paddlepaddle"
        )


def _extract_text_lines(results) -> list[str]:
    """从 PaddleOCR 结果提取文本行"""
    lines = []
    if results and results[0]:
        for line in results[0]:
            text = line[1][0] if isinstance(line[1], (list, tuple)) else str(line[1])
            lines.append(text)
    return lines


def _parse_invoice_lines(lines: list[str]) -> InvoiceRecord:
    """从 OCR 文本行解析发票字段"""
    import datetime

    record = InvoiceRecord()
    full_text = " ".join(lines)

    # 发票代码: 12位数字
    m = re.search(r"发票代码[：:\s]*(\d{12})", full_text)
    if m:
        record.invoice_code = m.group(1)

    # 发票号码: 8位数字
    m = re.search(r"发票号码[：:\s]*(\d{8})", full_text)
    if m:
        record.invoice_no = m.group(1)

    # 校验码
    m = re.search(r"校验码[：:\s]*(\d{6,20})", full_text)
    if m:
        record.check_code = m.group(1)

    # 购买方名称
    m = re.search(r"购买方[：:\s]*([^\n\d]{2,30})", full_text)
    if m:
        record.buyer_name = m.group(1).strip()

    # 销售方名称
    m = re.search(r"销售方[：:\s]*([^\n\d]{2,30})", full_text)
    if m:
        record.seller_name = m.group(1).strip()

    # 金额
    m = re.search(r"金额[：:\s]*([\d,]+\.?\d*)", full_text)
    if m:
        try:
            record.amount = float(m.group(1).replace(",", ""))
        except ValueError:
            pass

    # 税率
    m = re.search(r"税率[：:\s]*(\d+\.?\d*)%?", full_text)
    if m:
        try:
            rate = float(m.group(1))
            record.tax_rate = rate / 100 if rate > 1 else rate
        except ValueError:
            pass

    # 税额
    m = re.search(r"税额[：:\s]*([\d,]+\.?\d*)", full_text)
    if m:
        try:
            record.tax_amount = float(m.group(1).replace(",", ""))
        except ValueError:
            pass

    # 价税合计
    m = re.search(r"价税合计[：:\s]*([\d,]+\.?\d*)", full_text)
    if m:
        try:
            record.total_amount = float(m.group(1).replace(",", ""))
        except ValueError:
            pass

    # 开票日期
    m = re.search(r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日", full_text)
    if m:
        try:
            record.invoice_date = datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            pass

    log.info("OCR 解析结果: 代码=%s, 号码=%s, 金额=%.2f",
             record.invoice_code, record.invoice_no, record.amount)
    return record
