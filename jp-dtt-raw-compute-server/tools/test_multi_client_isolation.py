from concurrent.futures import ThreadPoolExecutor
from raw_compute_client import base_parser, request_json

def submit(args, index: int):
    expected = (f"client-{index}", f"session-{index}", f"cue-{index}", index)
    response = request_json(
        f"{args.url.rstrip('/')}/v1/translate", token=args.token, method="POST",
        payload={
            "client_id": expected[0], "session_id": expected[1], "cue_id": expected[2], "revision": expected[3],
            "source_language": "ja", "target_language": "zh-Hans", "language_mode": "single",
            "text": f"これはクライアント{index}専用の字幕です。",
        }, timeout=180,
    )
    return response, expected

def main() -> None:
    parser = base_parser("Verify multi-client identity isolation")
    parser.add_argument("--clients", type=int, default=3)
    args = parser.parse_args()
    with ThreadPoolExecutor(max_workers=args.clients) as pool:
        results = list(pool.map(lambda i: submit(args, i), range(args.clients)))
    for response, expected in results:
        actual = tuple(response.get(k) for k in ("client_id", "session_id", "cue_id", "revision"))
        print(actual, response.get("translation"))
        if actual != expected:
            raise SystemExit(f"cross-client identity mismatch: {actual!r} != {expected!r}")

if __name__ == "__main__":
    main()
