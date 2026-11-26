#!/usr/bin/env python3
"""Create a synthetic backup set so the drill can be tested without a real fleet.

This writes examples/backups/<target>/<timestamp>/{manifest.json,db.sql.gz,files.tar.gz}
with correct checksums. It is a fixture generator, not a backup tool.
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import tarfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "examples" / "backups"

TARGETS = {
    "zati-portal": (b"CREATE TABLE members (id INT);\n" + b"INSERT INTO members VALUES (1);\n" * 600,
                    {"artisan": b"#!/usr/bin/env php\n"}),
    "simplyit-wp": (b"CREATE TABLE wp_posts (id INT);\n" + b"INSERT INTO wp_posts VALUES (1);\n" * 50,
                    {"wp-config.php": b"<?php // config\n", "index.php": b"<?php echo 'wp';"}),
}


def main() -> None:
    stamp = datetime.now(timezone.utc) - timedelta(hours=6)
    folder = stamp.strftime("%Y%m%dT%H%M%SZ")

    for target, (sql, files) in TARGETS.items():
        directory = ROOT / target / folder
        directory.mkdir(parents=True, exist_ok=True)

        db_bytes = gzip.compress(sql)
        (directory / "db.sql.gz").write_bytes(db_bytes)

        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
            for name, payload in files.items():
                info = tarfile.TarInfo(name)
                info.size = len(payload)
                tar.addfile(info, io.BytesIO(payload))
        archive = buffer.getvalue()
        (directory / "files.tar.gz").write_bytes(archive)

        manifest = {
            "created_at": stamp.isoformat(),
            "db": {"name": "db.sql.gz", "sha256": hashlib.sha256(db_bytes).hexdigest()},
            "files": {"name": "files.tar.gz", "sha256": hashlib.sha256(archive).hexdigest()},
        }
        (directory / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        print(f"wrote {directory}")


if __name__ == "__main__":
    main()
