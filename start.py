#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""一键启动后端（uvicorn）与前端（vite）开发服务。

用法：
    python start.py                # 启动前后端，等服务就绪后自动打开浏览器
    python start.py --no-open      # 不自动打开浏览器
    python start.py --backend-only # 只启动后端
    python start.py --frontend-only# 只启动前端

按 Ctrl+C 会把两个服务一起关掉。
"""

import argparse
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parent
FRONTEND_DIR = ROOT / "frontend"

BACKEND_HOST = "127.0.0.1"
BACKEND_PORT = 8000
FRONTEND_PORT = 5173

IS_WINDOWS = os.name == "nt"


# ---------------------------------------------------------------- 基础工具

def log(message, tag="启动"):
    print(f"[{tag}] {message}", flush=True)


def fail(message):
    print(f"[错误] {message}", flush=True)
    sys.exit(1)


def venv_python():
    """优先用项目虚拟环境里的解释器，没有就回退到当前解释器。"""
    candidates = [
        ROOT / ".venv" / "Scripts" / "python.exe",
        ROOT / ".venv" / "bin" / "python",
    ]
    for item in candidates:
        if item.exists():
            return str(item)
    return sys.executable


def port_in_use(host, port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex((host, port)) == 0


def wait_port(host, port, timeout, proc=None):
    """等待端口可连接；进程提前退出则立刻返回 False。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if port_in_use(host, port):
            return True
        if proc is not None and proc.poll() is not None:
            return False
        time.sleep(0.3)
    return False


def wait_http(url, timeout, proc=None):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urlopen(url, timeout=1) as resp:
                if resp.status < 500:
                    return True
        except (URLError, OSError):
            pass
        if proc is not None and proc.poll() is not None:
            return False
        time.sleep(0.4)
    return False


def kill_tree(proc):
    """结束子进程及其子进程（npm 会再拉起 node）。"""
    if proc is None or proc.poll() is not None:
        return
    try:
        if IS_WINDOWS:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
        else:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
    except Exception:
        pass


def pump(stream, prefix):
    """把子进程输出逐行转发到当前终端，便于两个服务日志混排时区分。"""
    for line in iter(stream.readline, ""):
        text = line.rstrip()
        if text:
            print(f"{prefix} {text}", flush=True)
    stream.close()


def spawn(command, cwd, prefix, shell=False):
    proc = subprocess.Popen(
        command,
        cwd=str(cwd),
        shell=shell,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
        text=True,
        bufsize=1,
        encoding="utf-8",
        errors="replace",
    )
    threading.Thread(target=pump, args=(proc.stdout, prefix), daemon=True).start()
    return proc


# ---------------------------------------------------------------- 启动步骤

def prepare_backend():
    python = venv_python()
    if python == sys.executable and not (ROOT / ".venv").exists():
        log("未找到 .venv，将使用当前 Python 解释器", "后端")
    return python


def start_backend():
    if port_in_use(BACKEND_HOST, BACKEND_PORT):
        log(f"端口 {BACKEND_PORT} 已被占用，跳过启动（可能后端已在运行）", "后端")
        return None

    python = prepare_backend()
    command = [
        python, "-m", "uvicorn", "src.api:app",
        "--host", BACKEND_HOST,
        "--port", str(BACKEND_PORT),
        "--reload",
    ]
    log("启动 uvicorn ...", "后端")
    proc = spawn(command, ROOT, "[后端]")

    if not wait_http(f"http://{BACKEND_HOST}:{BACKEND_PORT}/health", 60, proc):
        if proc.poll() is not None:
            log("后端进程已退出，请检查上方报错", "后端")
        else:
            log("等待 /health 超时，服务可能仍在初始化", "后端")
        return proc

    log(f"就绪 → http://{BACKEND_HOST}:{BACKEND_PORT}/docs", "后端")
    return proc


def start_frontend():
    npm = shutil.which("npm")
    if not npm:
        fail("未找到 npm，请先安装 Node.js 并确保 npm 在 PATH 中")

    if not FRONTEND_DIR.exists():
        fail(f"未找到前端目录：{FRONTEND_DIR}")

    if not (FRONTEND_DIR / "node_modules").exists():
        log("首次运行，安装前端依赖（可能需要几分钟）...", "前端")
        install = subprocess.run("npm install", cwd=str(FRONTEND_DIR), shell=True)
        if install.returncode != 0:
            fail("前端依赖安装失败")

    if port_in_use("127.0.0.1", FRONTEND_PORT):
        log(f"端口 {FRONTEND_PORT} 已被占用，跳过启动（可能前端已在运行）", "前端")
        return None

    # --strictPort：端口被占用时直接报错，避免 vite 自动改端口导致地址不准
    command = f"npm run dev -- --port {FRONTEND_PORT} --strictPort"
    log("启动 vite ...", "前端")
    proc = spawn(command, FRONTEND_DIR, "[前端]", shell=True)

    if not wait_port("127.0.0.1", FRONTEND_PORT, 60, proc):
        if proc.poll() is not None:
            log("前端进程已退出，请检查上方报错", "前端")
        else:
            log("等待端口超时，vite 可能仍在启动", "前端")
        return proc

    log(f"就绪 → http://localhost:{FRONTEND_PORT}", "前端")
    return proc


def main():
    parser = argparse.ArgumentParser(description="一键启动前后端开发服务")
    parser.add_argument("--no-open", action="store_true", help="不自动打开浏览器")
    parser.add_argument("--backend-only", action="store_true", help="只启动后端")
    parser.add_argument("--frontend-only", action="store_true", help="只启动前端")
    args = parser.parse_args()

    log(f"项目根目录：{ROOT}")

    backend = None
    frontend = None
    started = []

    try:
        if not args.frontend_only:
            backend = start_backend()
            if backend is not None:
                started.append(backend)

        if not args.backend_only:
            frontend = start_frontend()
            if frontend is not None:
                started.append(frontend)

        if not args.no_open and not args.backend_only and not args.frontend_only:
            webbrowser.open(f"http://localhost:{FRONTEND_PORT}")
            log(f"已在浏览器打开 http://localhost:{FRONTEND_PORT}")

        if not started:
            log("两个端口都已被占用，没有需要启动的服务")
            return

        log("服务运行中，按 Ctrl+C 停止")

        while True:
            time.sleep(0.8)
            for proc in started:
                if proc.poll() is not None:
                    log("有服务已退出，正在关闭其余服务")
                    raise KeyboardInterrupt

    except KeyboardInterrupt:
        log("正在停止服务 ...")
    finally:
        for proc in started:
            kill_tree(proc)
        log("已全部停止")


if __name__ == "__main__":
    main()
