"""配置 dataclass + YAML 加载"""
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

try:
    import yaml
except ImportError:
    yaml = None


@dataclass
class InvoiceConfig:
    """发票报销审核系统全局配置"""
    # 数据路径
    input_csv: Path = field(default_factory=lambda: Path("发票报销数据.csv"))
    output_dir: Path = field(default_factory=lambda: Path("."))
    csv_encoding: str = "utf-8-sig"

    # 公司信息
    company_name: str = "星辰科技有限公司"
    company_tax_id: str = "91110108MA01A2BC3D"

    # 审核规则
    valid_tax_rates: list[float] = field(default_factory=lambda: [0.13, 0.09, 0.06, 0.03, 0.0])
    reimbursement_window_days: int = 180
    tax_tolerance: float = 0.03  # 税额浮点容忍（元）

    # 部门预算
    dept_budget: dict[str, float] = field(default_factory=lambda: {
        "财务部": 50000, "技术部": 80000, "销售部": 100000,
        "市场部": 60000, "人力资源部": 30000, "研发部": 80000,
    })

    # 发票类型与报销类别映射
    invoice_category_map: dict[str, list[str]] = field(default_factory=lambda: {
        "增值税专用发票": ["采购", "设备", "技术服务", "咨询"],
        "增值税普通发票": ["办公用品", "交通费", "餐饮", "住宿", "其他"],
        "增值税电子普通发票": ["办公用品", "交通费", "餐饮", "通讯费", "其他"],
        "数电发票": ["采购", "设备", "技术服务", "咨询", "办公用品", "交通费", "餐饮", "住宿", "通讯费", "其他"],
    })

    categories: list[str] = field(default_factory=lambda: [
        "采购", "设备", "技术服务", "咨询", "办公用品",
        "交通费", "餐饮", "住宿", "通讯费", "其他",
    ])

    # 验证器类型：format / tax_bureau / third_party
    verifier_type: str = "format"

    # 模拟数据生成
    random_seed: int | None = None
    n_synthetic_rows: int = 500

    # 报告
    report_title: str = "发票报销审核报告"


def load_config(config_path: Optional[Path] = None) -> InvoiceConfig:
    """从 YAML 加载配置，缺省回退默认值"""
    cfg = InvoiceConfig()

    if config_path and config_path.exists():
        if yaml is None:
            raise ImportError("需要安装 pyyaml: pip install pyyaml")
        with open(config_path, encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}

        # 逐字段覆盖
        for key, value in data.items():
            if hasattr(cfg, key):
                attr = getattr(cfg, key)
                # Path 字段特殊处理
                if isinstance(attr, Path) and isinstance(value, str):
                    value = Path(value)
                setattr(cfg, key, value)

    return cfg
