"""国家税务总局增值税发票查验平台 — Playwright 自动化

两种模式：
1. 批量查验：第三方打码平台自动识别验证码
2. 单张查验：人工输入验证码

依赖：pip install playwright && playwright install chromium
"""
import base64
import io
import logging
import os
import queue
import re
import sys
import threading
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from src.schemas import InvoiceRecord, AuthResult

log = logging.getLogger("invoice.rules.tax_bureau")

# 文件日志（PyInstaller --windowed 模式下 stderr 被丢弃，写入文件兜底）
_LOG_FILE = Path.home() / "发票审核系统_浏览器日志.txt"


def _file_log(msg):
    try:
        with open(_LOG_FILE, "a", encoding="utf-8") as f:
            f.write(f"[{time.strftime('%H:%M:%S')}] {msg}\n")
    except Exception:
        pass


_URL = "https://inv-veri.chinatax.gov.cn"

# ---- Chromium 浏览器路径解析（系统安装 > 内置捆绑 > 报错） ----
def _resolve_chromium_executable() -> str | None:
    """查找 Chromium 浏览器可执行文件

    优先级：
    1. 环境变量 PLAYWRIGHT_BROWSERS_PATH 指定的路径
    2. 系统标准 Playwright 缓存（%USERPROFILE%\\AppData\\Local\\ms-playwright）
    3. PyInstaller 内置捆绑的 chromium/ 目录
    """
    def _find_in_dir(base: Path) -> str | None:
        if not base.exists():
            return None
        for d in sorted(base.glob("chromium-*"), reverse=True):
            exe = d / "chrome-win64" / "chrome.exe"
            if exe.exists():
                return str(exe)
        # 也支持直接放 chrome.exe 在 chromium/ 下（捆绑场景）
        direct = base / "chrome.exe"
        if direct.exists():
            return str(direct)
        return None

    # 1. 环境变量
    env_path = os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "")
    if env_path:
        result = _find_in_dir(Path(env_path))
        if result:
            _file_log(f"从环境变量找到 Chromium: {result}")
            return result

    # 2. 系统 Playwright 缓存
    sys_base = Path(os.environ.get("USERPROFILE", str(Path.home()))) / "AppData" / "Local" / "ms-playwright"
    result = _find_in_dir(sys_base)
    if result:
        _file_log(f"从系统缓存找到 Chromium: {result}")
        return result

    # 3. PyInstaller 内置捆绑目录
    if getattr(sys, 'frozen', False):
        bundled = Path(sys._MEIPASS) / "chromium"
        result = _find_in_dir(bundled)
        if result:
            _file_log(f"从内置捆绑找到 Chromium: {result}")
            return result

    _file_log(f"未找到 Chromium 浏览器（系统缓存: {sys_base}，内置: 无）。单张查验功能不可用。")
    _file_log("解决: 在新电脑上运行 playwright install chromium，或使用捆绑了 Chromium 的版本。")
    return None

# 模块加载时解析一次
_CHROMIUM_PATH = _resolve_chromium_executable()

# ---- 懒加载 Playwright ----
try:
    from playwright.sync_api import sync_playwright, Page, Browser
    _HAS_PLAYWRIGHT = True
except ImportError:
    _HAS_PLAYWRIGHT = False


# ============================================================
# 验证码求解器抽象
# ============================================================

class CaptchaSolver(ABC):
    """验证码求解器接口"""

    @abstractmethod
    def solve(self, captcha_image_bytes: bytes) -> str:
        """输入验证码图片 bytes，返回识别文本"""
        ...


class ThirdPartyCaptchaSolver(CaptchaSolver):
    """第三方打码平台（超级鹰 / 图鉴等）"""

    def __init__(self, api_url: str, username: str, password: str,
                 soft_id: str = "", captcha_type: str = "1902"):
        """
        api_url: 打码平台 API 地址
        username: 账号
        password: 密码
        soft_id: 软件ID（超级鹰需要）
        captcha_type: 验证码类型，默认 1902（4位数字字母）
        """
        self.api_url = api_url
        self.username = username
        self.password = password
        self.soft_id = soft_id
        self.captcha_type = captcha_type

    def solve(self, captcha_image_bytes: bytes) -> str:
        import requests
        b64 = base64.b64encode(captcha_image_bytes).decode()
        resp = requests.post(self.api_url, data={
            "user": self.username,
            "pass": self.password,
            "softid": self.soft_id,
            "codetype": self.captcha_type,
            "file_base64": b64,
        }, timeout=30)
        result = resp.json()
        text = result.get("pic_str", "")
        if not text:
            raise RuntimeError(f"打码平台返回空结果: {result}")
        log.info("打码平台识别: %s", text)
        return text


# ============================================================
# 查验结果
# ============================================================

@dataclass
class VerifyResult:
    """税务总局查验结果"""
    success: bool           # 是否查询成功
    is_valid: bool          # 发票是否有效
    message: str            # 结果描述
    raw_text: str = ""      # 页面原始文本
    image_bytes: bytes = b""  # 结果截图（PNG）


# ============================================================
# 验证码提示文字查找
# ============================================================

def _find_captcha_hint(page) -> str:
    """在税务总局查验页面查找验证码提示文字（如'请输入蓝色文字'）

    多层回退：CSS选择器 → 相邻元素 → 文本关键词 → JavaScript DOM 遍历
    """
    # ---- 第1层: 已知 CSS 选择器 ----
    selectors = [
        "#yzminfo",             # 税务总局页面：验证码提示文字所在 td
        "#yzm_tips", ".yzm-tips", ".captcha-tip", "#captchaTip",
        ".verify-tip", ".yzm_tip", "#yzmText",
        # 提示文字常见模式：输入框右侧的 span / font / label
        "#yzm + span", "#yzm + font", "#yzm + label",
        "#yzm ~ span", "#yzm ~ font",
        "font[color]",          # 带颜色属性的 font 标签（如 <font color="blue">）
        "span.yzm-tip", ".yzm-hint", "#yzmHint",
    ]
    for selector in selectors:
        try:
            el = page.locator(selector).first
            if el.count() > 0 and el.is_visible():
                text = el.inner_text().strip()
                if text and _looks_like_captcha_hint(text):
                    log.info("验证码提示 (CSS): %s → %s", selector, text)
                    return text
        except Exception:
            continue

    # ---- 第2层: #yzm 输入框附近的相邻元素 ----
    xpaths = [
        # 右侧紧邻元素
        "//input[@id='yzm']/following-sibling::*[1]",
        "//input[@id='yzm']/following-sibling::span[1]",
        "//input[@id='yzm']/following-sibling::font[1]",
        # 父元素的下一个兄弟（可能整行换行到下方）
        "//input[@id='yzm']/../following-sibling::*[1]",
        "//input[@id='yzm']/../following-sibling::td[1]",
        # yzm 所在 td 同行的下一个 td
        "//input[@id='yzm']/ancestor::td[1]/following-sibling::td[1]",
        # 前面兄弟（原始逻辑保留，有些布局中提示在上方）
        "//input[@id='yzm']/../preceding-sibling::*[1]",
    ]
    for xpath in xpaths:
        try:
            el = page.locator(f"xpath={xpath}").first
            if el.count() > 0 and el.is_visible():
                text = el.inner_text().strip()
                if text and _looks_like_captcha_hint(text):
                    log.info("验证码提示 (xpath): %s → %s", xpath, text)
                    return text
        except Exception:
            continue

    # ---- 第3层: Playwright 文本定位器 ----
    text_patterns = ["请输入", "输入图片", "颜色", "文字", "验证码"]
    for pattern in text_patterns:
        try:
            els = page.locator(f"text={pattern}").all()
            for el in els:
                try:
                    text = el.inner_text().strip()
                    if _looks_like_captcha_hint(text):
                        log.info("验证码提示 (text): pattern=%s → %s", pattern, text)
                        return text
                except Exception:
                    continue
        except Exception:
            continue

    # ---- 第4层: JavaScript DOM 遍历 ----
    try:
        hint = page.evaluate("""() => {
            const yzm = document.querySelector('#yzm');
            if (!yzm) return '';

            // 在 #yzm 的父容器中搜索包含关键词的元素
            let container = yzm.closest('td, div, tr, .form-group');
            if (!container) container = yzm.parentElement;
            if (!container) return '';

            function looksLikeHint(text) {
                text = (text || '').trim();
                if (text.length < 3 || text.length > 60) return false;
                const kw = ['输入', '文字', '颜色', '蓝色', '红色', '黄色', '绿色',
                            '黑色', '验证码', '图片', '字符', '数字', '字母', '汉字'];
                return kw.some(k => text.includes(k));
            }

            // 优先查 yzm 右侧的兄弟元素
            let sibling = yzm.nextElementSibling;
            while (sibling) {
                const t = sibling.textContent?.trim() || '';
                if (looksLikeHint(t)) return t;
                sibling = sibling.nextElementSibling;
            }

            // 再查容器内所有可见元素
            const all = container.querySelectorAll('span, font, label, div, p, b, i');
            for (const el of all) {
                if (el.id === 'yzm') continue;
                const t = el.textContent?.trim() || '';
                if (looksLikeHint(t)) return t;
            }

            return '';
        }""")
        if hint and len(hint.strip()) >= 2:
            log.info("验证码提示 (JS): %s", hint.strip())
            return hint.strip()
    except Exception:
        pass

    return ""


def _looks_like_captcha_hint(text: str) -> bool:
    """判断文本是否像验证码提示"""
    if len(text) < 3 or len(text) > 60:
        return False
    keywords = ["输入", "文字", "颜色", "蓝色", "红色", "黄色", "绿色", "黑色",
                "验证码", "图片", "字符", "数字", "字母", "汉字"]
    return any(kw in text for kw in keywords)


def _parse_verify_text(raw_text: str) -> tuple[bool, bool, str]:
    """解析税务总局查验结果页面的文本，返回 (success, is_valid, message)

    success : 页面是否成功加载并完成查询
    is_valid: 发票是否通过查验
    message : 人类可读的结果描述
    """
    if not raw_text:
        return (False, False, "查验结果页面为空")

    # ---- 查无此票 / 不一致 → 不通过 ----
    invalid_patterns = [
        ("查无此票", "查无此票 —— 该发票在税务机关系统中不存在"),
        ("不一致", "发票信息与税务机关记录不一致"),
        ("伪造", "疑似伪造发票"),
        ("不存在", "发票信息不存在"),
        ("信息不符", "发票信息与税务机关记录不符"),
    ]
    for pattern, msg in invalid_patterns:
        if pattern in raw_text:
            return (True, False, msg)

    # ---- 查询失败（验证码错误等） ----
    failure_patterns = [
        ("验证码错误", "验证码输入错误，请重新获取"),
        ("验证码不正确", "验证码不正确"),
        ("验证码已过期", "验证码已过期，请刷新"),
        ("请输入正确的验证码", "验证码错误"),
        ("系统繁忙", "税务系统繁忙，请稍后重试"),
        ("服务异常", "税务系统服务异常"),
    ]
    for pattern, msg in failure_patterns:
        if pattern in raw_text:
            return (False, False, msg)

    # ---- 如果页面包含发票关键字段 → 查验成功 ----
    required_fields = ["发票代码", "发票号码", "开票日期"]
    opt_fields = ["购方名称", "销方名称", "购买方", "销售方",
                  "金额", "价税合计", "税额", "税率"]

    has_required = sum(1 for f in required_fields if f in raw_text)
    has_optional = sum(1 for f in opt_fields if f in raw_text)

    if has_required >= 2:
        # 提取关键信息用于摘要
        lines = raw_text.split("\n")
        summary_parts = []
        for line in lines:
            line = line.strip()
            if not line:
                continue
            for field in required_fields + opt_fields:
                if field in line and len(line) < 80:
                    summary_parts.append(line)
                    break
            if len(summary_parts) >= 6:
                break
        summary = " | ".join(summary_parts[:6]) if summary_parts else "发票查验详情"
        return (True, True, summary)

    # ---- 无法判断 → 返回原始文本前100字 ----
    preview = raw_text.replace("\n", " ")[:100].strip()
    return (True, False, f"无法自动判断查验结果，请查看截图: {preview}...")


# ============================================================
# Playwright 查验客户端
# ============================================================

class TaxBureauClient:
    """税务总局发票查验客户端"""

    def __init__(self, headless: bool = True):
        if not _HAS_PLAYWRIGHT:
            raise ImportError("需要安装 Playwright: pip install playwright && playwright install chromium")
        self.headless = headless
        self._pw = None
        self._browser = None
        self._page = None

    def open(self):
        """启动浏览器并打开查验页面"""
        _file_log("TaxBureauClient.open() 启动浏览器...")
        self._pw = sync_playwright().start()
        launch_kwargs = {
            "headless": self.headless,
            "args": ["--ignore-certificate-errors"],
        }
        if _CHROMIUM_PATH:
            launch_kwargs["executable_path"] = _CHROMIUM_PATH
            _file_log(f"使用 executable_path={_CHROMIUM_PATH}")
        self._browser = self._pw.chromium.launch(**launch_kwargs)
        self._page = self._browser.new_page()
        self._page.goto(_URL, wait_until="networkidle", timeout=30000)
        log.info("已打开税务总局查验页面")
        _file_log("浏览器启动完成，已打开查验页面")

    def close(self):
        """关闭浏览器"""
        if self._browser:
            self._browser.close()
        if self._pw:
            self._pw.stop()
        log.info("浏览器已关闭")

    def __enter__(self):
        self.open()
        return self

    def __exit__(self, *args):
        self.close()

    def get_captcha_image(self) -> tuple[bytes, str]:
        """截取验证码图片，返回 (PNG bytes, 验证码要求文字)

        流程：点击验证码区域触发加载 → 等待图片实际出现 → 截取 → 读取要求文字
        """
        page = self._page
        captcha_el = page.locator("#yzm_img")
        captcha_el.wait_for(state="visible", timeout=10000)

        # 点击验证码区域触发加载
        captcha_el.click()
        time.sleep(1.5)

        # 等待验证码图片 src 变化
        for _ in range(10):
            src = captcha_el.get_attribute("src") or ""
            if src and len(src) > 50:
                break
            time.sleep(0.5)

        # 截取验证码元素
        img_bytes = captcha_el.screenshot()

        # 读取验证码要求文字（如"输入图片中的红色文字"）
        hint = _find_captcha_hint(page)

        log.info("已截取验证码图片 (%d bytes), 要求: %s", len(img_bytes), hint or "(未检测到)")
        return img_bytes, hint

    def get_captcha_base64(self) -> str:
        """获取验证码图片的 base64 编码"""
        img_bytes, _ = self.get_captcha_image()
        return base64.b64encode(img_bytes).decode()

    def fill_form(self, record: InvoiceRecord):
        """填写发票信息，支持数电发票（无发票代码）"""
        page = self._page
        is_digital = record.is_digital

        # 发票代码: 数电发票留空，传统发票填写
        if is_digital:
            page.fill("#fpdm", "")
            log.info("数电发票: 发票代码留空")
        else:
            page.fill("#fpdm", record.invoice_code)

        # 发票号码
        page.fill("#fphm", record.invoice_no)

        # 开票日期
        if record.invoice_date:
            page.fill("#kprq", record.invoice_date.strftime("%Y%m%d"))

        # 校验码后6位 或 金额（数电发票可能无校验码，用金额）
        if not is_digital and record.check_code and len(record.check_code) >= 6:
            page.fill("#kjje", record.check_code[-6:])
        elif record.total_amount > 0:
            page.fill("#kjje", f"{record.total_amount:.2f}")

        log.info("已填写: 代码=%s, 号码=%s, 日期=%s, 数电=%s",
                 record.invoice_code or "(空)", record.invoice_no,
                 record.invoice_date, is_digital)

    def submit_captcha(self, captcha_text: str):
        """输入验证码并提交"""
        page = self._page
        yzm_el = page.locator("#yzm")
        yzm_el.click()
        yzm_el.fill("")
        page.type("#yzm", captcha_text, delay=100)
        time.sleep(0.5)

        # 物理鼠标点击蓝色查验按钮 #checkfp
        btn = page.locator("#checkfp")
        box = btn.bounding_box()
        if box:
            x = box['x'] + box['width'] / 2
            y = box['y'] + box['height'] / 2
            log.info("物理点击查验按钮 #checkfp: x=%.0f, y=%.0f", x, y)
            page.mouse.click(x, y)
        else:
            log.warning("无法获取 #checkfp 坐标，尝试 click")
            btn.click(timeout=5000)

        page.wait_for_load_state("networkidle", timeout=30000)
        time.sleep(2)
        log.info("已提交验证码: %s", captcha_text)

    def parse_result(self) -> VerifyResult:
        """截取查验结果页面全部内容"""
        page = self._page
        try:
            time.sleep(2)
            # 整页截图（结果页面可能很长）
            img_bytes = page.screenshot(full_page=True)
            # 提取页面全部可见文本
            raw_text = page.inner_text("body").strip()
            success, is_valid, message = _parse_verify_text(raw_text)
            log.info("查验结果解析: success=%s, valid=%s, msg=%s", success, is_valid, message)
            return VerifyResult(
                success=success, is_valid=is_valid,
                message=message, raw_text=raw_text,
                image_bytes=img_bytes,
            )
        except Exception as e:
            log.error("截取结果异常: %s", e)
            return VerifyResult(success=False, is_valid=False,
                                message=f"截取异常: {e}")

    def verify_single(self, record: InvoiceRecord,
                      solver: CaptchaSolver) -> VerifyResult:
        """查验单张发票（自动填充 + 自动识别验证码 + 提交）"""
        # 刷新页面
        self._page.reload(wait_until="networkidle")
        time.sleep(1)

        # 填写表单
        self.fill_form(record)

        # 获取并识别验证码
        captcha_bytes, _ = self.get_captcha_image()
        captcha_text = solver.solve(captcha_bytes)

        # 提交
        self.submit_captcha(captcha_text)
        return self.parse_result()


# ============================================================
# 持久化浏览器会话（后台线程，解决 Streamlit 线程切换问题）
# ============================================================

class PersistentBrowserSession:
    """在独立后台线程中保持 Playwright 浏览器存活

    Streamlit 每次交互会重跑脚本，导致 Playwright 线程失效。
    此类将浏览器生命周期放在独立线程中，通过队列通信，彻底避免线程切换问题。
    """

    def __init__(self, headless: bool = False):
        self.headless = headless
        self._req_q: queue.Queue = queue.Queue()
        self._resp_q: queue.Queue = queue.Queue()
        self._thread: threading.Thread | None = None
        self._started = threading.Event()

    def start(self):
        """启动后台浏览器线程"""
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        self._started.wait(timeout=30)
        log.info("持久化浏览器会话已启动")

    def close(self):
        """关闭浏览器和后台线程"""
        if self._thread and self._thread.is_alive():
            self._req_q.put(("quit", None))
            self._thread.join(timeout=10)
        log.info("持久化浏览器会话已关闭")

    def is_alive(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def fill_form(self, record: InvoiceRecord):
        self._send("fill_form", record)

    def get_captcha_image(self) -> tuple[bytes, str]:
        return self._send("get_captcha", None)

    def submit_captcha(self, captcha_text: str):
        self._send("submit_captcha", captcha_text)

    def parse_result(self) -> VerifyResult:
        return self._send("parse_result", None)

    def reload(self):
        self._send("reload", None)

    def _send(self, cmd: str, data):
        """发送命令并等待结果"""
        if not self.is_alive():
            raise RuntimeError("浏览器会话已关闭")
        self._req_q.put((cmd, data))
        result = self._resp_q.get(timeout=60)
        if isinstance(result, Exception):
            raise result
        return result

    def _run(self):
        """后台线程主循环：启动浏览器并处理命令"""
        try:
            _file_log("后台线程启动，初始化 Playwright...")
            pw = sync_playwright().start()
            launch_kwargs = {
                "headless": self.headless,
                "args": ["--ignore-certificate-errors"],
            }
            if _CHROMIUM_PATH:
                launch_kwargs["executable_path"] = _CHROMIUM_PATH
                _file_log(f"后台线程使用 executable_path={_CHROMIUM_PATH}")
            browser = pw.chromium.launch(**launch_kwargs)
            _file_log("Chromium 启动成功")
            page = browser.new_page()
            page.goto(_URL, wait_until="networkidle", timeout=30000)
            self._started.set()
            log.info("后台浏览器已打开税务总局页面")

            while True:
                try:
                    cmd, data = self._req_q.get(timeout=300)
                except queue.Empty:
                    continue

                try:
                    if cmd == "quit":
                        break
                    elif cmd == "fill_form":
                        self._do_fill_form(page, data)
                        self._resp_q.put(None)
                    elif cmd == "get_captcha":
                        img = self._do_get_captcha(page)
                        self._resp_q.put(img)
                    elif cmd == "submit_captcha":
                        self._do_submit_captcha(page, data)
                        # 检查是否打开了新标签页（国税结果页可能弹窗）
                        new_page = self._find_new_page(page)
                        if new_page:
                            page = new_page
                        self._resp_q.put(None)
                    elif cmd == "parse_result":
                        result = self._do_parse_result(page)
                        self._resp_q.put(result)
                    elif cmd == "reload":
                        page.reload(wait_until="networkidle")
                        time.sleep(1)
                        self._resp_q.put(None)
                    else:
                        self._resp_q.put(ValueError(f"未知命令: {cmd}"))
                except Exception as e:
                    self._resp_q.put(e)

        except Exception as e:
            import traceback
            _file_log(f"后台浏览器线程异常: {e}\n{traceback.format_exc()}")
            log.error("后台浏览器线程异常: %s", e)
            self._started.set()
            try:
                self._resp_q.put(e)
            except Exception:
                pass
        finally:
            try:
                browser.close()
                pw.stop()
            except Exception:
                pass

    @staticmethod
    def _do_fill_form(page, record: InvoiceRecord):
        is_digital = record.is_digital
        if is_digital:
            page.fill("#fpdm", "")
        else:
            page.fill("#fpdm", record.invoice_code)
        page.fill("#fphm", record.invoice_no)
        if record.invoice_date:
            page.fill("#kprq", record.invoice_date.strftime("%Y%m%d"))
        if not is_digital and record.check_code and len(record.check_code) >= 6:
            page.fill("#kjje", record.check_code[-6:])
        elif record.total_amount > 0:
            page.fill("#kjje", f"{record.total_amount:.2f}")

    @staticmethod
    def _do_get_captcha(page) -> tuple[bytes, str]:
        captcha_el = page.locator("#yzm_img")
        captcha_el.wait_for(state="visible", timeout=10000)
        captcha_el.click()
        time.sleep(1.5)
        for _ in range(10):
            src = captcha_el.get_attribute("src") or ""
            if src and len(src) > 50:
                break
            time.sleep(0.5)
        img_bytes = captcha_el.screenshot()

        # 读取验证码要求文字
        hint = _find_captcha_hint(page)

        return img_bytes, hint

    @staticmethod
    def _do_submit_captcha(page, captcha_text: str):
        # 用 type() 逐字符输入验证码
        yzm_el = page.locator("#yzm")
        yzm_el.click()
        yzm_el.fill("")
        page.type("#yzm", captcha_text, delay=100)
        time.sleep(0.5)

        # 物理鼠标点击蓝色查验按钮 #checkfp
        btn = page.locator("#checkfp")
        box = btn.bounding_box()
        if box:
            x = box['x'] + box['width'] / 2
            y = box['y'] + box['height'] / 2
            log.info("物理点击查验按钮 #checkfp: x=%.0f, y=%.0f", x, y)
            page.mouse.click(x, y)
        else:
            log.warning("无法获取 #checkfp 坐标，尝试 click")
            btn.click(timeout=5000)

        page.wait_for_load_state("networkidle", timeout=30000)
        time.sleep(2)

    @staticmethod
    def _find_new_page(current_page):
        """检查提交查验后是否打开了新标签页（结果页），有则返回新页面"""
        try:
            time.sleep(1)
            all_pages = current_page.context.pages
            if len(all_pages) > 1:
                new_page = all_pages[-1]
                new_page.wait_for_load_state("networkidle", timeout=30000)
                log.info("检测到新标签页: %s", new_page.url)
                return new_page
        except Exception as e:
            log.warning("检查新页面异常: %s", e)
        return None

    @staticmethod
    def _do_parse_result(page) -> VerifyResult:
        try:
            time.sleep(2)
            # 整页截图（结果页面可能很长）
            img_bytes = page.screenshot(full_page=True)
            # 提取页面全部可见文本
            raw_text = page.inner_text("body").strip()
            success, is_valid, message = _parse_verify_text(raw_text)
            log.info("查验结果解析: success=%s, valid=%s, msg=%s", success, is_valid, message)
            return VerifyResult(
                success=success, is_valid=is_valid,
                message=message, raw_text=raw_text,
                image_bytes=img_bytes,
            )
        except Exception as e:
            return VerifyResult(success=False, is_valid=False, message=f"截取异常: {e}")


# ============================================================
# 便捷函数
# ============================================================

def verify_invoice_batch(
    records: list[InvoiceRecord],
    solver: CaptchaSolver,
    headless: bool = True,
    delay: float = 3.0,
) -> list[AuthResult]:
    """批量查验发票"""
    results = []
    with TaxBureauClient(headless=headless) as client:
        for i, record in enumerate(records):
            log.info("查验 [%d/%d]: %s/%s", i + 1, len(records),
                     record.invoice_code, record.invoice_no)
            try:
                vr = client.verify_single(record, solver)
                issues = []
                if not vr.success:
                    issues.append(f"查验失败: {vr.message}")
                elif not vr.is_valid:
                    issues.append(f"税务总局查验不通过: {vr.message}")

                results.append(AuthResult(
                    record=record,
                    issues=issues,
                    is_suspected_fake=len(issues) > 0,
                ))
            except Exception as e:
                log.error("查验异常: %s", e)
                results.append(AuthResult(
                    record=record,
                    issues=[f"查验异常: {e}"],
                    is_suspected_fake=True,
                ))

            if i < len(records) - 1:
                time.sleep(delay)

    fake_count = sum(1 for r in results if r.is_suspected_fake)
    log.info("批量查验完成: %d 条, 异常 %d 条", len(results), fake_count)
    return results


def verify_invoice_single(
    record: InvoiceRecord,
    solver: CaptchaSolver,
    headless: bool = True,
) -> AuthResult:
    """查验单张发票"""
    with TaxBureauClient(headless=headless) as client:
        vr = client.verify_single(record, solver)

    issues = []
    if not vr.success:
        issues.append(f"查验失败: {vr.message}")
    elif not vr.is_valid:
        issues.append(f"税务总局查验不通过: {vr.message}")

    return AuthResult(record=record, issues=issues, is_suspected_fake=len(issues) > 0)
