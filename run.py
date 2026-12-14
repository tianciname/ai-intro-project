import argparse
import socket
import threading
import time
import webbrowser

import uvicorn


def open_when_ready(port):
    for _ in range(80):
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                webbrowser.open(f"http://127.0.0.1:{port}/")
                return
        except OSError:
            time.sleep(0.2)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="听讼 · 本机工作台")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--open", action="store_true", help="启动后打开系统默认浏览器")
    args = parser.parse_args()
    if args.open:
        threading.Thread(target=open_when_ready, args=(args.port,), daemon=True).start()
    uvicorn.run("court.server:app", host="127.0.0.1", port=args.port, access_log=False)
