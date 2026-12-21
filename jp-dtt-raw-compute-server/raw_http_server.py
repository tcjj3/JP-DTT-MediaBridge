from __future__ import annotations

from dataclasses import dataclass
import hashlib
import hmac
import ipaddress
import json
import socket
import threading
import time
from urllib.parse import urlsplit
from typing import Any

from compute_api import ComputeApi, ComputeApiError


MAX_HEADER_BYTES = 64 * 1024
MAX_BODY_BYTES = 32 * 1024 * 1024
SOCKET_READ_TIMEOUT_SECONDS = 30.0
LISTEN_BACKLOG = 64
PER_CLIENT_CONCURRENCY = 4


@dataclass
class HttpRequest:
    method: str
    path: str
    headers: dict[str, str]
    body: bytes


class ClientLimiter:
    def __init__(self, limit: int = PER_CLIENT_CONCURRENCY) -> None:
        self.limit = max(1, limit)
        self.lock = threading.Lock()
        self.active: dict[str, int] = {}

    def acquire(self, client_key: str, *, high_priority: bool = False) -> bool:
        with self.lock:
            count = self.active.get(client_key, 0)
            # Leave one connection slot for final ASR. Partial ASR and translation
            # cannot consume the entire per-client allowance.
            effective_limit = self.limit if high_priority else max(1, self.limit - 1)
            if count >= effective_limit:
                return False
            self.active[client_key] = count + 1
            return True

    def release(self, client_key: str) -> None:
        with self.lock:
            count = self.active.get(client_key, 0)
            if count <= 1:
                self.active.pop(client_key, None)
            else:
                self.active[client_key] = count - 1

    def snapshot(self) -> dict[str, int]:
        with self.lock:
            return dict(self.active)


def http_response(
    body: bytes,
    *,
    status: str = "200 OK",
    content_type: str = "application/json; charset=utf-8",
) -> bytes:
    headers = (
        f"HTTP/1.1 {status}\r\n"
        f"Content-Type: {content_type}\r\n"
        f"Content-Length: {len(body)}\r\n"
        "Connection: close\r\n"
        "Cache-Control: no-store\r\n"
        "\r\n"
    ).encode("ascii")
    return headers + body


def json_response(payload: Any, *, status: str = "200 OK") -> bytes:
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode(
        "utf-8"
    )
    return http_response(body, status=status)


def error_response(error: ComputeApiError) -> bytes:
    return json_response(
        {"error": error.message, "code": error.code}, status=error.status
    )


class RawHttpServer:
    """Minimal HTTP/1.1 server; no framework and no general proxy behavior."""

    def __init__(self, *, settings: Any, api: ComputeApi) -> None:
        self.settings = settings
        self.api = api
        self.host = str(settings.compute_bind_host)
        self.port = int(settings.compute_port)
        self.token = str(settings.compute_token or "")
        self.allowed_clients = tuple(
            str(item).strip()
            for item in settings.allowed_clients
            if str(item).strip()
        )
        self.allow_any_client = "*" in self.allowed_clients
        self.allowed_networks = []
        for item in self.allowed_clients:
            if item == "*":
                continue
            try:
                self.allowed_networks.append(ipaddress.ip_network(item, strict=False))
            except ValueError as exc:
                raise RuntimeError(
                    f"invalid JP_DTT_ALLOWED_CLIENTS entry: {item!r}; "
                    "use an IP, CIDR, or '*'"
                ) from exc
        if not self.token:
            raise RuntimeError("JP_DTT_COMPUTE_TOKEN must be configured")
        try:
            self.token.encode("ascii")
        except UnicodeEncodeError as exc:
            raise RuntimeError(
                "JP_DTT_COMPUTE_TOKEN/--token must contain ASCII characters"
            ) from exc
        if not self.allowed_clients:
            raise RuntimeError(
                "JP_DTT_ALLOWED_CLIENTS must contain an IP/CIDR, or '*' for "
                "token-only source filtering"
            )
        self.stop_event = threading.Event()
        self.server_socket: socket.socket | None = None
        self.bound_host = self.host
        self.bound_port = self.port
        self.limiter = ClientLimiter()

    def _recv_request(self, conn: socket.socket, remote_ip: str) -> HttpRequest:
        data = bytearray()
        while b"\r\n\r\n" not in data:
            chunk = conn.recv(4096)
            if not chunk:
                break
            data.extend(chunk)
            if len(data) > MAX_HEADER_BYTES:
                raise ComputeApiError(
                    "431 Request Header Fields Too Large",
                    "request headers are too large",
                    "headers_too_large",
                )
        if not data:
            raise ComputeApiError("400 Bad Request", "empty request", "bad_request")
        header_part, separator, rest = bytes(data).partition(b"\r\n\r\n")
        if not separator:
            raise ComputeApiError(
                "400 Bad Request", "incomplete HTTP headers", "bad_request"
            )
        try:
            header_text = header_part.decode("iso-8859-1")
        except UnicodeDecodeError as exc:
            raise ComputeApiError(
                "400 Bad Request", "invalid HTTP headers", "bad_request"
            ) from exc
        lines = header_text.split("\r\n")
        request_line = lines[0].split(" ")
        if len(request_line) != 3:
            raise ComputeApiError(
                "400 Bad Request", "invalid request line", "bad_request"
            )
        method = request_line[0].upper()
        if method not in {"GET", "POST"}:
            raise ComputeApiError(
                "405 Method Not Allowed", "method not allowed", "method_not_allowed"
            )
        path = urlsplit(request_line[1]).path
        headers: dict[str, str] = {}
        for line in lines[1:]:
            if not line:
                continue
            if ":" not in line:
                raise ComputeApiError(
                    "400 Bad Request", "invalid HTTP header", "bad_request"
                )
            name, value = line.split(":", 1)
            headers[name.strip().lower()] = value.strip()

        if headers.get("transfer-encoding"):
            raise ComputeApiError(
                "400 Bad Request",
                "Transfer-Encoding is not supported; use Content-Length",
                "bad_request",
            )
        try:
            content_length = int(headers.get("content-length", "0") or "0")
        except ValueError as exc:
            raise ComputeApiError(
                "400 Bad Request", "invalid Content-Length", "bad_request"
            ) from exc
        if content_length < 0:
            raise ComputeApiError(
                "400 Bad Request", "invalid Content-Length", "bad_request"
            )
        if content_length > MAX_BODY_BYTES:
            raise ComputeApiError(
                "413 Payload Too Large",
                f"request body exceeds {MAX_BODY_BYTES} bytes",
                "body_too_large",
            )
        if method == "POST" and "content-length" not in headers:
            raise ComputeApiError(
                "411 Length Required", "Content-Length is required", "length_required"
            )

        # Reject unauthorized sources/tokens before receiving a potentially large body.
        self._authorize(remote_ip, headers)

        body = bytearray(rest)
        while len(body) < content_length:
            chunk = conn.recv(min(65536, content_length - len(body)))
            if not chunk:
                raise ComputeApiError(
                    "400 Bad Request", "incomplete HTTP body", "bad_request"
                )
            body.extend(chunk)
        if len(body) > content_length:
            del body[content_length:]
        return HttpRequest(method, path, headers, bytes(body))

    def _source_allowed(self, remote_ip: str) -> bool:
        if self.allow_any_client:
            return True
        try:
            address = ipaddress.ip_address(remote_ip)
        except ValueError:
            return False
        return any(address in network for network in self.allowed_networks)

    def _authorize(self, remote_ip: str, headers: dict[str, str]) -> None:
        if not self._source_allowed(remote_ip):
            raise ComputeApiError(
                "403 Forbidden", "source IP is not allowed", "source_not_allowed"
            )
        supplied = str(headers.get("x-jp-dtt-token") or "")
        if not hmac.compare_digest(supplied, self.token):
            raise ComputeApiError(
                "401 Unauthorized", "invalid JP-DTT token", "invalid_token"
            )

    def _client_key(self, remote_ip: str, request: HttpRequest) -> str:
        client_id = str(request.headers.get("x-client-id") or "").strip()
        if not client_id and request.headers.get("content-type", "").startswith(
            "application/json"
        ):
            try:
                value = json.loads(request.body.decode("utf-8"))
                if isinstance(value, dict):
                    client_id = str(value.get("client_id") or "").strip()
            except Exception:
                pass
        return f"{remote_ip}|{client_id or '-'}"

    def _handle_connection(self, conn: socket.socket, address: tuple) -> None:
        remote_ip = str(address[0])
        response = b""
        client_key: str | None = None
        try:
            conn.settimeout(SOCKET_READ_TIMEOUT_SECONDS)
            request = self._recv_request(conn, remote_ip)
            client_key = self._client_key(remote_ip, request)
            high_priority = (
                request.path in {"/v1/asr", "/v1/asr-translate"}
                and request.headers.get("x-stability", "").lower() == "final"
            )
            if not self.limiter.acquire(client_key, high_priority=high_priority):
                raise ComputeApiError(
                    "429 Too Many Requests",
                    "per-client concurrency limit reached",
                    "client_concurrency_limit",
                )
            payload = self.api.handle(
                method=request.method,
                path=request.path,
                headers=request.headers,
                body=request.body,
                remote_ip=remote_ip,
            )
            response = json_response(payload)
        except ComputeApiError as exc:
            response = error_response(exc)
        except socket.timeout:
            response = error_response(
                ComputeApiError(
                    "408 Request Timeout", "socket read timed out", "socket_timeout"
                )
            )
        except Exception as exc:
            response = error_response(
                ComputeApiError(
                    "500 Internal Server Error",
                    f"{type(exc).__name__}: {exc}",
                    "internal_error",
                )
            )
        finally:
            if client_key is not None:
                self.limiter.release(client_key)
            try:
                # Normal responses are assembled completely and sent once.
                conn.sendall(response)
            except Exception:
                pass
            try:
                conn.shutdown(socket.SHUT_RDWR)
            except Exception:
                pass
            conn.close()

    def serve_forever(self) -> None:
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.server_socket = server
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind((self.host, self.port))
        self.bound_host, self.bound_port = server.getsockname()[:2]
        server.listen(LISTEN_BACKLOG)
        server.settimeout(1.0)
        token_fp = hashlib.sha256(self.token.encode("utf-8")).hexdigest()[:12]
        print(
            f"[worker] Raw HTTP listening on {self.bound_host}:{self.bound_port} "
            f"allowed={sorted(self.allowed_clients)} token_sha256={token_fp}"
        )
        try:
            while not self.stop_event.is_set():
                try:
                    conn, address = server.accept()
                except socket.timeout:
                    continue
                except OSError:
                    if self.stop_event.is_set():
                        break
                    raise
                thread = threading.Thread(
                    target=self._handle_connection,
                    args=(conn, address),
                    daemon=True,
                )
                thread.start()
        finally:
            try:
                server.close()
            except Exception:
                pass

    def stop(self) -> None:
        self.stop_event.set()
        if self.server_socket is not None:
            try:
                self.server_socket.close()
            except Exception:
                pass
