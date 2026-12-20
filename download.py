"""Download pinned data and weights only. No downloaded scripts are executed."""

import concurrent.futures
import hashlib
import json
import pathlib
import subprocess

root = pathlib.Path(__file__).resolve().parent / "models"
repos = {
    "asr": (
        "mlx-community/Qwen3-ASR-0.6B-4bit",
        "313d850181767edf09f00a9c289becca70e58cd0",
    ),
    "tts": (
        "mlx-community/Qwen3-TTS-12Hz-0.6B-CustomVoice-4bit",
        "08c72cad5e2fd0f41730c8bd1f28149585e46361",
    ),
    "jev": (
        "FunAudioLLM/Qwen-Audio-3.1-Jev-Tiny",
        "646c75843ee9419c4a73fbc31a0c5c92cbe0f60a",
    ),
}


def fetch(job):
    key, repo, rev, entry = job
    name = entry["rfilename"]
    target = root / key / name
    target.resolve().relative_to(root.resolve())
    target.parent.mkdir(exist_ok=True, parents=True)

    def valid(f):
        if not f.is_file() or f.stat().st_size != entry["size"]:
            return False
        if "lfs" not in entry:
            return True
        with f.open("rb") as data:
            return (
                hashlib.file_digest(data, "sha256").hexdigest()
                == entry["lfs"]["sha256"]
            )

    if valid(target):
        return
    part = target.with_suffix(target.suffix + ".part")
    print(key, name, entry["size"], flush=True)
    if not valid(part):
        if part.exists() and part.stat().st_size >= entry["size"]:
            part.unlink()
        subprocess.run(
            [
                "curl",
                "--retry",
                "4",
                "--retry-delay",
                "2",
                "-fsSL",
                "-C",
                "-",
                "-o",
                str(part),
                f"https://huggingface.co/{repo}/resolve/{rev}/{name}",
            ],
            check=True,
        )
    if not valid(part):
        raise ValueError(f"Invalid file {name}")
    part.replace(target)


if __name__ == "__main__":
    with concurrent.futures.ThreadPoolExecutor(7) as pool:
        futures = []
        for key, (repo, rev) in repos.items():
            info = json.loads(
                subprocess.check_output(
                    [
                        "curl",
                        "--retry",
                        "3",
                        "-fsSL",
                        f"https://huggingface.co/api/models/{repo}/revision/{rev}?blobs=true",
                    ]
                )
            )
            for entry in sorted(info["siblings"], key=lambda x: -x["size"]):
                if entry["rfilename"].endswith(
                    (".json", ".txt", ".safetensors", ".npz", "LICENSE", "README.md")
                ):
                    futures.append(pool.submit(fetch, (key, repo, rev, entry)))
        for f in futures:
            f.result()
