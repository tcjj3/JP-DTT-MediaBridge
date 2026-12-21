from __future__ import annotations

import argparse
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--root",
        default="models",
        help="Model root directory (default: ./models)",
    )
    parser.add_argument(
        "--skip-whisper",
        action="store_true",
        help="Do not pre-download faster-whisper large-v3-turbo",
    )
    parser.add_argument(
        "--skip-nllb",
        action="store_true",
        help="Do not download NLLB-200 distilled 1.3B",
    )
    args = parser.parse_args()

    root = Path(args.root).resolve()
    root.mkdir(parents=True, exist_ok=True)

    if not args.skip_whisper:
        from faster_whisper import WhisperModel

        whisper_root = root / "whisper"
        whisper_root.mkdir(parents=True, exist_ok=True)
        print("Preparing faster-whisper large-v3-turbo...")
        model = WhisperModel(
            "large-v3-turbo",
            device="cpu",
            compute_type="int8",
            download_root=str(whisper_root),
        )
        del model
        print(f"Whisper ready under: {whisper_root}")

    if not args.skip_nllb:
        from huggingface_hub import snapshot_download

        nllb_root = root / "nllb-200-distilled-1.3B"
        print("Downloading NLLB-200 distilled 1.3B...")
        snapshot_download(
            repo_id="facebook/nllb-200-distilled-1.3B",
            local_dir=str(nllb_root),
        )
        print(f"NLLB ready under: {nllb_root}")

    print("Done.")


if __name__ == "__main__":
    main()
