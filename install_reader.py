"""Install the pinned reader and its license. Only used at build time."""

import base64
import hashlib
import io
import sys
import tarfile
import urllib.request
from pathlib import Path

URL = "https://registry.npmjs.org/zxing-wasm/-/zxing-wasm-3.1.9.tgz"
SHA512 = "JcAPYEebzxAg739eg3d3x9CQEFFDL/kjeFExjAT976w2ULqdOz5spxSZhi+QC/Ge8vF6Q8jGHhNsjGtoNSeu/Q=="
FILES = {
    "dist/iife/reader/index.js": "zxing-reader.js",
    "dist/reader/zxing_reader.wasm": "zxing-reader.wasm",
    "LICENSE": "zxing-license.txt",
}


def install(payload):
    if hashlib.sha512(payload).digest() != base64.b64decode(SHA512):
        raise ValueError("Unexpected decoder package digest")
    dest = Path(__file__).parent / "mobile"
    with tarfile.open(fileobj=io.BytesIO(payload), mode="r:gz") as archive:
        for member, filename in FILES.items():
            body = archive.extractfile("package/" + member).read()
            (dest / filename).write_bytes(body)


if __name__ == "__main__":
    if len(sys.argv) > 1:
        install(Path(sys.argv[1]).read_bytes())
    else:
        with urllib.request.urlopen(URL, timeout=60) as response:
            install(response.read())
