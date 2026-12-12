"""应用入口点"""
import sys
import os
import time
import subprocess
import json
import re
import ctypes
import multiprocessing
import runpy
import io
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QApplication, QMessageBox

from .constants import RUNTIME_APP_DIR, WINDOWS_APP_USER_MODEL_ID, APP_ORGANIZATION_NAME, APP_DISPLAY_NAME
from . import utils
from .utils import _load_app_icon
from .app import VideoDownloaderApp
from . import _set_windows_app_user_model_id
from i18n import t, t_format


def _decode_console_output(raw):
    """把子进程输出解码成文本（优先 UTF-8，失败退回本机代码页）。"""
    if not raw:
        return ""
    if isinstance(raw, str):
        return raw
    try:
        return raw.decode("utf-8")
    except Exception:
        try:
            return raw.decode("mbcs", "replace")
        except Exception:
            return raw.decode("utf-8", "replace")


def _resolve_app_folder():
    """找到真正存放 yt-dlp.exe 的文件夹（打包后在 _internal，源码运行时在项目根）。"""
    candidates = []
    # PyInstaller onedir 打包后，随包的 exe 都在 _internal（即 sys._MEIPASS）里，
    # 不在 SourceCraft.exe 所在目录；漏掉这一项会让后面的 icacls 检查读错路径。
    try:
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.append(meipass)
    except Exception:
        pass
    try:
        candidates.append(os.getcwd())
    except Exception:
        pass
    candidates.append(RUNTIME_APP_DIR)
    candidates.append(os.path.join(RUNTIME_APP_DIR, "_internal"))
    try:
        candidates.append(os.path.dirname(RUNTIME_APP_DIR))
    except Exception:
        pass
    for folder in candidates:
        try:
            if folder and os.path.isfile(os.path.join(folder, "yt-dlp.exe")):
                return os.path.abspath(folder)
        except Exception:
            continue
    for folder in candidates:
        if folder:
            return os.path.abspath(folder)
    return os.getcwd()


def _read_acl_text(app_folder):
    """对 yt-dlp.exe 和它所在目录跑 icacls，返回原始文本（读不到就返回空串）。"""
    parts = []
    for target in (os.path.join(app_folder, "yt-dlp.exe"), app_folder):
        try:
            process = subprocess.Popen(
                ["icacls", target],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                creationflags=subprocess.CREATE_NO_WINDOW
            )
            out, _err = process.communicate(timeout=15)
            parts.append(_decode_console_output(out))
        except Exception:
            continue
    return "\n".join(parts)


def _detect_integrity_label(app_folder):
    """读取 yt-dlp.exe 的完整性标签行（读不到就返回空串）。"""
    for line in _read_acl_text(app_folder).splitlines():
        # 中英文系统都覆盖：Mandatory Level / 强制标签 / 低强制级别
        if ("Mandatory Level" in line or "强制标签" in line
                or "强制级别" in line or "Mandatory Level" in line):
            return line.strip()
    return ""


def _detect_deny_ace(app_folder):
    """找出针对 Everyone 的拒绝 ACE（沙箱工具给工作区打的写入/同步拒绝）。"""
    hits = []
    for line in _read_acl_text(app_folder).splitlines():
        upper = line.upper()
        if "DENY" in upper and "EVERYONE" in upper:
            hits.append(line.strip())
            continue
        if "拒绝" in line and ("Everyone" in line or "所有人" in line):
            hits.append(line.strip())
    return hits


def _log_dependency_failure(text):
    """把依赖检查的失败细节追加到程序目录下的日志，方便事后排查。"""
    try:
        log_path = os.path.join(RUNTIME_APP_DIR, "dependency_error.log")
        with open(log_path, "a", encoding="utf-8") as fp:
            fp.write("[{}] {}\n".format(time.strftime("%Y-%m-%d %H:%M:%S"), text))
    except Exception:
        pass


def _has_non_ascii_path(path):
    """路径里是否含有中文/全角等非 ASCII 字符（PyInstaller 单文件程序在这种路径下解包会失败）。"""
    try:
        return any(ord(ch) > 127 for ch in os.path.abspath(path))
    except Exception:
        return False


def _explain_ytdlp_failure(raw_output):
    """把 yt-dlp.exe 启动失败的原始输出翻译成可操作的原因说明；无法识别时返回 None。"""
    text = (raw_output or "").strip()
    if not text:
        return None
    lowered = text.lower()
    if not ("pyi-" in lowered
            or "could not create temporary directory" in lowered
            or "failed to create parent directory structure" in lowered):
        return None

    app_folder = _resolve_app_folder()
    detail = " ".join(text.split())[:600]

    # 第一优先：路径含中文/全角字符。实测过：同一个 yt-dlp.exe、同一个 %TEMP%，
    # 放在 C:\ytdlp_probe\ 下正常，放在含「（）」的目录下必定报 PYI-10900，
    # 与临时目录是否可写、低完整性标签、杀毒软件都无关。
    if _has_non_ascii_path(app_folder):
        target = os.path.join(os.path.expandvars("%LOCALAPPDATA%\\Programs"), "SourceCraft")
        return t_format(
            "yt-dlp.exe 无法启动：程序所在的文件夹路径里含有中文或全角字符"
            "（比如「（」「）」），PyInstaller 单文件程序在这种路径下建不出解包用的临时目录。\n\n"
            "程序目录：{}\n\n"
            "实测结论（同一份 yt-dlp.exe、同一个 %TEMP%）：\n"
            "· 放在 C:\\ytdlp_probe\\ 这类纯英文路径下 → 正常输出版本号；\n"
            "· 放在当前这种含全角括号的目录下 → 必定报 PYI-10900 Could not create temporary directory!\n"
            "所以和 %TEMP% 是否可写、低完整性（Low）标签、杀毒软件都无关，是路径本身的问题。\n\n"
            "修复：把整个程序目录移动或安装到纯英文路径再启动，例如\n"
            "  C:\\Program Files\\SourceCraft\n"
            "  {}\n"
            "（安装包默认就装到 %LOCALAPPDATA%\\Programs\\SourceCraft，是纯英文路径。）\n\n"
            "原始报错：{}",
            app_folder, target, detail
        )

    label_line = _detect_integrity_label(app_folder)
    deny_lines = _detect_deny_ace(app_folder)
    lowered_label = label_line.lower()
    is_low = ("low mandatory level" in lowered_label
              or "低强制级别" in label_line
              or "低完整性" in label_line)
    if is_low or deny_lines:
        evidence = "\n".join(
            ["· 完整性标签：" + (label_line or "未读到")]
            + ["· 拒绝 ACE：" + line for line in deny_lines[:3]]
        )
        return t_format(
            "yt-dlp.exe 无法启动：程序目录被沙箱类工具（DSH / Codex 等）当成了工作区，"
            "整棵目录树上留下了「低完整性（Low）」和「针对 Everyone 的拒绝 ACE（DENY，含 SYNCHRONIZE / 删除子项）」。\n\n"
            "程序目录：{}\n{}\n\n"
            "为什么只有 yt-dlp.exe 起不来：它是 PyInstaller 单文件程序，启动时要先在 %TEMP% 里解包一份自己，"
            "而解包前要拿一个带 SYNCHRONIZE 的目录句柄——正好被上面那条 DENY 拒掉，于是直接报 "
            "PYI-xxxx Could not create temporary directory! 并返回 -1。主程序本身是 onedir 打包，不用解包，"
            "所以界面能起来，只有依赖检查失败。和打包本身无关，也不影响 ffmpeg / 浏览器功能。\n\n"
            "修复（任选一条）：\n"
            "1) 把整个程序目录移出沙箱工作区再启动（最简单）：\n"
            "   robocopy \"{}\" \"D:\\SourceCraft\" /E\n"
            "2) 以管理员身份打开命令提示符，去掉标签并清掉拒绝 ACE：\n"
            "   icacls \"{}\" /setintegritylevel \"(OI)(CI)Medium\" /T /C /Q\n"
            "   icacls \"{}\" /inheritance:e /T /C /Q\n"
            "   icacls \"{}\" /remove:d Everyone /T /C /Q\n"
            "3) 用安装包安装到 %LOCALAPPDATA%\\Programs\\SourceCraft（纯英文、非沙箱路径）。\n\n"
            "原始报错：{}",
            app_folder, evidence, app_folder, app_folder, app_folder, app_folder, detail
        )
    return t_format(
        "yt-dlp.exe 无法启动：解包用的临时目录创建失败（PyInstaller 报错）。\n\n"
        "程序目录：{}\n\n"
        "常见原因：\n"
        "1. 程序所在文件夹被设成了沙箱类工具（例如 DSH）的工作区，被打上低完整性（Low）标签；\n"
        "2. 杀毒软件或「受控文件夹访问」阻止了 yt-dlp.exe 写临时目录；\n"
        "3. %TEMP% 指向了不可写的位置。\n\n"
        "如果属于第 1 种，以管理员身份打开命令提示符，执行：\n"
        "icacls \"{}\" /setintegritylevel \"(OI)(CI)Medium\" /T /C /Q\n\n"
        "原始报错：{}",
        app_folder, app_folder, detail
    )


def _probe_ytdlp(env=None):
    """跑一次 yt-dlp.exe --version，返回 (returncode, 合并后的输出文本)。"""
    process = subprocess.Popen(
        ["yt-dlp.exe", "--version"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=subprocess.CREATE_NO_WINDOW,
        env=env,
    )
    stdout_data, stderr_data = process.communicate()
    raw_output = _decode_console_output(stderr_data) + "\n" + _decode_console_output(stdout_data)
    return process.returncode, raw_output


def _retry_with_alt_temp():
    """%TEMP% 被拦/不可写时，换一个应用自建的临时目录重试一次。

    解决的是「解包目录建不出来」这一类问题里和标签无关的那一半：
    系统 TEMP 指向不存在、只读、或被杀软受控文件夹访问拦住的路径时，
    给它一个确定可写的目录就能继续跑。返回 (是否成功, 用到的目录)。
    """
    candidates = []
    try:
        local = os.environ.get("LOCALAPPDATA") or os.path.join(
            os.path.expanduser("~"), "AppData", "Local")
        candidates.append(os.path.join(local, "SourceCraft", "tmp"))
    except Exception:
        pass
    candidates.append(os.path.join(RUNTIME_APP_DIR, ".runtime_tmp"))

    for folder in candidates:
        try:
            os.makedirs(folder, exist_ok=True)
            probe = os.path.join(folder, ".write_probe")
            with open(probe, "w", encoding="utf-8") as fp:
                fp.write("ok")
            os.remove(probe)
        except Exception:
            continue
        env = dict(os.environ)
        env["TEMP"] = env["TMP"] = folder
        try:
            rc, _out = _probe_ytdlp(env)
        except Exception:
            continue
        if rc == 0:
            os.environ["TEMP"] = os.environ["TMP"] = folder
            return True, folder
    return False, ""


def check_dependencies():
    """检查必要的依赖是否存在"""
    global FFMPEG_CMD
    
    # 检查yt-dlp是否存在
    try:
        returncode, raw_output = _probe_ytdlp()
        if returncode != 0:
            # 先兜底：TEMP 不可写换个目录重试，成功就不打扰用户
            if ("pyi-" in raw_output.lower()
                    or "temporary directory" in raw_output.lower()):
                ok, _used = _retry_with_alt_temp()
                if ok:
                    returncode, raw_output = 0, ""
        if returncode != 0:
            _log_dependency_failure("yt-dlp.exe --version rc={} | app_dir={} | {}".format(
                returncode, _resolve_app_folder(), " ".join(raw_output.split())[:1200]))
            explained = _explain_ytdlp_failure(raw_output)
            if explained:
                return False, explained
            detail = " ".join(raw_output.split())[:300]
            if detail:
                return False, t_format("yt-dlp.exe无法运行（退出码 {}）。\n\n原始报错：{}",
                                       returncode, detail)
            return False, t("yt-dlp.exe未找到或无法运行")
    except Exception:
        return False, t("yt-dlp.exe未找到，请确保已安装yt-dlp或将yt-dlp.exe放在程序目录下")
    
    # 检查ffmpeg是否存在
    ffmpeg_cmd = None
    # 首先尝试使用当前目录下的ffmpeg.exe
    try:
        process = subprocess.Popen(
            ["ffmpeg.exe", "-version"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=subprocess.CREATE_NO_WINDOW
        )
        process.communicate()
        if process.returncode == 0:
            ffmpeg_cmd = "ffmpeg.exe"
    except Exception:
        pass
    
    # 如果当前目录下没有ffmpeg.exe，尝试使用系统PATH中的ffmpeg
    if ffmpeg_cmd is None:
        try:
            process = subprocess.Popen(
                ["ffmpeg", "-version"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                creationflags=subprocess.CREATE_NO_WINDOW
            )
            process.communicate()
            if process.returncode == 0:
                ffmpeg_cmd = "ffmpeg"
        except Exception:
            pass
    
    if ffmpeg_cmd is None:
        return False, t("ffmpeg未找到，请确保已安装ffmpeg或将ffmpeg.exe放在程序目录下")
    
    FFMPEG_CMD = ffmpeg_cmd
    return True, t("依赖检查通过")

def main():
    if len(sys.argv) >= 3 and sys.argv[1] == "--realesrgan-job":
        print("画质修复功能已从当前版本移除。")
        sys.exit(2)

    # === 【关键】在创建QApplication之前设置属性 ===
    # 使用软件OpenGL防止WebEngine崩溃
    QApplication.setAttribute(Qt.AA_UseSoftwareOpenGL)
    # 共享OpenGL上下文，有助于音视频播放
    QApplication.setAttribute(Qt.AA_ShareOpenGLContexts, True)
    _set_windows_app_user_model_id()
    
    app = QApplication(sys.argv)
    app.setOrganizationName(APP_ORGANIZATION_NAME)
    app.setApplicationName(APP_DISPLAY_NAME)
    app_icon = _load_app_icon()
    if not app_icon.isNull():
        app.setWindowIcon(app_icon)
    
    # === 【音频修复】确保Chromium参数已设置 ===
    print("[App] 音频修复参数已设置:")
    print(f"  QTWEBENGINE_CHROMIUM_FLAGS: {os.environ.get('QTWEBENGINE_CHROMIUM_FLAGS', 'N/A')[:100]}...")
    
    # 检查依赖
    success, message = check_dependencies()
    if not success:
        QMessageBox.critical(None, t("依赖检查失败"), message)
        sys.exit(1)
    
    # === 【许可证检查】启动时验证授权状态 ===
    license_manager = None
    try:
        from license_dialogs import check_license_on_startup
        from license_manager import LicenseManager

        startup_begin = time.perf_counter()
        license_manager = LicenseManager()

        # 检查许可证状态
        if not check_license_on_startup(manager=license_manager):
            # 用户选择退出
            print("[App] 用户未激活，程序退出")
            sys.exit(0)
        
        print("[App] 许可证验证通过")
        print(t_format("[Startup] 授权阶段耗时: {:.2f}s", time.perf_counter() - startup_begin))
    except ImportError as e:
        if getattr(sys, "frozen", False):
            QMessageBox.critical(None, t("授权错误"), t_format("授权模块缺失或损坏，请重新安装：\n{}", str(e)))
            sys.exit(1)
        # 开发模式允许无授权模块启动，便于调试
        print(t_format("[App] 许可证模块未加载（开发模式）: {}", e))
    except Exception as e:
        print(t_format("[App] 许可证检查异常: {}", e))
        QMessageBox.critical(None, t("授权错误"), t_format("程序授权检查异常，请联系客服：\n{}", str(e)))
        sys.exit(1)
    
    window_create_begin = time.perf_counter()
    window = VideoDownloaderApp(license_manager=license_manager)
    if not app_icon.isNull():
        window.setWindowIcon(app_icon)
    print(t_format("[Startup] 主窗口构建耗时: {:.2f}s", time.perf_counter() - window_create_begin))
    window.show()
    sys.exit(app.exec_())

if __name__ == "__main__":
    main()
