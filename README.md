# 发票报销审核系统 v2.0

> **核心**:基于"真伪 → 合规 → 重复"三链规则引擎的发票智能审核系统,Streamlit Web 界面。

## 核心能力

- **真伪校验**(40 分):格式校验 + 可选税务总局查验(批量/单张)+ 第三方 API 预留
- **合规检查**(30 分):购买方匹配 / 报销期限 / 部门预算 / 票种-类别映射
- **重复检测**(30 分):完全重复(同代码+号码)+ 高度疑似(同金额+日期+销售方)
- **风险评分**:三链加权 ≥60 高风险,30-59 中风险,<30 低风险
- **审批工作流**:通过 / 驳回 / 人工复核 + SQLite 历史记录
- **OCR 抽取**(可选):PaddleOCR 从发票图片/PDF 扫描件提取字段

## 目录结构

```
发票报销审核系统/
├── app/
│   ├── streamlit_app.py          # 主入口(Streamlit)
│   ├── config.yaml               # 业务配置(税率/预算/票种类别)
│   ├── approvals.db              # 审批历史(SQLite,运行时生成)
│   ├── mock_invoices.csv         # 内置演示数据
│   └── src/
│       ├── config.py             # InvoiceConfig dataclass + YAML 加载
│       ├── schemas.py            # InvoiceRecord / AuthResult / RiskScore
│       ├── scoring.py            # RiskScorer 三链加权
│       ├── data/                 # 数据层
│       │   ├── reader.py         # CSV 读取(编码容错)
│       │   ├── cleaner.py        # 缺失值中位数回填
│       │   ├── generator.py      # 模拟数据生成 + 异常注入
│       │   ├── importer.py       # 多格式导入(CSV/Excel/PDF)
│       │   └── invoice_extractor.py
│       ├── ocr/                  # OCR(可选,懒加载)
│       │   └── extractor.py      # PaddleOCR 包装
│       ├── rules/                # 规则引擎(策略模式)
│       │   ├── authenticity.py   # 真伪验证器(4 种策略)
│       │   ├── tax_bureau.py     # 税务总局查验(Playwright)
│       │   ├── compliance.py     # 合规检查
│       │   └── duplicate.py      # 重复检测
│       ├── workflow/             # 审批工作流
│       │   ├── engine.py         # 审批状态机
│       │   └── storage.py        # SQLite 持久化
│       └── reporting/            # 报告输出
│           ├── csv_exporter.py   # 异常清单导出
│           └── html_builder.py   # HTML 报告
└── 享道电子发票.pdf              # 示例 PDF 发票(可选)
```

## 模块职责

| 模块 | 职责 | 关键文件 |
|---|---|---|
| **数据层** | 读取/清洗/生成/导入 | `data/reader.py` `data/cleaner.py` `data/generator.py` |
| **OCR** | 图片→结构化字段(可选) | `ocr/extractor.py` |
| **规则引擎** | 真伪/合规/重复三链判定 | `rules/authenticity.py` `compliance.py` `duplicate.py` |
| **评分** | 三链加权汇总 | `scoring.py:RiskScorer` |
| **工作流** | 审批通过/驳回/复核 | `workflow/engine.py:ApprovalEngine` |
| **报告** | CSV 清单 + HTML 报表 | `reporting/csv_exporter.py` `html_builder.py` |

## 4 种真伪验证器(策略模式)

```python
# config.yaml 中 verifier_type 选择
verifier_type: format            # 默认:纯格式校验,零依赖
verifier_type: tax_bureau        # 税务总局批量查验(需第三方打码)
verifier_type: tax_bureau_manual # 税务总局单张查验(人工输验证码)
verifier_type: third_party       # 第三方 API(预留接口)
```

## 复现步骤

```bash
# 1. 克隆仓库
git clone https://github.com/royhe1001-web/invoice-audit-system.git
cd invoice-audit-system

# 2. 安装基础依赖(必需)
pip install streamlit pandas pyyaml numpy

# 3. (可选)安装 OCR 依赖
pip install paddleocr paddlepaddle

# 4. (可选)安装税务总局查验依赖
pip install playwright
playwright install chromium

# 5. 启动 Web 应用
cd app
streamlit run streamlit_app.py
# 浏览器打开 http://localhost:8501
```

**首次运行会自动**:
- 读取 `app/mock_invoices.csv`(500 条内置模拟数据)
- 创建 `approvals.db`(SQLite 审批历史)

## 使用流程

1. **选择数据源**:内置模拟数据 / 上传 CSV/Excel/PDF
2. **选择验证器**:`format`(默认)/ 税务总局 / 第三方
3. **批量审核**:自动执行 真伪 → 合规 → 重复 → 评分
4. **查看异常清单**:中高风险发票列表 + 详细问题
5. **审批决策**:通过 / 驳回 / 标记人工复核
6. **导出报告**:CSV 异常清单 + HTML 完整报告

## 风险评分公式

```
risk_score = min(
    (fake_hit ? 40 : 0) +
    (compliance_hit ? 30 : 0) +
    (duplicate_hit ? 30 : 0),
    100
)

高风险 ≥ 60
中风险 30-59
低风险 < 30
```

## 配置示例(`config.yaml`)

```yaml
company_name: "星辰科技有限公司"
company_tax_id: "91110108MA01A2BC3D"
valid_tax_rates: [0.13, 0.09, 0.06, 0.03, 0.0]
reimbursement_window_days: 180
tax_tolerance: 0.03
verifier_type: "format"  # format / tax_bureau / tax_bureau_manual / third_party
n_synthetic_rows: 500
random_seed: null  # 填数字 = 固定种子(可复现)
dept_budget:
  财务部: 50000
  技术部: 80000
  销售部: 100000
```

## 环境要求

- Python ≥ 3.10
- 基础依赖:`streamlit`、`pandas`、`pyyaml`、`numpy`
- OCR 可选:`paddleocr`、`paddlepaddle`
- 税务总局查验可选:`playwright` + Chromium

## 设计要点

- **策略模式**:`InvoiceVerifier` 抽象类,4 种实现可热切换
- **数电发票支持**:自动识别 20 位号码 + 无发票代码的新型发票
- **审批工作流**:状态机 + SQLite,支持历史查询和最近审批
- **可复现性**:`random_seed` 固定生成种子,模拟数据每次一致
- **三链解耦**:真伪/合规/重复独立运行,可单独替换或扩展

## 不包含

- `approvals.db`(SQLite 数据库,运行时生成)
- `mock_invoices.csv` 大于 500 条的自定义数据
- `*.exe` 打包文件
- `__pycache__/` 缓存

详见 `.gitignore`。
