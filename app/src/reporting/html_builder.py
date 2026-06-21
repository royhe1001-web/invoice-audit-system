"""Chart.js HTML 审计报告生成"""
import json
import logging
from collections import defaultdict

from src.config import InvoiceConfig
from src.schemas import InvoiceRecord, AuthResult, ExactDup, NearDup, RiskScore

log = logging.getLogger("invoice.reporting.html")


def build_html_report(
    config: InvoiceConfig,
    records: list[InvoiceRecord],
    risk_scores: list[RiskScore],
    auth_results: list[AuthResult],
    compliance_issues: list[list[str]],
    exact_dups: list[ExactDup],
    near_dups: list[NearDup],
) -> str:
    """生成交互式 HTML 审核报告"""
    total = len(records)
    fake_indices = {i for i, r in enumerate(auth_results) if r.is_suspected_fake}
    non_comp_indices = {i for i, il in enumerate(compliance_issues) if il}
    dup_indices = set()
    for d in exact_dups:
        dup_indices.add(d.idx_a)
        dup_indices.add(d.idx_b)
    for d in near_dups:
        dup_indices.add(d.idx_a)
        dup_indices.add(d.idx_b)

    high_count = sum(1 for s in risk_scores if s.level == "高风险")
    mid_count = sum(1 for s in risk_scores if s.level == "中风险")
    low_count = sum(1 for s in risk_scores if s.level == "低风险")

    # TOP 10 高风险
    high_sorted = sorted(
        [s for s in risk_scores if s.score > 0],
        key=lambda s: s.score, reverse=True,
    )
    top10 = high_sorted[:10]

    # 部门统计
    dept_stats = defaultdict(lambda: {"总数": 0, "高风险数": 0, "假发票数": 0, "重复数": 0})
    for s in risk_scores:
        dept = records[s.index].department
        dept_stats[dept]["总数"] += 1
        if s.level == "高风险":
            dept_stats[dept]["高风险数"] += 1
        if s.index in fake_indices:
            dept_stats[dept]["假发票数"] += 1
        if s.index in dup_indices:
            dept_stats[dept]["重复数"] += 1

    html = _HEADER.replace("__TITLE__", config.report_title) \
        .replace("__TOTAL__", str(total)) \
        .replace("__HIGH__", str(high_count)) \
        .replace("__HIGH_PCT__", f"{high_count / total * 100:.1f}") \
        .replace("__MID__", str(mid_count)) \
        .replace("__MID_PCT__", f"{mid_count / total * 100:.1f}") \
        .replace("__LOW__", str(low_count)) \
        .replace("__LOW_PCT__", f"{low_count / total * 100:.1f}") \
        .replace("__FAKE__", str(len(fake_indices))) \
        .replace("__NONCOMP__", str(len(non_comp_indices))) \
        .replace("__EXACT_DUP__", str(len(exact_dups))) \
        .replace("__NEAR_DUP__", str(len(near_dups)))

    # TOP 10 表格
    html += '<div class="full"><div class="card"><h2>高风险发票 TOP 10</h2><table><thead><tr>'
    for h in ["发票代码", "发票号码", "销售方", "价税合计", "报销人", "部门",
              "真伪问题", "合规问题", "重复", "评分"]:
        html += f'<th>{h}</th>'
    html += '</tr></thead><tbody>\n'
    for s in top10:
        r = records[s.index]
        ar = auth_results[s.index]
        ci = compliance_issues[s.index]
        tag = "tag-high" if s.level == "高风险" else "tag-mid"
        fake_txt = "; ".join(ar.issues[:2]) if ar.issues else "无"
        comp_txt = "; ".join(ci[:2]) if ci else "无"
        html += (f'<tr><td>{r.invoice_code}</td><td>{r.invoice_no}</td>'
                 f'<td>{r.seller_name[:8]}..</td>'
                 f'<td>{r.total_amount:,.2f}</td><td>{r.reimbursee}</td><td>{r.department}</td>'
                 f'<td style="max-width:200px;overflow:hidden;text-overflow:ellipsis;">{fake_txt}</td>'
                 f'<td style="max-width:200px;overflow:hidden;text-overflow:ellipsis;">{comp_txt}</td>'
                 f'<td>{"是" if s.index in dup_indices else "否"}</td>'
                 f'<td><span class="tag {tag}">{s.score:.0f}</span></td></tr>\n')
    html += '</tbody></table></div></div>\n'

    # 部门统计表
    html += '<div class="full"><div class="card"><h2>部门审核统计</h2><table><thead><tr>'
    for h in ["部门", "发票数", "高风险数", "高风险率", "假发票数", "重复数"]:
        html += f'<th>{h}</th>'
    html += '</tr></thead><tbody>\n'
    for dept in sorted(dept_stats.keys()):
        st = dept_stats[dept]
        rate = st["高风险数"] / st["总数"] * 100 if st["总数"] > 0 else 0
        tag = "tag-high" if rate > 15 else ("tag-mid" if rate > 5 else "tag-low")
        html += (f'<tr><td>{dept}</td><td>{st["总数"]}</td>'
                 f'<td><span class="tag {tag}">{st["高风险数"]}</span></td>'
                 f'<td>{rate:.1f}%</td><td>{st["假发票数"]}</td><td>{st["重复数"]}</td></tr>\n')
    html += '</tbody></table></div></div>\n'

    # Chart.js
    dept_names = sorted(dept_stats.keys())
    dept_high = [dept_stats[d]["高风险数"] for d in dept_names]
    dept_totals = [dept_stats[d]["总数"] for d in dept_names]
    dept_rates = [dept_high[i] / dept_totals[i] * 100 if dept_totals[i] > 0 else 0
                  for i in range(len(dept_names))]

    html += f'''
<script>
new Chart(document.getElementById("riskPie"), {{
    type: "doughnut",
    data: {{
        labels: ["高风险", "中风险", "低风险"],
        datasets: [{{ data: [{high_count}, {mid_count}, {low_count}],
            backgroundColor: ["#e15759", "#f28e2b", "#59a14f"] }}],
    }},
    options: {{ responsive: true, plugins: {{ legend: {{ position: "bottom" }} }} }},
}});
new Chart(document.getElementById("deptBar"), {{
    type: "bar",
    data: {{
        labels: {json.dumps(dept_names)},
        datasets: [{{ label: "高风险率 (%)",
            data: {json.dumps([round(r, 1) for r in dept_rates])},
            backgroundColor: "#e15759aa", borderColor: "#e15759", borderWidth: 1 }}],
    }},
    options: {{ responsive: true,
        plugins: {{ legend: {{ display: false }} }},
        scales: {{ y: {{ title: {{ display: true, text: "高风险率 (%)" }}, beginAtZero: true }} }},
    }},
}});
</script>
</body></html>'''

    return html


_HEADER = '''\
<!DOCTYPE html>
<html lang="zh">
<head>
<meta charset="utf-8">
<title>__TITLE__</title>
<script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.0/dist/chart.umd.min.js"></script>
<style>
*{margin:0;padding:0;box-sizing:border-box;}
body{font-family:"Microsoft YaHei","PingFang SC",sans-serif;background:#f0f2f5;color:#333;padding:20px;}
h1{text-align:center;color:#1a1a2e;margin-bottom:4px;}
.sub{text-align:center;color:#666;margin-bottom:24px;font-size:14px;}
.summary{max-width:1200px;margin:0 auto;display:grid;grid-template-columns:repeat(4,1fr);gap:16px;margin-bottom:24px;}
.kpi{background:#fff;border-radius:8px;padding:16px;text-align:center;box-shadow:0 1px 4px rgba(0,0,0,.06);}
.kpi .num{font-size:32px;font-weight:700;color:#1a1a2e;}
.kpi.warn .num{color:#d32f2f;}
.kpi.caution .num{color:#f57f17;}
.kpi .label{font-size:13px;color:#888;margin-top:4px;}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:20px;max-width:1200px;margin:0 auto 24px;}
.card{background:#fff;border-radius:10px;box-shadow:0 2px 8px rgba(0,0,0,.08);padding:20px;}
.card h2{font-size:16px;color:#444;margin-bottom:12px;border-left:4px solid #4e79a7;padding-left:10px;}
.full{max-width:1200px;margin:0 auto 24px;}
table{border-collapse:collapse;width:100%;font-size:12px;}
th{background:#f5f6fa;padding:8px 6px;text-align:left;border-bottom:2px solid #ddd;white-space:nowrap;}
td{padding:6px;border-bottom:1px solid #eee;}
.tag{display:inline-block;padding:2px 8px;border-radius:10px;font-size:11px;font-weight:600;}
.tag-high{background:#ffcdd2;color:#b71c1c;}
.tag-mid{background:#fff9c4;color:#f57f17;}
.tag-low{background:#c8e6c9;color:#1b5e20;}
canvas{width:100%!important;max-height:320px;}
</style>
</head>
<body>
<h1>__TITLE__</h1>
<p class="sub">发票真伪校验 · 合规性检查 · 重复报销检测</p>

<div class="summary">
    <div class="kpi"><div class="num">__TOTAL__</div><div class="label">发票总数</div></div>
    <div class="kpi warn"><div class="num">__HIGH__</div><div class="label">高风险 (__HIGH_PCT__%)</div></div>
    <div class="kpi caution"><div class="num">__MID__</div><div class="label">中风险 (__MID_PCT__%)</div></div>
    <div class="kpi"><div class="num">__LOW__</div><div class="label">低风险 (__LOW_PCT__%)</div></div>
</div>

<div class="summary" style="grid-template-columns:repeat(4,1fr);">
    <div class="kpi warn"><div class="num">__FAKE__</div><div class="label">疑似假发票</div></div>
    <div class="kpi caution"><div class="num">__NONCOMP__</div><div class="label">不合规</div></div>
    <div class="kpi warn"><div class="num">__EXACT_DUP__</div><div class="label">完全重复（对）</div></div>
    <div class="kpi caution"><div class="num">__NEAR_DUP__</div><div class="label">疑似重复（对）</div></div>
</div>

<div class="grid">
    <div class="card">
        <h2>风险等级分布</h2>
        <canvas id="riskPie"></canvas>
    </div>
    <div class="card">
        <h2>各部门高风险占比</h2>
        <canvas id="deptBar"></canvas>
    </div>
</div>
'''
