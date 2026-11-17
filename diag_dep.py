# -*- coding: utf-8 -*-
"""依赖/解包排查：在用户自己的环境里复现 yt-dlp.exe（PyInstaller 单文件）解包失败。

只做读取和 `--version` 测试，不改动程序文件；会复制一份 yt-dlp.exe 到临时目录做对照。
结果写入同目录 diag_dep_result.txt（UTF-8），并同时打印到窗口。
"""
import hashlib
import os
import shutil
import subprocess
import sys
import traceback
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "diag_dep_result.txt")
EXE = os.path.join(HERE, "yt-dlp.exe")
_lines = []


def log(msg=""):
    print(msg)
    _lines.append(str(msg))


def flush():
    try:
        with open(OUT, "w", encoding="utf-8", errors="replace") as fh:
            fh.write("\n".join(_lines) + "\n")
    except Exception:
        pass


def cut(data, limit=1200):
    if data is None:
        return "<None>"
    if isinstance(data, bytes):
        data = data.decode("utf-8", "replace")
    data = data.strip()
    return (data[:limit] + " ...(截断)") if len(data) > limit else (data or "<空>")


def sh(cmd):
    """跑一个系统命令并返回合并输出（用于 icacls / whoami）。"""
    try:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        out, _ = p.communicate(timeout=60)
        return cut(out, 2000)
    except Exception:
        return "执行失败: " + traceback.format_exc()


def try_run(label, args, env=None, cwd=None):
    log("")
    log("--- " + label + " ---")
    log("  命令 : %r" % (args,))
    log("  cwd  : %r" % (cwd or os.getcwd()))
    if env is not None:
        log("  TEMP : %r" % env.get("TEMP"))
    try:
        p = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                             env=env, cwd=cwd)
        out, err = p.communicate(timeout=180)
        log("  退出码: %r" % p.returncode)
        log("  stdout: %s" % cut(out, 400))
        log("  stderr: %s" % cut(err, 800))
        return p.returncode
    except Exception:
        log("  抛出异常: " + traceback.format_exc().strip().splitlines()[-1])
        log("  完整异常: " + cut(traceback.format_exc(), 600))
        return None


def mei_snapshot(path):
    """列出 TEMP 下的 _MEI* 解包目录（PyInstaller 单文件解包产物）。"""
    try:
        return sorted(n for n in os.listdir(path) if n.startswith("_MEI"))
    except Exception:
        return ["<无法列出: %s>" % traceback.format_exc().strip().splitlines()[-1]]


def writable_test(path, name):
    """测试能否在 path 下创建目录和文件。"""
    d = os.path.join(path, name)
    try:
        os.makedirs(d, exist_ok=True)
        f = os.path.join(d, "t.txt")
        with open(f, "w", encoding="utf-8") as fh:
            fh.write("ok")
        os.remove(f)
        os.rmdir(d)
        return "可写"
    except Exception:
        return "不可写 -> " + traceback.format_exc().strip().splitlines()[-1]


def main():
    log("=== 依赖排查（用户环境）%s ===" % datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    log("python      : %s" % sys.executable)
    log("python 版本 : %s" % sys.version.replace("\n", " "))
    log("脚本目录    : %s" % HERE)
    log("当前目录    : %s" % os.getcwd())
    log("TEMP        : %r" % os.environ.get("TEMP"))
    log("TMP         : %r" % os.environ.get("TMP"))
    log("LOCALAPPDATA: %r" % os.environ.get("LOCALAPPDATA"))
    temp = os.environ.get("TEMP") or ""
    log("TEMP 存在吗 : %s" % os.path.isdir(temp))
    flush()

    log("")
    log("=== 完整性/权限 ===")
    try:
        st = os.stat(EXE)
        log("yt-dlp.exe 大小 %d  mtime %s" % (st.st_size, datetime.fromtimestamp(st.st_mtime)))
        h = hashlib.sha256()
        with open(EXE, "rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                h.update(chunk)
        log("yt-dlp.exe sha256 %s" % h.hexdigest())
    except Exception:
        log("yt-dlp.exe 读取失败: " + traceback.format_exc().strip().splitlines()[-1])
    log("icacls yt-dlp.exe :\n" + sh(["icacls", EXE]))
    log("icacls 脚本目录 :\n" + sh(["icacls", HERE]))
    log("whoami /groups (Mandatory Label):\n" + sh(["cmd", "/c", "whoami /groups | findstr /i \"Mandatory\""]))
    log("")
    log("=== 临时目录可写性 ===")
    log("TEMP 下建目录/文件 : %s" % writable_test(temp, "_dsh_diag_probe"))
    log("icacls TEMP :\n" + sh(["icacls", temp]))
    log("TEMP 下现有 _MEI* 解包目录: %r" % (mei_snapshot(temp),))
    flush()

    log("")
    log("=== 1) 复现：默认环境裸名调用 ===")
    try_run("A 默认环境", ["yt-dlp.exe", "--version"])

    log("")
    log("=== 2) 换工作目录后调用（排除 CWD 影响）===")
    try_run("B cwd=C:\\", ["yt-dlp.exe", "--version"], cwd="C:\\")
    try_run("C cwd=TEMP", [EXE, "--version"], cwd=temp)

    log("")
    log("=== 3) 把 yt-dlp.exe 复制到其它位置再跑（排除 E 盘/工作区权限问题）===")
    copies = [
        ("D 复制到 TEMP", os.path.join(temp, "diag_ytdlp.exe")),
        ("E 复制到桌面", os.path.join(os.path.expanduser("~"), "Desktop", "diag_ytdlp.exe")),
    ]
    for label, dst in copies:
        try:
            shutil.copy2(EXE, dst)
            log("  已复制到: %s" % dst)
            try_run(label, [dst, "--version"])
        except Exception:
            log("  复制失败: " + traceback.format_exc().strip().splitlines()[-1])

    log("")
    log("=== 4) 失败前后 %TEMP% 里 _MEI* 解包目录的变化（判断是否建了一半）===")
    log("  失败前的 _MEI*: %r" % (mei_snapshot(temp),))
    try_run("F 再跑一次（观察解包目录）", ["yt-dlp.exe", "--version"])
    log("  失败后的 _MEI*: %r" % (mei_snapshot(temp),))
    log("")
    log("=== 4b) 把 yt-dlp.exe 的输出直接交给控制台（若窗口里出现英文报错，请一起告诉我）===")
    try:
        rc = subprocess.call([EXE, "--version"])
        log("  退出码: %r" % rc)
    except Exception:
        log("  异常: " + traceback.format_exc().strip().splitlines()[-1])

    log("")
    log("=== 5) 对照：非 PyInstaller 的 ffmpeg.exe ===")
    for cand in (os.path.join(HERE, "ffmpeg.exe"), "ffmpeg"):
        try_run("ffmpeg %s" % cand, [cand, "-version"])

    log("")
    log("=== 6) 打包版主程序信息（供参考）===")
    for cand in (os.path.join(HERE, "dist", "SourceCraft", "SourceCraft.exe"),
                 os.path.join(HERE, "SourceCraft.exe")):
        if os.path.exists(cand):
            st = os.stat(cand)
            log("存在: %s  %d 字节  mtime %s" % (cand, st.st_size, datetime.fromtimestamp(st.st_mtime)))

    log("")
    log("=== 清理复制出来的测试文件 ===")
    for label, dst in copies:
        try:
            if os.path.exists(dst):
                os.remove(dst)
                log("已删除: %s" % dst)
        except Exception:
            log("删除失败（可手动删）: %s" % dst)

    flush()
    print("\n结果已写入: %s" % OUT)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        log("脚本异常: " + traceback.format_exc())
        flush()
