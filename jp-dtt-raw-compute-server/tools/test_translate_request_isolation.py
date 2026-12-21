from raw_compute_client import base_parser, request_json

def submit(args, cue_id: str, text: str) -> dict:
    return request_json(
        f"{args.url.rstrip('/')}/v1/translate", token=args.token, method="POST",
        payload={
            "client_id": args.client_id,
            "session_id": args.session_id or "translation-isolation-session",
            "cue_id": cue_id,
            "revision": 1,
            "source_language": "ja",
            "target_language": "zh-Hans",
            "language_mode": "single",
            "text": text,
            "station_name": "sample-media",
        }, timeout=150,
    )

def main() -> None:
    args = base_parser("Verify sequential HTTP requests remain isolated in the existing 14B translator").parse_args()
    first = submit(args, "isolation-cue-one", "東京都ではきょう気温が上昇しました。")
    second = submit(args, "isolation-cue-two", "国会では新しい法案の審議が始まりました。")
    print("first:", first)
    print("second:", second)
    first_text = str((first.get("translation") or {}).get("text") or "")
    second_text = str((second.get("translation") or {}).get("text") or "")
    forbidden = ("BEGIN=", "END=", "JP_DTT_BEGIN", "JP_DTT_END", "exceeds the available context size")
    if first.get("cue_id") != "isolation-cue-one" or second.get("cue_id") != "isolation-cue-two":
        raise SystemExit("cue identity mismatch")
    if not first_text or not second_text or any(x.lower() in (first_text + second_text).lower() for x in forbidden):
        raise SystemExit("translation framing/error residue detected")

if __name__ == "__main__":
    main()
