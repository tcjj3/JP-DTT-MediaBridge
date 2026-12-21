from __future__ import annotations

import argparse
from dataclasses import replace
import hashlib
import logging
from urllib.parse import urlsplit, urlunsplit

import uvicorn

import app.config as config


class QuietPlaybackAccessFilter(logging.Filter):
    """Keep failures visible while hiding successful fragment/debug polling."""

    def filter(self, record: logging.LogRecord) -> bool:
        if config.settings.verbose_access_log:
            return True

        args = record.args if isinstance(record.args, tuple) else ()
        if len(args) >= 5:
            request_path = str(args[2])
            try:
                status_code = int(args[4])
            except (TypeError, ValueError):
                status_code = 0
        else:
            message = record.getMessage()
            request_path = message
            status_code = 200 if " 200" in message else 0

        if status_code != 200:
            return True

        noisy_paths = (
            "/api/v1/playback/sessions/",
            "/api/v1/debug/playback-sessions",
            "/api/v1/language/sessions/",
        )
        return not any(path in request_path for path in noisy_paths)


def install_access_log_filter() -> None:
    logging.getLogger("uvicorn.access").addFilter(
        QuietPlaybackAccessFilter()
    )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="JP-DTT WebBridge")
    parser.add_argument(
        "--host",
        default=None,
        help="WebBridge listen address; overrides JP_DTT_HOST",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=None,
        help="WebBridge listen port; overrides JP_DTT_PORT",
    )
    parser.add_argument(
        "--compute-host",
        default=None,
        help=(
            "GPU Worker address used by HttpComputeBridgeClient; overrides the "
            "host part of JP_DTT_COMPUTE_URL"
        ),
    )
    parser.add_argument(
        "--compute-port",
        type=int,
        default=None,
        help=(
            "GPU Worker port used by HttpComputeBridgeClient; overrides the "
            "port part of JP_DTT_COMPUTE_URL"
        ),
    )
    parser.add_argument(
        "--compute-url",
        default=None,
        help=(
            "complete GPU Worker URL, for example http://192.168.19.1:5233; "
            "--compute-host/--compute-port may further override it"
        ),
    )
    parser.add_argument(
        "--compute-token",
        default=None,
        help="GPU Worker request token; overrides JP_DTT_COMPUTE_TOKEN",
    )
    parser.add_argument(
        "--compute-client-id",
        default=None,
        help="stable client ID; overrides JP_DTT_COMPUTE_CLIENT_ID",
    )
    return parser.parse_args(argv)


def _validate_port(name: str, value: int | None) -> int | None:
    if value is None:
        return None
    if not 1 <= int(value) <= 65535:
        raise SystemExit(f"{name} must be between 1 and 65535")
    return int(value)


def _compose_compute_url(
    base_url: str,
    *,
    host_override: str | None,
    port_override: int | None,
) -> str:
    candidate = str(base_url).strip()
    if not candidate:
        raise SystemExit("--compute-url must not be empty")
    if "://" not in candidate:
        candidate = "http://" + candidate
    parts = urlsplit(candidate)
    scheme = parts.scheme or "http"
    host = str(host_override).strip() if host_override is not None else parts.hostname
    if not host:
        raise SystemExit("GPU Worker host is missing")
    port = port_override if port_override is not None else parts.port
    if port is None:
        port = 5233
    _validate_port("--compute-port", port)
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    netloc = f"{host}:{port}"
    return urlunsplit((scheme, netloc, "", "", "")).rstrip("/")


def apply_runtime_overrides(args: argparse.Namespace) -> config.Settings:
    current = config.settings
    updates: dict[str, object] = {}

    if args.host is not None:
        host = str(args.host).strip()
        if not host:
            raise SystemExit("--host must not be empty")
        updates["host"] = host
    port = _validate_port("--port", args.port)
    if port is not None:
        updates["port"] = port

    if (
        args.compute_url is not None
        or args.compute_host is not None
        or args.compute_port is not None
    ):
        compute_port = _validate_port("--compute-port", args.compute_port)
        updates["compute_url"] = _compose_compute_url(
            args.compute_url or current.compute_url,
            host_override=args.compute_host,
            port_override=compute_port,
        )
    if args.compute_token is not None:
        try:
            updates["compute_token"] = config.normalize_compute_token(args.compute_token)
        except ValueError as exc:
            raise SystemExit(str(exc)) from exc
    if args.compute_client_id is not None:
        client_id = str(args.compute_client_id).strip()
        if not client_id:
            raise SystemExit("--compute-client-id must not be empty")
        updates["compute_client_id"] = client_id

    if updates:
        current = replace(current, **updates)
        config.settings = current
    return current


def main(argv: list[str] | None = None) -> None:
    runtime = apply_runtime_overrides(parse_args(argv))
    install_access_log_filter()
    token_fp = hashlib.sha256(runtime.compute_token.encode("ascii")).hexdigest()[:12]
    print(
        f"[JP-DTT] WebBridge listening on {runtime.host}:{runtime.port} | "
        f"compute={runtime.compute_url} | token_sha256={token_fp}"
    )
    uvicorn.run(
        "app.main:app",
        host=runtime.host,
        port=runtime.port,
        reload=False,
    )


if __name__ == "__main__":
    main()
