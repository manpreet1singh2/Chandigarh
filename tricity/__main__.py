"""python -m tricity <command>. Run with --help for the list."""
import argparse
import hashlib
import io
import sys
import tarfile

from . import ops
from .core import OUT, Run, http
from .voice import CACHE

FONTS = ("https://registry.npmjs.org/@expo-google-fonts/poppins/-/poppins-0.4.1.tgz", "de5ee7515fec3f68ce73aea4ceec8dee1d51434a3791bcdf1b994e76385a3c89")
KOKORO = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
MODELS = {"kokoro-v1.0.onnx": "7d5df8ecf7d4b1878015a32686053fd0eebe2bc377234608764cc0ef3636a6c5", "voices-v1.0.bin": "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d"}


def setup(run):
    """Download the fonts (SIL OFL) and the voice model (Apache-2.0), checking each file's fingerprint."""
    def get(url, digest):
        data = http("GET", url, timeout=600, ok_json=False).content
        if hashlib.sha256(data).hexdigest() != digest:
            raise RuntimeError(f"unexpected contents from {url}")
        return data
    (CACHE / "fonts").mkdir(parents=True, exist_ok=True)
    (CACHE / "models").mkdir(parents=True, exist_ok=True)
    if not (CACHE / "fonts/Poppins-SemiBold.ttf").exists():
        with tarfile.open(fileobj=io.BytesIO(get(*FONTS))) as t:
            for m, w in (("700Bold/Poppins_700Bold.ttf", "Bold"), ("600SemiBold/Poppins_600SemiBold.ttf", "SemiBold")):
                (CACHE / f"fonts/Poppins-{w}.ttf").write_bytes(t.extractfile(f"package/{m}").read())
    for name, digest in MODELS.items():
        if not (CACHE / "models" / name).exists():
            (CACHE / "models" / name).write_bytes(get(KOKORO + name, digest))
    run.r["processed"] = 1


def main():
    p = argparse.ArgumentParser(prog="tricity")
    p.add_argument("command", choices=["setup", "brand", "discover", "produce", "approve", "reject", "publish", "carousel", "analytics", "community", "maintain", "check-meta"])
    p.add_argument("target", nargs="?", help="issue number or item id, for approve and reject")
    p.add_argument("--count", type=int, default=1)
    p.add_argument("--now", action="store_true", help="publish the next approved reel without waiting for its slot")
    p.add_argument("--dry-run", action="store_true", help="do everything except post")
    a = p.parse_args()
    with Run(a.command) as run:
        if a.command == "setup":
            setup(run)
        elif a.command == "brand":
            from .brand import build
            build(OUT / "brand")
            run.r["processed"] = 3
        elif a.command == "discover":
            from .discover import discover
            discover(run)
        elif a.command == "produce":
            ops.produce(run, a.count)
        elif a.command in ("approve", "reject"):
            ops.decide(run, a.target, a.command == "approve")
        elif a.command == "publish":
            ops.publish(run, force=a.now, dry=a.dry_run)
        elif a.command == "carousel":
            ops.publish_carousel(run)
        elif a.command == "check-meta":
            m = ops.Meta()
            if m.missing():
                raise RuntimeError(f"missing secrets: {', '.join(m.missing())}")
            run.note(f"accounts: {m.check_accounts()}, token: {m.token_info()}")
            run.r["processed"] = 1
        else:
            getattr(ops, a.command)(run)
    sys.exit(1 if run.r["status"] in ("failed", "completed_with_errors") and a.command != "discover" or run.r["status"] == "failed" else 0)


if __name__ == "__main__":
    main()
