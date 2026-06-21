#!/usr/bin/env python3
"""发票报销审核系统 v2.0 — Streamlit Web 界面"""
import datetime
import sys
import importlib
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

# 强制重新加载模块（避免 Streamlit 热重载使用旧字节码）
def _reload_module(module_name):
    if module_name in sys.modules:
        importlib.reload(sys.modules[module_name])
    return sys.modules[module_name]

import streamlit as st
import pandas as pd

from src.config import InvoiceConfig, load_config
from src.data.reader import read_csv
from src.data.cleaner import clean_records
from src.data.generator import generate_mock_data
from src.data.importer import import_file
from src.rules.compliance import ComplianceChecker
from src.rules.duplicate import DuplicateDetector
from src.scoring import RiskScorer
from src.reporting.csv_exporter import export_abnormal_csv, export_duplicate_csv
from src.reporting.html_builder import build_html_report
from src.schemas import ApprovalStatus

# 强制重新加载关键模块（修复 Streamlit 热重载缓存旧字节码的问题）
for _mod_name in [
    "src.workflow.storage",
    "src.workflow.engine",
    "src.rules.authenticity",
]:
    if _mod_name in sys.modules:
        importlib.reload(sys.modules[_mod_name])

from src.workflow.engine import ApprovalEngine
from src.workflow.storage import ApprovalStore
from src.rules.authenticity import create_verifier

# ============================================================
# 页面配置
# ============================================================
st.set_page_config(
    page_title="发票报销审核系统 v2.0",
    page_icon="📄",
    layout="wide",
)

st.title("发票报销审核系统 v2.0")
st.caption("发票真伪校验 · 合规性检查 · 重复报销检测")


# ============================================================
# 侧边栏：模式选择 + 参数
# ============================================================
with st.sidebar:
    st.header("模式")
    page_mode = st.radio("选择功能", ["批量审核", "单张查验"], index=0)

    if page_mode == "批量审核":
        st.divider()
        st.header("数据源")

        data_source = st.radio("选择数据源", ["使用模拟数据", "上传文件"], index=0)

        uploaded_file = None
        if data_source == "上传文件":
            uploaded_file = st.file_uploader(
                "上传发票数据",
                type=["csv", "xlsx", "pdf"],
                help="支持 CSV / Excel / PDF 格式",
            )

        st.divider()
        st.header("审核参数")

        verifier_type = st.selectbox("验证器", ["format", "tax_bureau", "third_party"],
                                      format_func=lambda x: {
                                          "format": "格式校验（默认）",
                                          "tax_bureau": "税务总局查验（批量·不可用）",
                                          "third_party": "第三方 API（预留）",
                                      }.get(x, x))

        reimbursement_days = st.slider("报销期限（天）", 30, 365, 180)
        budget_multiplier = st.slider("预算倍数", 0.5, 3.0, 1.0, 0.1,
                                       help="调整部门预算上限")

        st.divider()
        st.header("操作")

        run_btn = st.button("开始审核", type="primary", use_container_width=True)
        generate_btn = st.button("重新生成模拟数据", use_container_width=True)
    else:
        # 单张查验模式
        uploaded_file = None
        verifier_type = "format"
        reimbursement_days = 180
        budget_multiplier = 1.0
        run_btn = False
        generate_btn = False


# ============================================================
# 初始化 session state
# ============================================================
if "results" not in st.session_state:
    st.session_state.results = None
if "approval_engine" not in st.session_state:
    store = ApprovalStore(Path("approvals.db"))
    st.session_state.approval_engine = ApprovalEngine(store)


# ============================================================
# 构建配置
# ============================================================
def build_config() -> InvoiceConfig:
    config = load_config(Path("config.yaml") if Path("config.yaml").exists() else None)
    config.verifier_type = verifier_type
    config.reimbursement_window_days = reimbursement_days
    config.dept_budget = {k: v * budget_multiplier for k, v in config.dept_budget.items()}
    return config


# ============================================================
# 运行审核
# ============================================================
def run_audit(config: InvoiceConfig, csv_path: Path = None, uploaded=None):
    """执行完整审核流程"""
    with tempfile.TemporaryDirectory() as tmpdir:
        tmpdir = Path(tmpdir)

        if uploaded is not None:
            # 保存上传文件到临时目录
            ext = Path(uploaded.name).suffix
            tmp_file = tmpdir / f"upload{ext}"
            tmp_file.write_bytes(uploaded.read())
            records = import_file(tmp_file)
            records = clean_records(records)
        else:
            config.input_csv = csv_path or config.input_csv
            if not config.input_csv.exists():
                generate_mock_data(config)
            records = read_csv(config.input_csv, config.csv_encoding)
            records = clean_records(records)

        # 审核
        verifier = create_verifier(config)
        auth_results = verifier.check_batch(records)

        checker = ComplianceChecker(config)
        compliance_issues = checker.check_batch(records)

        detector = DuplicateDetector()
        exact_dups, near_dups = detector.detect(records)

        scorer = RiskScorer()
        risk_scores = scorer.score(records, auth_results, compliance_issues, exact_dups, near_dups)

        return {
            "config": config,
            "records": records,
            "auth_results": auth_results,
            "compliance_issues": compliance_issues,
            "exact_dups": exact_dups,
            "near_dups": near_dups,
            "risk_scores": risk_scores,
        }


# ============================================================
# 触发审核
# ============================================================
if run_btn or generate_btn:
    config = build_config()

    if generate_btn:
        config.output_dir = Path(".")
        generate_mock_data(config)
        st.success("模拟数据已重新生成")

    if run_btn:
        if verifier_type == "tax_bureau":
            st.error("税务总局批量查验不可用，请切换为「格式校验」或使用侧边栏「单张查验」模式。")
        elif verifier_type == "third_party":
            st.error("第三方 API 尚未接入，请切换为「格式校验」。")
        else:
            with st.spinner("审核中..."):
                results = run_audit(config, uploaded=uploaded_file)
                st.session_state.results = results


# ============================================================
# 单张查验模式（侧边栏入口）
# ============================================================
if page_mode == "单张查验":
    st.subheader("税务总局单张查验")

    try:
        from src.rules.tax_bureau import _HAS_PLAYWRIGHT
    except ImportError:
        _HAS_PLAYWRIGHT = False

    if not _HAS_PLAYWRIGHT:
        st.info("在线查验需要 Playwright。安装: pip install playwright && playwright install chromium")
    else:
        # ---- 上传电子发票自动提取 ----
        st.markdown("**上传电子发票（可选）**")
        uploaded_invoice = st.file_uploader(
            "支持 PDF / 图片（PNG/JPG），自动提取发票信息",
            type=["pdf", "png", "jpg", "jpeg"],
            key="single_invoice_upload",
        )

        # 上传后自动提取，结果存入 session_state
        if uploaded_invoice and "single_extracted" not in st.session_state:
            st.session_state.single_extracted = None

        if uploaded_invoice and st.session_state.single_extracted is None:
            with st.spinner("正在提取发票信息..."):
                import tempfile
                from src.data.invoice_extractor import extract_from_upload
                with tempfile.NamedTemporaryFile(
                    suffix=f".{uploaded_invoice.name.rsplit('.', 1)[-1]}", delete=False
                ) as tmp:
                    tmp.write(uploaded_invoice.read())
                    tmp_path = Path(tmp.name)
                try:
                    extracted = extract_from_upload(tmp_path)
                    st.session_state.single_extracted = extracted
                except Exception as e:
                    st.error(f"提取失败: {e}")
                    st.session_state.single_extracted = {}
                finally:
                    if tmp_path.exists():
                        tmp_path.unlink()

            # 直接将提取结果写入 widget 的 session_state key，然后强制刷新
            ext = st.session_state.single_extracted or {}
            st.session_state.single_inv_code = ext.get("invoice_code", "")
            st.session_state.single_inv_no = ext.get("invoice_no", "")
            if ext.get("invoice_date"):
                try:
                    st.session_state.single_inv_date = datetime.date.fromisoformat(ext["invoice_date"])
                except (ValueError, TypeError):
                    st.session_state.single_inv_date = None
            else:
                st.session_state.single_inv_date = None
            if ext.get("total_amount"):
                try:
                    st.session_state.single_inv_amount = float(ext["total_amount"])
                except (ValueError, TypeError):
                    st.session_state.single_inv_amount = 0.0
            else:
                st.session_state.single_inv_amount = 0.0
            st.rerun()

        # 获取提取结果作为默认值
        ext = st.session_state.get("single_extracted") or {}

        # ---- 发票信息表单 ----
        st.markdown("**发票信息**")
        if ext.get("invoice_no"):
            st.caption(f"已从上传文件提取到以下信息，可手动修改")

        input_col1, input_col2 = st.columns(2)
        with input_col1:
            inv_code_input = st.text_input(
                "发票代码（数电发票留空）",
                value=ext.get("invoice_code", ""),
                key="single_inv_code",
            )
            inv_no_input = st.text_input(
                "发票号码",
                value=ext.get("invoice_no", ""),
                key="single_inv_no",
            )
        with input_col2:
            # 日期默认值处理
            date_default = None
            if ext.get("invoice_date"):
                try:
                    date_default = datetime.date.fromisoformat(ext["invoice_date"])
                except (ValueError, TypeError):
                    pass
            inv_date_input = st.date_input(
                "开票日期",
                value=date_default,
                key="single_inv_date",
            )
            amount_default = 0.0
            if ext.get("total_amount"):
                try:
                    amount_default = float(ext["total_amount"])
                except (ValueError, TypeError):
                    pass
            inv_amount_input = st.number_input(
                "价税合计（元）",
                min_value=0.0, step=0.01,
                value=amount_default,
                key="single_inv_amount",
            )

        # 清除提取结果按钮
        if ext.get("invoice_no"):
            if st.button("清除提取结果，手动输入"):
                st.session_state.single_extracted = None
                st.session_state.single_inv_code = ""
                st.session_state.single_inv_no = ""
                st.session_state.single_inv_date = None
                st.session_state.single_inv_amount = 0.0
                st.rerun()

        st.divider()

        # 构造 InvoiceRecord
        from src.schemas import InvoiceRecord
        single_record = InvoiceRecord(
            invoice_code=inv_code_input.strip(),
            invoice_no=inv_no_input.strip(),
            invoice_date=inv_date_input if inv_date_input else None,
            total_amount=inv_amount_input,
        )

        # 验证码交互
        v_col1, v_col2 = st.columns([1, 1])

        with v_col1:
            if st.button("获取验证码", key="single_get_captcha"):
                if not single_record.invoice_no:
                    st.error("请填写发票号码")
                else:
                    try:
                        from src.rules.authenticity import TaxBureauManualVerifier
                        from src.config import InvoiceConfig
                        manual_cfg = InvoiceConfig()
                        manual_cfg.tax_bureau_headless = False

                        # 每次重新创建，避免旧会话过期
                        st.session_state.manual_verifier = TaxBureauManualVerifier(manual_cfg)
                        mv = st.session_state.manual_verifier
                        captcha_bytes, captcha_hint = mv.prepare(single_record)
                        st.session_state.captcha_bytes = captcha_bytes
                        st.session_state.captcha_hint = captcha_hint
                        st.success("验证码已获取，请查看右侧图片并输入")
                    except Exception as e:
                        st.error(f"获取验证码失败: {e}")

        with v_col2:
            if "captcha_bytes" in st.session_state and st.session_state.captcha_bytes:
                st.image(st.session_state.captcha_bytes, caption="验证码", width=200)
                hint = st.session_state.get("captcha_hint", "")
                if hint:
                    st.warning(f"要求：{hint}")

        # 输入验证码并提交
        if "captcha_bytes" in st.session_state and st.session_state.captcha_bytes:
            s_col1, s_col2, s_col3 = st.columns([2, 1, 1])
            with s_col1:
                captcha_input = st.text_input("请输入验证码", key="single_captcha_text")
            with s_col2:
                st.write("")
                st.write("")
                if st.button("提交查验", key="single_submit_captcha") and captcha_input:
                    try:
                        mv = st.session_state.manual_verifier
                        result = mv.submit(captcha_input)
                        if result.image_bytes:
                            st.image(result.image_bytes, caption="查验结果", use_container_width=True)
                        if result.is_suspected_fake:
                            st.error(f"查验不通过: {'; '.join(result.issues)}")
                        else:
                            st.success("查验完成，请查看上方结果图片")
                        st.session_state.captcha_bytes = None
                    except Exception as e:
                        st.error(f"提交失败: {e}")
            with s_col3:
                st.write("")
                st.write("")
                if st.button("刷新验证码", key="single_refresh_captcha"):
                    st.session_state.captcha_bytes = None
                    st.rerun()


# ============================================================
# 展示结果（仅批量审核模式）
# ============================================================
results = st.session_state.results

if page_mode == "批量审核" and verifier_type == "tax_bureau":
    st.warning("""
    **税务总局批量查验不可用**

    以下问题经实际测试确认，目前无法解决：

    - **验证码为颜色筛选型**（如"请输入图片中黄色文字"），打码平台只能做 OCR 字符识别，无法按颜色过滤，验证码必然错误
    - **每次仅支持单张查询**，循环 500 张需 1.5~2 小时，任一环节失败即中断，无容错机制
    - **isTrusted 点击检测**：网站仅响应物理鼠标点击，JS 派发的事件一律无效，headless 模式不可用
    - **结果页独立跳转**：查询后导航到新页面 / 弹窗，批量模式未处理页面切换与表单重置
    - **反爬与封禁风险**：高频自动化操作会被税务总局风控系统识别并封禁 IP

    **替代方案：** 批量审核请切换为「格式校验」；需在线查验的高风险发票，使用侧边栏「单张查验」模式人工辅助完成。
    """)

if page_mode == "批量审核" and results is not None:
    records = results["records"]
    risk_scores = results["risk_scores"]
    auth_results = results["auth_results"]
    compliance_issues = results["compliance_issues"]
    exact_dups = results["exact_dups"]
    near_dups = results["near_dups"]
    engine = st.session_state.approval_engine

    total = len(records)
    high = sum(1 for s in risk_scores if s.level == "高风险")
    mid = sum(1 for s in risk_scores if s.level == "中风险")
    low = sum(1 for s in risk_scores if s.level == "低风险")
    fake_count = sum(1 for r in auth_results if r.is_suspected_fake)
    non_comp = sum(1 for il in compliance_issues if il)

    # ---- KPI 卡片 ----
    col1, col2, col3, col4 = st.columns(4)
    col1.metric("发票总数", total)
    col2.metric("高风险", high, f"{high / total * 100:.1f}%")
    col3.metric("中风险", mid, f"{mid / total * 100:.1f}%")
    col4.metric("低风险", low, f"{low / total * 100:.1f}%")

    col5, col6, col7, col8 = st.columns(4)
    col5.metric("疑似假发票", fake_count)
    col6.metric("不合规", non_comp)
    col7.metric("完全重复（对）", len(exact_dups))
    col8.metric("疑似重复（对）", len(near_dups))

    # 审批统计
    appr_stats = engine.get_stats()
    if appr_stats["已审批总数"] > 0:
        st.divider()
        a1, a2, a3, a4, a5 = st.columns(5)
        a1.metric("已审批", appr_stats["已审批总数"])
        a2.metric("已通过", appr_stats["已通过"])
        a3.metric("已驳回", appr_stats["已驳回"])
        a4.metric("待复核", appr_stats["待复核"])
        a5.metric("通过率", appr_stats["通过率"])

    st.divider()

    # ---- 图表 ----
    chart_col1, chart_col2 = st.columns(2)

    with chart_col1:
        st.subheader("风险等级分布")
        risk_df = pd.DataFrame({
            "等级": ["高风险", "中风险", "低风险"],
            "数量": [high, mid, low],
        })
        st.bar_chart(risk_df.set_index("等级"))

    with chart_col2:
        st.subheader("各部门高风险率")
        from collections import defaultdict
        dept_stats = defaultdict(lambda: {"总数": 0, "高风险数": 0})
        for s in risk_scores:
            dept = records[s.index].department
            dept_stats[dept]["总数"] += 1
            if s.level == "高风险":
                dept_stats[dept]["高风险数"] += 1
        dept_df = pd.DataFrame([
            {"部门": d, "高风险率": st["高风险数"] / st["总数"] * 100 if st["总数"] > 0 else 0}
            for d, st in sorted(dept_stats.items())
        ])
        st.bar_chart(dept_df.set_index("部门"))

    st.divider()

    # ---- 异常清单表格（含审批状态） ----
    st.subheader("异常发票清单")

    dup_indices = set()
    for d in exact_dups + near_dups:
        dup_indices.add(d.idx_a)
        dup_indices.add(d.idx_b)

    status_map = engine.get_status_map()

    # 筛选器
    filter_col1, filter_col2 = st.columns([1, 3])
    with filter_col1:
        show_filter = st.selectbox(
            "审批状态筛选",
            ["全部", "仅未审批", "已通过", "已驳回", "待复核"],
        )

    abnormal_rows = []
    for s in risk_scores:
        if s.level not in ("高风险", "中风险"):
            continue
        r = records[s.index]
        ar = auth_results[s.index]
        ci = compliance_issues[s.index]
        key = (r.invoice_code, r.invoice_no)
        latest = status_map.get(key)
        approval_status = latest.status.value if latest else "未审批"

        # 筛选
        if show_filter == "仅未审批" and approval_status != "未审批":
            continue
        if show_filter == "已通过" and approval_status != "已通过":
            continue
        if show_filter == "已驳回" and approval_status != "已驳回":
            continue
        if show_filter == "待复核" and approval_status != "待复核":
            continue

        abnormal_rows.append({
            "发票代码": r.invoice_code,
            "发票号码": r.invoice_no,
            "发票类型": r.invoice_type,
            "销售方": r.seller_name,
            "价税合计": f"{r.total_amount:,.2f}",
            "报销人": r.reimbursee,
            "部门": r.department,
            "真伪问题": "; ".join(ar.issues[:2]) if ar.issues else "无",
            "合规问题": "; ".join(ci[:2]) if ci else "无",
            "重复": "是" if s.index in dup_indices else "否",
            "评分": s.score,
            "等级": s.level,
            "审批状态": approval_status,
        })

    if abnormal_rows:
        df = pd.DataFrame(abnormal_rows)

        # 审批状态颜色
        def highlight_status(row):
            styles = [""] * len(row)
            if "审批状态" in df.columns:
                idx = df.columns.get_loc("审批状态")
                if row.iloc[idx] == "已通过":
                    styles[idx] = "background-color: #c8e6c9; color: #1b5e20"
                elif row.iloc[idx] == "已驳回":
                    styles[idx] = "background-color: #ffcdd2; color: #b71c1c"
                elif row.iloc[idx] == "待复核":
                    styles[idx] = "background-color: #fff9c4; color: #f57f17"
            return styles

        st.dataframe(df.style.apply(highlight_status, axis=1), use_container_width=True, height=400)
    else:
        st.info("无匹配的异常发票")

    st.divider()

    # ---- 审批操作 ----
    st.subheader("审批操作")

    if abnormal_rows:
        selected_idx = st.selectbox(
            "选择发票",
            range(len(abnormal_rows)),
            format_func=lambda i: (
                f"{abnormal_rows[i]['发票代码']}/{abnormal_rows[i]['发票号码']} "
                f"- {abnormal_rows[i]['等级']} [{abnormal_rows[i]['审批状态']}]"
            ),
        )

        appr_col1, appr_col2, appr_col3 = st.columns(3)

        inv_code = abnormal_rows[selected_idx]["发票代码"]
        inv_no = abnormal_rows[selected_idx]["发票号码"]

        with appr_col1:
            operator = st.text_input("操作人", value="财务")
        with appr_col2:
            comment = st.text_input("审批意见", value="")
        with appr_col3:
            st.write("")
            st.write("")
            btn_col1, btn_col2, btn_col3 = st.columns(3)
            with btn_col1:
                if st.button("通过", type="primary"):
                    engine.approve(inv_code, inv_no, operator, comment)
                    st.success("已通过")
                    st.rerun()
            with btn_col2:
                if st.button("驳回"):
                    engine.reject(inv_code, inv_no, operator, comment)
                    st.warning("已驳回")
                    st.rerun()
            with btn_col3:
                if st.button("复核"):
                    engine.mark_review(inv_code, inv_no, operator, comment)
                    st.info("已标记复核")
                    st.rerun()

        # 审批历史
        st.subheader("审批记录")
        history = engine.get_recent(limit=50)
        if history:
            hist_df = pd.DataFrame([{
                "发票代码": h.invoice_code,
                "发票号码": h.invoice_no,
                "状态": h.status.value,
                "操作人": h.operator,
                "意见": h.comment,
                "时间": h.timestamp,
            } for h in history])
            st.dataframe(hist_df, use_container_width=True)
        else:
            st.info("暂无审批记录")

    st.divider()

    # ---- 在线查验（单张/人工模式） ----
    st.subheader("税务总局在线查验")

    try:
        from src.rules.tax_bureau import TaxBureauClient, _HAS_PLAYWRIGHT
    except ImportError:
        _HAS_PLAYWRIGHT = False

    if not _HAS_PLAYWRIGHT:
        st.info("在线查验需要 Playwright。安装: pip install playwright && playwright install chromium")
    else:
        # 选择要查验的发票
        all_records_for_verify = [
            (i, r) for i, r in enumerate(records)
            if risk_scores[i].level in ("高风险", "中风险")
        ]

        if all_records_for_verify:
            verify_idx = st.selectbox(
                "选择要查验的发票",
                range(len(all_records_for_verify)),
                format_func=lambda i: (
                    f"{all_records_for_verify[i][1].invoice_code}/"
                    f"{all_records_for_verify[i][1].invoice_no} "
                    f"- {risk_scores[all_records_for_verify[i][0]].level}"
                ),
                key="verify_select",
            )

            v_col1, v_col2 = st.columns([1, 1])

            with v_col1:
                if st.button("获取验证码", key="get_captcha"):
                    target_record = all_records_for_verify[verify_idx][1]
                    try:
                        from src.rules.authenticity import TaxBureauManualVerifier
                        from src.config import InvoiceConfig
                        manual_cfg = InvoiceConfig()
                        manual_cfg.tax_bureau_headless = False

                        # 每次重新创建，避免旧会话过期
                        if "manual_verifier" in st.session_state:
                            try:
                                st.session_state.manual_verifier.close_session()
                            except Exception:
                                pass
                        st.session_state.manual_verifier = TaxBureauManualVerifier(manual_cfg)

                        mv = st.session_state.manual_verifier
                        captcha_bytes, captcha_hint = mv.prepare(target_record)
                        st.session_state.captcha_bytes = captcha_bytes
                        st.session_state.captcha_hint = captcha_hint
                        st.success("验证码已获取，请查看右侧图片并输入")
                    except Exception as e:
                        st.error(f"获取验证码失败: {e}")

            with v_col2:
                if "captcha_bytes" in st.session_state and st.session_state.captcha_bytes:
                    st.image(st.session_state.captcha_bytes, caption="验证码", width=200)
                    hint = st.session_state.get("captcha_hint", "")
                    if hint:
                        st.warning(f"要求：{hint}")

            # 输入验证码并提交
            if "captcha_bytes" in st.session_state and st.session_state.captcha_bytes:
                s_col1, s_col2, s_col3 = st.columns([2, 1, 1])
                with s_col1:
                    captcha_input = st.text_input("请输入验证码", key="captcha_text")
                with s_col2:
                    st.write("")
                    st.write("")
                    if st.button("提交查验", key="submit_captcha") and captcha_input:
                        try:
                            mv = st.session_state.manual_verifier
                            result = mv.submit(captcha_input)
                            if result.image_bytes:
                                st.image(result.image_bytes, caption="查验结果", use_container_width=True)
                            if result.is_suspected_fake:
                                st.error(f"查验不通过: {'; '.join(result.issues)}")
                            else:
                                st.success("查验完成，请查看上方结果图片")
                            # 清除验证码
                            st.session_state.captcha_bytes = None
                        except Exception as e:
                            st.error(f"提交失败: {e}")
                with s_col3:
                    st.write("")
                    st.write("")
                    if st.button("刷新验证码", key="refresh_captcha"):
                        st.session_state.captcha_bytes = None
                        st.rerun()
        else:
            st.info("无高风险/中风险发票可供查验")

    st.divider()

    # ---- 下载 ----
    st.subheader("下载报告")

    import io

    dl_col1, dl_col2, dl_col3, dl_col4 = st.columns(4)

    with dl_col1:
        # 异常清单 CSV
        csv_buf = io.StringIO()
        writer_rows = []
        for s in risk_scores:
            if s.level not in ("高风险", "中风险"):
                continue
            r = records[s.index]
            ar = auth_results[s.index]
            ci = compliance_issues[s.index]
            key = (r.invoice_code, r.invoice_no)
            latest = status_map.get(key)
            writer_rows.append({
                "发票代码": r.invoice_code,
                "发票号码": r.invoice_no,
                "风险评分": s.score,
                "风险等级": s.level,
                "审批状态": latest.status.value if latest else "未审批",
                "真伪问题": "; ".join(ar.issues) if ar.issues else "无",
                "合规问题": "; ".join(ci) if ci else "无",
            })
        pd.DataFrame(writer_rows).to_csv(csv_buf, index=False)
        st.download_button("异常清单 CSV", csv_buf.getvalue(),
                           "发票审核异常清单.csv", "text/csv")

    with dl_col2:
        # 重复详情 CSV
        dup_buf = io.StringIO()
        dup_rows = []
        for d in exact_dups:
            a, b = records[d.idx_a], records[d.idx_b]
            dup_rows.append({
                "类型": "完全重复",
                "记录A": f"{a.invoice_code}/{a.invoice_no}",
                "记录B": f"{b.invoice_code}/{b.invoice_no}",
                "原因": d.reason,
            })
        for d in near_dups:
            a, b = records[d.idx_a], records[d.idx_b]
            dup_rows.append({
                "类型": "疑似重复",
                "记录A": f"{a.invoice_code}/{a.invoice_no}",
                "记录B": f"{b.invoice_code}/{b.invoice_no}",
                "原因": d.reason,
            })
        pd.DataFrame(dup_rows).to_csv(dup_buf, index=False)
        st.download_button("重复详情 CSV", dup_buf.getvalue(),
                           "重复报销详情.csv", "text/csv")

    with dl_col3:
        # 已审批发票清单 CSV
        approved_buf = io.StringIO()
        approved_rows = []
        for key, rec in status_map.items():
            inv_code, inv_no = key
            # 找到对应的记录详情
            matched = None
            for i, r in enumerate(records):
                if r.invoice_code == inv_code and r.invoice_no == inv_no:
                    matched = r
                    break
            if matched:
                approved_rows.append({
                    "发票代码": inv_code,
                    "发票号码": inv_no,
                    "发票类型": matched.invoice_type,
                    "销售方": matched.seller_name,
                    "价税合计": matched.total_amount,
                    "报销人": matched.reimbursee,
                    "部门": matched.department,
                    "报销类别": matched.category,
                    "审批状态": rec.status.value,
                    "操作人": rec.operator,
                    "审批意见": rec.comment,
                    "审批时间": rec.timestamp,
                })
            else:
                approved_rows.append({
                    "发票代码": inv_code,
                    "发票号码": inv_no,
                    "审批状态": rec.status.value,
                    "操作人": rec.operator,
                    "审批意见": rec.comment,
                    "审批时间": rec.timestamp,
                })
        if approved_rows:
            pd.DataFrame(approved_rows).to_csv(approved_buf, index=False)
        st.download_button("已审批清单 CSV", approved_buf.getvalue(),
                           "已审批发票清单.csv", "text/csv",
                           disabled=len(approved_rows) == 0)

    with dl_col4:
        # HTML 报告
        html = build_html_report(
            results["config"], records, risk_scores,
            auth_results, compliance_issues, exact_dups, near_dups,
        )
        st.download_button("审核报告 HTML", html,
                           "发票审核报告.html", "text/html")

elif page_mode == "批量审核":
    st.info("请在左侧选择数据源，点击「开始审核」运行分析。")
