"""CI only: verify the checkout, sdist and wheel before upload."""

from __future__ import annotations

import json
import sys
import tarfile
import zipfile
from pathlib import Path

from drun.skills.bundle import DOCUMENTS, load_bundle

bundle = load_bundle()
assert bundle.origin == "checkout"
assert set(DOCUMENTS) == {
    str(f.relative_to("drun-usage").as_posix()) for f in Path("drun-usage").rglob("*.md")
}
(sdist,) = Path("dist").glob("*.tar.gz")
with tarfile.open(sdist) as archive:
    docs = {
        m.name.split("/drun-usage/")[1]: archive.extractfile(m).read()
        for m in archive
        if m.isfile() and "/drun-usage/" in m.name
    }
    assert docs == bundle.documents
for folder in sys.argv[1:]:
    (wheel,) = Path(folder).glob("*.whl")
    with zipfile.ZipFile(wheel) as archive:
        prefix = "drun/skills/_bundle/"
        docs = {n[len(prefix) :]: archive.read(n) for n in archive.namelist() if n.startswith(prefix)}
        assert json.loads(docs.pop("manifest.json")) == bundle.manifest()
        assert docs == bundle.documents
        print(wheel, len(docs), bundle.digest)
