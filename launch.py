"""Pomodoro Desktop Launcher

Opens pomodoro.html in a native-feeling desktop window (Edge --app mode)
and provides an HTTP backend for always-on-top window management.
The HTML is served from the HTTP server to ensure same-origin requests.
"""

import ctypes
import ctypes.wintypes
import http.server
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.parse

HTML_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pomodoro.html")
WINDOW_TITLE = "Pomodoro"

EDGE_PATHS = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

HWND_TOPMOST = -1
HWND_NOTOPMOST = -2
SWP_NOMOVE = 2
SWP_NOSIZE = 1


def find_edge_path():
    for p in EDGE_PATHS:
        if os.path.exists(p):
            return p
    found = shutil.which("msedge")
    if found:
        return found
    return None


def find_window_by_title_and_pid(title_substring, pid):
    """Find a top-level window whose title contains the given substring
    AND belongs to the given process ID."""
    result = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.wintypes.HWND, ctypes.wintypes.LPARAM)
    def enum_callback(hwnd, lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        # Check process ownership
        window_pid = ctypes.wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(window_pid))
        if window_pid.value != pid:
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length == 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        if title_substring.lower() in buf.value.lower():
            result.append(hwnd)
            return False
        return True

    user32.EnumWindows(enum_callback, 0)
    return result[0] if result else None


def set_always_on_top(hwnd, enabled):
    """Pin or unpin a window to be always on top."""
    if not hwnd:
        return
    if enabled:
        user32.SetWindowPos(
            hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE
        )
    else:
        user32.SetWindowPos(
            hwnd, HWND_NOTOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE
        )


def find_browser_window(pid, timeout=8):
    """Wait for the Edge app window to appear, then return its handle."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        hwnd = find_window_by_title_and_pid(WINDOW_TITLE, pid)
        if hwnd:
            return hwnd
        time.sleep(0.3)
    return None


class BackendHandler(http.server.BaseHTTPRequestHandler):
    """HTTP handler: serves the Pomodoro HTML and handles always-on-top toggle."""

    hwnd_ref = None  # Set by the launcher thread

    def do_OPTIONS(self):
        self.send_response(204)
        self._send_cors_headers()
        self.end_headers()

    def do_GET(self):
        if self.path == "/" or self.path == "/index.html":
            self._serve_html()
        elif self.path == "/ping":
            self.send_response(200)
            self._send_cors_headers()
            self.end_headers()
            self.wfile.write(b"ok")
        else:
            self.send_response(404)
            self._send_cors_headers()
            self.end_headers()

    def do_POST(self):
        if self.path == "/always-on-top":
            length = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(length) if length else b"{}"
            try:
                data = json.loads(body)
                enabled = data.get("enabled", False)
                if BackendHandler.hwnd_ref:
                    set_always_on_top(BackendHandler.hwnd_ref, enabled)
                self.send_response(200)
                self._send_cors_headers()
                self.end_headers()
                self.wfile.write(b"ok")
            except json.JSONDecodeError:
                self.send_response(400)
                self._send_cors_headers()
                self.end_headers()
        else:
            self.send_response(404)
            self._send_cors_headers()
            self.end_headers()

    def _serve_html(self):
        try:
            with open(HTML_PATH, "r", encoding="utf-8") as f:
                html = f.read()
            data = html.encode("utf-8")
            self.send_response(200)
            self._send_cors_headers()
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", len(data))
            self.end_headers()
            self.wfile.write(data)
        except FileNotFoundError:
            self.send_response(500)
            self._send_cors_headers()
            self.end_headers()
            self.wfile.write(b"pomodoro.html not found")

    def _send_cors_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def log_message(self, format, *args):
        pass


def find_free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def start_backend(port):
    server = http.server.HTTPServer(("127.0.0.1", port), BackendHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


def main():
    edge_path = find_edge_path()
    if not edge_path:
        print(
            "Microsoft Edge not found. Install Edge or set your browser path.\n"
            "Falling back to default browser."
        )
        url = f"file:///{urllib.parse.quote(HTML_PATH.replace(chr(92), '/'))}"
        subprocess.Popen(["start", url], shell=True)
        return

    port = find_free_port()
    server = start_backend(port)

    url = f"http://127.0.0.1:{port}/"
    proc = subprocess.Popen(
        [edge_path, f"--app={url}", "--window-size=440,680"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    try:
        hwnd = find_browser_window(proc.pid)
        if hwnd:
            BackendHandler.hwnd_ref = hwnd
            user32.SetWindowTextW(hwnd, WINDOW_TITLE)
            print("Pomodoro timer running. Close the window or press Ctrl+C to exit.")
        else:
            print("Pomodoro timer launched (could not find window for always-on-top).")

        proc.wait()
    except KeyboardInterrupt:
        print("\nShutting down...")
    finally:
        server.shutdown()


if __name__ == "__main__":
    main()
