from pathlib import Path
from raw_compute_client import base_parser, identity, pcm_from_file, request_json

def main() -> None:
    parser = base_parser("Send direct binary s16le PCM to /v1/asr")
    parser.add_argument("--pcm", type=Path, help="raw mono 16 kHz s16le PCM; default is one second silence")
    parser.add_argument("--revision", type=int, default=1)
    parser.add_argument("--stability", choices=("partial", "final"), default="final")
    args = parser.parse_args()
    client_id, session_id, cue_id = identity(args.client_id, args.session_id, args.cue_id)
    pcm = pcm_from_file(args.pcm)
    response = request_json(
        f"{args.url.rstrip('/')}/v1/asr", token=args.token, method="POST", body=pcm,
        headers={
            "Content-Type": "application/octet-stream",
            "X-Client-Id": client_id,
            "X-Session-Id": session_id,
            "X-Cue-Id": cue_id,
            "X-Revision": str(args.revision),
            "X-Stability": args.stability,
            "X-Audio-Format": "s16le",
            "X-Sample-Rate": "16000",
            "X-Channels": "1",
            "X-Duration-Ms": str(round(len(pcm) / 2 / 16000 * 1000)),
        }, timeout=60,
    )
    print(response)
    expected = (client_id, session_id, cue_id, args.revision, args.stability)
    actual = tuple(response.get(k) for k in ("client_id", "session_id", "cue_id", "revision", "stability"))
    if actual != expected:
        raise SystemExit(f"identity mismatch: {actual!r} != {expected!r}")

if __name__ == "__main__":
    main()
