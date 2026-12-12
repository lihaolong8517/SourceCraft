"""SourceCraft 启动入口（开发态 `python -m video_downloader` 与 PyInstaller 打包态共用）。

【历史坑 / 不要再犯】
本文件此前没有任何 import，却直接使用 sys / os / playwright_fix / main 等名字，
等于指望"上层已经把名字注入到 __main__ 命名空间"。两种启动方式的结果完全不同：

  · 打包态：PyInstaller 的 bootstrap 恰好把 os / sys 等少数名字留在了 __main__ 里，
    所以能一路执行到第 41 行才抛 NameError: name 'playwright_fix' is not defined；
  · 开发态：`python -m 包名` 的 __main__ 是干净命名空间，第 3 行就 NameError: name 'sys'。

__main__ 的全局命名空间不会继承包内部的名字（包 __init__ 里 import 的东西与这里无关），
因此本文件必须自给自足：所有依赖显式 import，需要包内对象时显式 from video_downloader import ...。
这也保证 PyInstaller 的静态分析能看到入口依赖，从而把整个 video_downloader 包收进 PYZ。
"""

import importlib.util
import io
import os
import sys
import time


def _is_playwright_launcher():
    """主进程是否以 `--playwright-launcher` 拉起本程序（浏览器子进程）。"""
    return len(sys.argv) > 1 and sys.argv[1] == "--playwright-launcher"


def _ensure_project_root_on_sys_path():
    """开发态把项目根加入 sys.path（i18n.py / playwright_fix.py / locales 都在根目录）。"""
    if getattr(sys, "frozen", False):
        return
    try:
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    except Exception:
        return
    if root and root not in sys.path:
        sys.path.insert(0, root)


def _fix_std_streams():
    """windowed 打包或管道下发时 stdin/stdout/stderr 可能无效，先兜住再执行任何 print。"""
    def fix_std_handle(handle_name, fd, mode):
        try:
            handle = getattr(sys, handle_name)
            # 如果句柄是 None 或无效，尝试恢复或替换
            if handle is None:
                try:
                    # 尝试从 FD 恢复（适用于子进程 Pipe 继承）
                    setattr(sys, handle_name, os.fdopen(fd, mode, buffering=1, encoding="utf-8"))
                except Exception:
                    # 失败则说明没有关联的 Pipe 或 Console，回退到 devnull
                    setattr(sys, handle_name, open(os.devnull, mode))
            else:
                try:
                    handle.fileno()
                except (OSError, io.UnsupportedOperation, AttributeError):
                    try:
                        handle.close()
                    except Exception:
                        pass
                    try:
                        setattr(sys, handle_name, os.fdopen(fd, mode, buffering=1, encoding="utf-8"))
                    except Exception:
                        setattr(sys, handle_name, open(os.devnull, mode))
        except Exception:
            try:
                setattr(sys, handle_name, io.StringIO("") if "r" in mode else io.StringIO())
            except Exception:
                pass

    fix_std_handle("stderr", 2, "w")
    fix_std_handle("stdout", 1, "w")
    # 关键：打包子进程命令通道依赖 stdin（用于 COOKIES/PING 等指令）
    # 部分机器在 windowed frozen 下 stdin 句柄可能无效，需显式修复
    fix_std_handle("stdin", 0, "r")


def _setup_playwright_environment(mute_stdout=False):
    """确保 PLAYWRIGHT_BROWSERS_PATH 等环境变量在启动任何功能前就位。"""
    try:
        import playwright_fix
    except Exception as exc:  # 缺模块不应该把整个程序拦在启动阶段
        print(f"[Playwright Fix] [WARN] 无法导入 playwright_fix: {exc}", flush=True)
        return False

    saved_stdout = sys.stdout
    if mute_stdout:
        # launcher 子进程的 stdout 是与主进程通信的通道，不能被诊断日志污染
        try:
            sys.stdout = open(os.devnull, "w", encoding="utf-8")
        except Exception:
            saved_stdout = None
    try:
        playwright_fix.setup_playwright_environment()
        playwright_fix.fix_windows_path_env()
        return True
    except Exception as exc:
        print(f"[Playwright Fix] [WARN] 环境设置失败: {exc}", flush=True)
        return False
    finally:
        if mute_stdout:
            try:
                sys.stdout.close()
            except Exception:
                pass
            sys.stdout = saved_stdout


def _find_runtime_file(filename):
    """按 打包（_internal / exe 同级）与 开发（项目根 / 包目录）两种布局找运行期文件。"""
    candidates = []
    try:
        if getattr(sys, "frozen", False):
            exe_dir = os.path.dirname(os.path.abspath(sys.executable))
            candidates.extend([
                os.path.join(exe_dir, "_internal", filename),
                os.path.join(exe_dir, filename),
            ])
        else:
            pkg_dir = os.path.dirname(os.path.abspath(__file__))
            candidates.extend([
                os.path.dirname(pkg_dir) + os.sep + filename,
                os.path.join(pkg_dir, filename),
            ])
    except Exception:
        pass
    for path in candidates:
        try:
            if os.path.isfile(path):
                return path
        except Exception:
            continue
    return None


def _load_playwright_browser_module():
    """取 playwright_browser 模块：优先程序目录的 .py（可热修），否则用打包进 PYZ 的副本。

    注意：这里刻意不 import video_downloader 包 —— 包 __init__ 会拉起 PyQt5 和
    playwright_browser，往 launcher 子进程的 stdout 里写日志会破坏父子进程通信。
    """
    module_path = _find_runtime_file("playwright_browser.py")
    if module_path:
        try:
            spec = importlib.util.spec_from_file_location("playwright_browser_runtime", module_path)
            if spec is not None and spec.loader is not None:
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                return module
        except Exception as exc:
            try:
                print(f"[BROWSER] WARN: 加载 {module_path} 失败，改用内置副本: {exc}", flush=True)
            except Exception:
                pass

    import playwright_browser as module
    return module


def _warn_if_install_path_unsafe():
    """打包态自检：程序目录含中文/全角字符时，随包附带的单文件子程序（yt-dlp.exe）解包会失败。

    实测（同一份 yt-dlp.exe、同一个 %TEMP%）：放在 C:\\ 下的纯英文目录能正常输出 --version，
    放在含「（）」的目录下则必定报 PYI-10900 Could not create temporary directory!。
    因此这里只做提示与留痕，不阻断启动（ffmpeg/浏览器等其它功能不受影响）。
    """
    if not getattr(sys, "frozen", False):
        return
    try:
        exe_dir = os.path.dirname(os.path.abspath(sys.executable))
    except Exception:
        return
    if not any(ord(ch) > 127 for ch in exe_dir):
        return

    line = (
        "[启动检查] 程序目录含中文或全角字符：{}\n"
        "[启动检查] PyInstaller 单文件子程序（yt-dlp.exe）在该路径下建不出解包临时目录，"
        "下载/解析会失败。请把整个程序目录移动到纯英文路径，例如 C:\\Program Files\\SourceCraft。"
    ).format(exe_dir)
    try:
        print(line, flush=True)
    except Exception:
        pass
    stamp = "[{}] {}\n".format(time.strftime("%Y-%m-%d %H:%M:%S"), line)
    for log_dir in (os.path.join(os.path.expandvars("%APPDATA%"), "SourceCraft"), exe_dir):
        try:
            os.makedirs(log_dir, exist_ok=True)
            with open(os.path.join(log_dir, "startup_path_warning.log"), "a", encoding="utf-8") as fp:
                fp.write(stamp)
            break
        except Exception:
            continue


if __name__ == '__main__':
    # === 第一步：先修 std 流，之后才允许任何 print ===
    if getattr(sys, "frozen", False) and sys.platform == "win32":
        _fix_std_streams()

    if not _is_playwright_launcher():
        _warn_if_install_path_unsafe()

    _ensure_project_root_on_sys_path()

    # === 第二步：【关键】环境修复 ===
    # 确保 PLAYWRIGHT_BROWSERS_PATH 等环境变量在启动任何功能前已正确设置
    _setup_playwright_environment(mute_stdout=_is_playwright_launcher())


if __name__ == '__main__':
    # 如果是 playwright 启动子进程，直接运行 launcher 逻辑并退出
    if _is_playwright_launcher():
        try:
            launcher_script = sys.argv[2] if len(sys.argv) > 2 else ""
            if launcher_script and os.path.isfile(launcher_script):
                import runpy

                # 统一开发态与打包态：都执行同一份 _launcher.py
                script_argv = [launcher_script] + sys.argv[3:]
                old_argv = sys.argv
                try:
                    sys.argv = script_argv
                    runpy.run_path(launcher_script, run_name="__main__")
                finally:
                    sys.argv = old_argv
            else:
                # 兼容回退：若脚本不存在，继续使用内置 launcher
                _load_playwright_browser_module().run_launcher()
        except Exception as e:
            try:
                print(f"[BROWSER] ERROR: BROWSER_UNKNOWN|启动子进程失败: {e}", flush=True)
            except Exception:
                pass
        sys.exit(0)

    import multiprocessing

    multiprocessing.freeze_support()


# Launch the application
if __name__ == '__main__':
    from video_downloader.main import main

    main()
