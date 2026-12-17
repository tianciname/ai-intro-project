import argparse
import os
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


def local_ipv4_addresses():
    try:
        addresses = {info[4][0] for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)}
    except OSError:
        return []
    return sorted(ip for ip in addresses if not ip.startswith("127.") and not ip.startswith("169.254."))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="听讼 · 工作台")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--host", default=os.getenv("COURT_HOST", "127.0.0.1"))
    parser.add_argument("--lan", action="store_true", help="允许同一局域网的其他设备通过本机 IP 访问")
    parser.add_argument("--tunnel", action="store_true", help="允许常见内网穿透域名（localhost.run / Cloudflare Tunnel）访问")
    parser.add_argument("--open", action="store_true", help="启动后打开系统默认浏览器")
    args = parser.parse_args()
    host = "0.0.0.0" if args.lan else args.host
    if (args.lan or args.tunnel) and not os.getenv("COURT_ALLOWED_HOSTS"):
        allowed = ["127.0.0.1", "localhost", "[::1]", socket.gethostname(), *local_ipv4_addresses()]
        if args.tunnel:
            allowed += ["*.lhr.life", "*.localhost.run", "*.trycloudflare.com",
                        "*.pinggy.net", "*.pinggy-free.link", "*.pinggy.link",
                        "*.tunnelmole.net"]
        os.environ["COURT_ALLOWED_HOSTS"] = ",".join(dict.fromkeys(item for item in allowed if item))
    if args.lan:
        addresses = local_ipv4_addresses()
        print(f"本机访问：http://127.0.0.1:{args.port}/", flush=True)
        for address in addresses:
            print(f"局域网访问：http://{address}:{args.port}/", flush=True)
        print("请确认 Windows 防火墙允许该端口入站，且对方与本机在同一局域网。", flush=True)
    if args.open:
        threading.Thread(target=open_when_ready, args=(args.port,), daemon=True).start()
    uvicorn.run("court.server:app", host=host, port=args.port, access_log=False)