from raw_compute_client import base_parser, request_json

def main() -> None:
    args = base_parser("Test JP-DTT GPU Worker Raw HTTP health and status").parse_args()
    health = request_json(f"{args.url.rstrip('/')}/health", token=args.token)
    status = request_json(f"{args.url.rstrip('/')}/v1/status", token=args.token)
    print("health:", health)
    print("status:", status)
    if health.get("status") != "ok" or not status.get("service"):
        raise SystemExit("Worker did not return the expected status")

if __name__ == "__main__":
    main()
