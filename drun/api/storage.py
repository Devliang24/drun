from __future__ import annotations

import os
import tempfile
from pathlib import Path


def atomic(file, text):
    file.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf8", dir=file.parent, delete=False) as fp:
        fp.write(text)
    try:
        os.replace(fp.name, file)
    finally:
        Path(fp.name).unlink(missing_ok=True)
