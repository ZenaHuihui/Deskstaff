"""Command line entry for Deskstaff.

    python -m companion --config config/chief.n1x.json --no-browser
    python -m companion --mock

Runs the FastAPI access layer (companion.api) with Uvicorn. When the optional
web dependencies are missing, or when --legacy-server is passed, the legacy
standard-library server is used instead so the project still runs anywhere.
"""
from __future__ import annotations

import argparse
import sys
import threading
import webbrowser


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Deskstaff · 幕僚后端（FastAPI 接入层）")
    parser.add_argument("--config", default="config/chief.json", help="配置文件路径（默认 config/chief.json）")
    parser.add_argument("--mock", action="store_true", help="等价于 --config config/chief.mock.json")
    parser.add_argument("--host", default=None, help="监听地址（默认读取配置）")
    parser.add_argument("--port", type=int, default=None, help="监听端口（默认读取配置）")
    parser.add_argument("--db", default=None, help="SQLite 数据库路径（默认读取配置）")
    parser.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")
    parser.add_argument("--reset", action="store_true", help="启动前清空幕僚演示数据（保留模型/嵌入配置）")
    parser.add_argument("--verbose", action="store_true", help="打印每个 HTTP 请求")
    parser.add_argument("--legacy-server", action="store_true", help="使用旧版标准库 HTTP 服务（兼容兜底）")
    return parser


def _print_banner(status: dict, chief, url: str, port: int, display_host: str) -> None:
    realtime = status["model"]["realtime"]
    embedding = status["embedding"]
    print("=" * 72)
    print("  Deskstaff · 幕僚后端（FastAPI 接入层）")
    print("=" * 72)
    print(f"  控制台   : {url}")
    print(f"  传统页   : http://{display_host}:{port}/")
    print(f"  OpenAPI  : http://{display_host}:{port}/docs")
    print(f"  主模型   : {status['model']['provider']} · {status['model']['display_name']}")
    if realtime.get("api_key_required") is False:
        print(f"            adapter={realtime['adapter']} endpoint={realtime['endpoint']}")
    elif status["model"]["provider"] != "mock":
        print(f"            adapter={realtime.get('adapter')} model={realtime.get('model')} "
              f"api_key={'已配置(' + str(realtime.get('api_key_source')) + ')' if realtime.get('api_key_configured') else '未配置'}")
    key_status = "无需" if not embedding.get("api_key_required", True) else (
        "已配置" if embedding.get("api_key_configured") else "未配置")
    print(f"  Embedding: {embedding.get('provider')} · {embedding.get('model')} · mode={embedding.get('mode')} "
          f"api_key={key_status}")
    print(f"  人格     : {status['persona']['active_id']}（{status['persona'].get('protocol', 'chief.persona/v1')} · "
          f"{status['persona']['engine']} 引擎）")
    realtime_info = chief.realtime_capabilities()
    print(f"  实时双工 : modes={','.join(realtime_info['modes'])} transport={realtime_info['transport']} "
          f"(audio≤{realtime_info['api_limits']['audio']}s / video≤{realtime_info['api_limits']['video']}s)")
    for warning in status.get("warnings") or []:
        print(f"  ! 提示   : {warning}")
    print("  按 Ctrl+C 结束服务")
    print("=" * 72, flush=True)


def main(argv=None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    args = _build_parser().parse_args(raw_argv)
    if args.legacy_server:
        from . import legacy_launcher

        return legacy_launcher.main([item for item in raw_argv if item != "--legacy-server"])

    try:
        import uvicorn

        from .api.app import create_app
        from .config import DEFAULT_CONFIG, load_config
    except ImportError as exc:
        print(f"FastAPI 依赖未安装（{type(exc).__name__}: {exc}），回退到旧版标准库服务。\n"
              f"安装依赖：python -m pip install -r requirements.lock.txt", file=sys.stderr)
        from . import legacy_launcher

        return legacy_launcher.main(raw_argv)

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
    host = str(config["server"].get("host", "127.0.0.1"))
    port = int(config["server"].get("port", 8765))
    display_host = "127.0.0.1" if host in {"0.0.0.0", "::"} else host
    url = f"http://{display_host}:{port}/chief"

    try:
        app = create_app(config, db_path=args.db, reset=args.reset, port=port, verbose=args.verbose)
    except Exception as exc:  # noqa: BLE001
        print(f"初始化 FastAPI 后端失败：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1

    services = app.state.services
    try:
        _print_banner(services.chief.system_status(), services.chief, url, port, display_host)
        uvicorn_config = uvicorn.Config(
            app, host=host, port=port, log_level="warning", access_log=False,
            timeout_graceful_shutdown=2,
        )
        server = uvicorn.Server(uvicorn_config)
        if bool(config["server"].get("open_browser", True)) and not args.no_browser:
            timer = threading.Timer(0.75, lambda: webbrowser.open(url))
            timer.daemon = True
            timer.start()
        try:
            server.run()
        except KeyboardInterrupt:
            pass
        except SystemExit as exc:
            code = exc.code
            if isinstance(code, int) and code != 0:
                return code
            return 0
        return 0
    finally:
        services.close()
