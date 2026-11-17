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
    """找到真正存放 yt-dlp.exe 的文件夹（打包后在程序目录，源码运行时在项目根）。"""
    candidates = []
    try:
        candidates.append(os.getcwd())
    except Exception:
        pass
    candidates.append(RUNTIME_APP_DIR)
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


def _detect_integrity_label(app_folder):
    """读取 yt-dlp.exe 的完整性标签行（读不到就返回空串）。"""
    try:
        process = subprocess.Popen(
            ["icacls", os.path.join(app_folder, "yt-dlp.exe")],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=subprocess.CREATE_NO_WINDOW
        )
        out, _err = process.communicate(timeout=15)
        text = _decode_console_output(out)
    except Exception:
        return ""
    for line in text.splitlines():
        if "Mandatory Level" in line:
            return line.strip()
    return ""


def _log_dependency_failure(text):
    """把依赖检查的失败细节追加到程序目录下的日志，方便事后排查。"""
    try:
        log_path = os.path.join(RUNTIME_APP_DIR, "dependency_error.log")
        with open(log_path, "a", encoding="utf-8") as fp:
            fp.write("[{}] {}\n".format(time.strftime("%Y-%m-%d %H:%M:%S"), text))
    except Exception:
        pass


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
    label_line = _detect_integrity_label(app_folder)
    detail = " ".join(text.split())[:600]
    if "low mandatory level" in label_line.lower():
        return t_format(
            "yt-dlp.exe 无法启动：它带有低完整性（Low）标签，解包用的临时目录建不出来。\n\n"
            "检测到的标签：{}\n\n"
            "原因：程序所在文件夹（{}）被打成了 Low。最常见的情况是这个文件夹被设成了沙箱类工具"
            "（例如 DSH）的工作区——这类工具给工作区授写权限时会给整棵目录树打上 Low 标签；"
            "从这种目录启动的 exe 会被系统强制以低完整性运行，写不了 %TEMP%，PyInstaller 解包因此失败。\n\n"
            "修复：以管理员身份打开「命令提示符」（开始菜单搜索 cmd → 右键 → 以管理员身份运行），执行：\n"
            "icacls \"{}\" /setintegritylevel \"(OI)(CI)Medium\" /T /C /Q\n\n"
            "然后重新启动本程序即可。\n\n原始报错：{}",
            label_line, app_folder, app_folder, detail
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


def check_dependencies():
    """检查必要的依赖是否存在"""
    global FFMPEG_CMD
    
    # 检查yt-dlp是否存在
    try:
        process = subprocess.Popen(
            ["yt-dlp.exe", "--version"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=subprocess.CREATE_NO_WINDOW
        )
        stdout_data, stderr_data = process.communicate()
        if process.returncode != 0:
            raw_output = _decode_console_output(stderr_data) + "\n" + _decode_console_output(stdout_data)
            _log_dependency_failure("yt-dlp.exe --version rc={} | {}".format(
                process.returncode, " ".join(raw_output.split())[:1200]))
            explained = _explain_ytdlp_failure(raw_output)
            if explained:
                return False, explained
            detail = " ".join(raw_output.split())[:300]
            if detail:
                return False, t_format("yt-dlp.exe无法运行（退出码 {}）。\n\n原始报错：{}",
                                       process.returncode, detail)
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
