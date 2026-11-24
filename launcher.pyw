# -*- coding: utf-8 -*-
"""Start the local server and open 济济一讲 in an Edge app window."""
from __future__ import annotations

import os
import subprocess
import threading
import time
import webbrowser

from server import create_server

ROOT = os.path.dirname(os.path.abspath(__file__))


def find_edge() -> str:
    candidates = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ]
    return next((path for path in candidates if os.path.exists(path)), "")


def show_error(message: str) -> None:
    try:
        import tkinter as tk
        from tkinter import messagebox

        root = tk.Tk()
        root.withdraw()
        messagebox.showerror("济济一讲", message, parent=root)
        root.destroy()
    except Exception:
        pass


def main() -> None:
    server = create_server(0)
    port = server.server_address[1]
    url = f"http://127.0.0.1:{port}/"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    edge = find_edge()
    try:
        if edge:
            profile_dir = os.path.join(ROOT, ".edge-profile")
            os.makedirs(profile_dir, exist_ok=True)
            command = [
                edge,
                f"--app={url}",
                f"--user-data-dir={profile_dir}",
                "--window-size=1220,900",
                "--no-first-run",
                "--disable-sync",
                "--disable-features=msEdgeSidebarV2",
            ]
            process = subprocess.Popen(command)
            process.wait()
        else:
            webbrowser.open(url)
            time.sleep(3600)
    except Exception as exc:
        show_error(f"启动失败：{exc}")
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
