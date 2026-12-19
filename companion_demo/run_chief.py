"""One-command launcher for the Chief of Staff developer console.

    python run_chief.py                      # config/chief.json (remote MiniCPM + remote embedding)
    python run_chief.py --config config/chief.mock.json   # zero-key local mock mode
    python run_chief.py --port 8770 --no-browser
"""
from __future__ import annotations

import argparse
import sys
import threading
import time
import webbrowser

from companion.agent import CompanionService
from companion.chief import ChiefService
from companion.config import DEFAULT_CONFIG, PROJECT_ROOT, load_config
from companion.demo_agent import DemoResearchAgent
from companion.server import create_server


def parse_args():
    parser = argparse.ArgumentParser(description="幕僚 · Chief of Staff 开发者控制台")
    parser.add_argument("--config", default="config/chief.json", help="配置文件路径（默认 config/chief.json）")
    parser.add_argument("--mock", action="store_true", help="等价于 --config config/chief.mock.json（无 Key 本地演示）")
    parser.add_argument("--host", default=None, help="监听地址（默认读取配置）")
    parser.add_argument("--port", type=int, default=None, help="监听端口（默认读取配置或 8765）")
    parser.add_argument("--db", default=None, help="SQLite 数据库路径（默认读取配置）")
    parser.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")
    parser.add_argument("--reset", action="store_true", help="启动前清空幕僚演示数据（保留模型/嵌入配置）")
    parser.add_argument("--verbose", action="store_true", help="打印每个 HTTP 请求")
    return parser.parse_args()


def _reset_chief_tables(chief: ChiefService) -> None:
    tables = ["chief_events", "chief_artifacts", "chief_egress_audit", "chief_jobs", "chief_grants",
              "chief_consents", "chief_approvals", "chief_steps", "chief_tasks", "chief_messages",
              "chief_agents", "chief_sessions", "chief_meta"]
    with chief.lock:
        for table in tables:
            chief.conn.execute(f"DELETE FROM {table}")
        chief.conn.commit()
    chief._seed_warning = ""
    chief._seed_chief_memories()
    chief._ensure_main_session()


def main():
    args = parse_args()
    config_path = "config/chief.mock.json" if args.mock else args.config
    try:
        config = load_config(config_path)
    except Exception as exc:  # noqa: BLE001
        print(f"读取配置失败：{exc}", file=sys.stderr)
        return 1
    if args.host:
        config["server"]["host"] = args.host
    if args.port is not None:
        config["server"]["port"] = int(args.port)
    config["server"]["port"] = int(config["server"].get("port", DEFAULT_CONFIG["server"]["port"]))

    try:
        legacy = CompanionService(config, db_path=args.db, seed=False, create_fresh_session=False)
        chief = ChiefService(config, legacy.store, legacy.memory, db_path=legacy.store.db_path)
    except Exception as exc:  # noqa: BLE001
        print(f"初始化幕僚后端失败：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    if args.reset:
        _reset_chief_tables(chief)

    host = config["server"].get("host", "127.0.0.1")
    port = int(config["server"].get("port", 8765))
    if config["model"]["provider"] == "hackson":
        from companion.call_asr import prewarm
        threading.Thread(target=prewarm, name="call-asr", daemon=True).start()
    demo_agent = DemoResearchAgent()
    try:
        httpd = create_server(legacy, host=host, port=port, verbose=args.verbose, chief=chief, demo_agent=demo_agent,
                              cors_origins=config["server"].get("cors_origins"))
    except OSError as exc:
        chief.close()
        legacy.close()
        print(f"无法监听 {host}:{port}：{exc}\n可以换一个端口：python run_chief.py --port 8770", file=sys.stderr)
        return 1

    actual_port = httpd.server_address[1]
    display_host = "127.0.0.1" if host in {"0.0.0.0", "::"} else host
    url = f"http://{display_host}:{actual_port}/chief"
    status = chief.system_status()
    realtime = status["model"]["realtime"]
    embedding = status["embedding"]
    print("=" * 72)
    print("  幕僚 · Chief of Staff 开发者控制台  v0.3")
    print("=" * 72)
    print(f"  控制台   : {url}")
    print(f"  传统页   : http://{display_host}:{actual_port}/")
    print(f"  主模型   : {status['model']['provider']} · {status['model']['display_name']}")
    if realtime.get("api_key_required") is False:
        print(f"            adapter={realtime['adapter']} endpoint={realtime['endpoint']}")
    elif status["model"]["provider"] != "mock":
        print(f"            adapter={realtime.get('adapter')} model={realtime.get('model')} "
              f"api_key={'已配置(' + str(realtime.get('api_key_source')) + ')' if realtime.get('api_key_configured') else '未配置'}")
    key_status = "无需" if not embedding.get("api_key_required", True) else ("已配置" if embedding.get("api_key_configured") else "未配置")
    print(f"  Embedding: {embedding.get('provider')} · {embedding.get('model')} · mode={embedding.get('mode')} "
          f"api_key={key_status}")
    print(f"  人格     : {status['persona']['active_id']}（{status['persona'].get('protocol', 'chief.persona/v1')} · {status['persona']['engine']} 引擎）")
    realtime_info = chief.realtime_capabilities()
    print(f"  实时双工 : modes={','.join(realtime_info['modes'])} transport={realtime_info['transport']} "
          f"(audio≤{realtime_info['api_limits']['audio']}s / video≤{realtime_info['api_limits']['video']}s)")
    for warning in status.get("warnings") or []:
        print(f"  ! 提示   : {warning}")
    print("  按 Ctrl+C 结束服务")
    print("=" * 72, flush=True)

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
        except Exception:  # noqa: BLE001
            pass
        try:
            chief.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            legacy.close()
        except Exception:  # noqa: BLE001
            pass
        print("已关闭。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
