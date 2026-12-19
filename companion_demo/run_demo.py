"""One-command launcher for the developer console.

    python run_demo.py
    python run_demo.py --no-browser
    python run_demo.py --config config/local.example.json
    python run_demo.py --port 8770 --reset
"""
from __future__ import annotations

import argparse
import sys
import threading
import time
import webbrowser

from companion.agent import CompanionService
from companion.config import DEFAULT_CONFIG, PROJECT_ROOT, load_config
from companion.server import create_server


def parse_args():
    parser = argparse.ArgumentParser(description="智能体开发控制台 · 可观察 Demo")
    parser.add_argument("--config", default="config/demo.json", help="配置文件路径")
    parser.add_argument("--host", default=None, help="监听地址（默认读取配置）")
    parser.add_argument("--port", type=int, default=None, help="监听端口（默认读取配置或 8765）")
    parser.add_argument("--db", default=None, help="SQLite 数据库路径（默认读取配置）")
    parser.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")
    parser.add_argument("--reset", action="store_true", help="启动前重置演示数据（保留空工作记忆并重导种子）")
    parser.add_argument("--verbose", action="store_true", help="打印每个 HTTP 请求")
    return parser.parse_args()


def main():
    args = parse_args()
    try:
        config = load_config(args.config)
    except Exception as exc:  # noqa: BLE001
        print(f"读取配置失败：{exc}", file=sys.stderr)
        return 1
    if args.host:
        config["server"]["host"] = args.host
    if args.port is not None:
        config["server"]["port"] = int(args.port)
    if args.port is None:
        config["server"]["port"] = int(config["server"].get("port", DEFAULT_CONFIG["server"]["port"]))

    try:
        service = CompanionService(config, db_path=args.db, seed=True, create_fresh_session=True)
    except Exception as exc:  # noqa: BLE001
        print(f"初始化后端失败：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1

    if args.reset:
        service.reset_demo()

    host = config["server"].get("host", "127.0.0.1")
    port = int(config["server"].get("port", 8765))
    try:
        httpd = create_server(service, host=host, port=port, verbose=args.verbose)
    except OSError as exc:
        service.close()
        print(f"无法监听 {host}:{port}：{exc}\n可以换一个端口：python run_demo.py --port 8770", file=sys.stderr)
        return 1

    actual_port = httpd.server_address[1]
    display_host = "127.0.0.1" if host in {"0.0.0.0", "::"} else host
    url = f"http://{display_host}:{actual_port}"
    provider = config["model"].get("provider", "mock")
    model_label = config["model"].get("display_name", provider)
    mode_warning = "（未加载真实 CPM-o 权重，本地规则模拟流式输出）" if provider == "mock" else "（请求本地 OpenAI 兼容端点）"
    memory_provider = config.get("memory", {}).get("embedding", {}).get("provider", "hash")
    extraction_provider = config.get("memory", {}).get("extraction", {}).get("provider", "reuse_offline")

    print("=" * 68)
    print("  智能体开发控制台 · 可观察 Demo")
    print("=" * 68)
    print(f"  控制台   : {url}")
    print(f"  主模型   : {provider} · {model_label} {mode_warning}")
    print(f"  记忆模型 : embedding={memory_provider}, extraction={extraction_provider}")
    try:
        shown_db = service.store.db_path.resolve().relative_to(PROJECT_ROOT).as_posix()
    except ValueError:
        shown_db = service.store.db_path.name
    print(f"  数据库   : {shown_db}")
    print(f"  当前会话 : {service.session_id}")
    print("  按 Ctrl+C 结束服务")
    print("=" * 68, flush=True)

    server_thread = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.25}, daemon=True)
    server_thread.start()

    open_browser = bool(config["server"].get("open_browser", True)) and not args.no_browser
    if open_browser:
        timer = threading.Timer(0.75, lambda: webbrowser.open(url))
        timer.daemon = True
        timer.start()

    try:
        while server_thread.is_alive():
            time.sleep(0.4)
    except KeyboardInterrupt:
        print("\n收到 Ctrl+C，正在关闭…")
    finally:
        httpd.stop_event.set()
        try:
            httpd.shutdown()
            httpd.server_close()
        except Exception:
            pass
        try:
            service.close()
        except Exception:
            pass
        print("已关闭。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
