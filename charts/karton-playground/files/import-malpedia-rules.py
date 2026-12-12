import io
import os
import shutil
import tempfile
import zipfile
from pathlib import Path, PurePosixPath
from urllib.request import urlopen


archive_limit = 32 * 1024 * 1024
rules_limit = 128 * 1024 * 1024
rules_dir = Path("/malpedia/rules")

print("Downloading Malpedia YARA rules", flush=True)
with urlopen(os.environ["MALPEDIA_RULES_URL"], timeout=30) as response:
    download = response.read(archive_limit + 1)
if len(download) > archive_limit:
    raise ValueError("Malpedia rules archive exceeds the download size limit")

with zipfile.ZipFile(io.BytesIO(download)) as archive:
    rules = [
        entry
        for entry in archive.infolist()
        if not entry.is_dir() and entry.filename.endswith((".yar", ".yara"))
    ]
    if not rules:
        raise ValueError("Malpedia archive contains no YARA rules")
    if sum(entry.file_size for entry in rules) > rules_limit:
        raise ValueError("Malpedia rules exceed the uncompressed size limit")

    with tempfile.TemporaryDirectory(dir=rules_dir.parent) as temp_dir:
        imported = Path(temp_dir, "rules")
        imported.mkdir()
        for entry in rules:
            target = imported / PurePosixPath(entry.filename).name
            with archive.open(entry) as source, target.open("xb") as destination:
                shutil.copyfileobj(source, destination)
        if rules_dir.exists():
            shutil.rmtree(rules_dir)
        imported.rename(rules_dir)

print(f"Imported {len(rules)} YARA rule files", flush=True)
