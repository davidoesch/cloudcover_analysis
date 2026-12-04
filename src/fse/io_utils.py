"""Gemeinsame Hilfsfunktionen: Logging, HTTP mit Retry, Checksummen, atomares Schreiben."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import sys
from pathlib import Path

import pandas as pd
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

log = logging.getLogger("fse")

_SESSION: requests.Session | None = None


def setup_logging(log_file: Path | None = None, level: int = logging.INFO) -> None:
    """Logging auf Konsole und optional in eine Datei."""
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S")
    root = logging.getLogger("fse")
    root.setLevel(level)
    root.handlers.clear()
    h = logging.StreamHandler(sys.stderr)
    h.setFormatter(fmt)
    root.addHandler(h)
    if log_file:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        fh = logging.FileHandler(log_file, encoding="utf-8")
        fh.setFormatter(fmt)
        root.addHandler(fh)


def session() -> requests.Session:
    """HTTP-Session mit automatischen Wiederholungen bei Netzwerk- und Serverfehlern."""
    global _SESSION
    if _SESSION is None:
        s = requests.Session()
        retry = Retry(total=6, backoff_factor=2, status_forcelist=[429, 500, 502, 503, 504],
                      allowed_methods=["GET", "HEAD"])
        s.mount("https://", HTTPAdapter(max_retries=retry, pool_maxsize=16))
        s.headers["User-Agent"] = "flight-suitability-explorer/0.1"
        _SESSION = s
    return _SESSION


def get_json(url: str, params: dict | None = None) -> dict:
    r = session().get(url, params=params, timeout=120)
    r.raise_for_status()
    return r.json()


def multihash_sha256(path: Path) -> str:
    """STAC `file:checksum` ist ein Multihash: 0x12 (sha2-256), 0x20 (32 Byte), danach der Digest."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return "1220" + h.hexdigest()


def verify_checksum(path: Path, expected: str | None) -> bool:
    if not expected:
        return True
    if not expected.lower().startswith("1220"):
        log.warning("Unbekannter Multihash-Typ %s – Prüfung übersprungen", expected[:4])
        return True
    return multihash_sha256(path).lower() == expected.lower()


def download_file(url: str, dest: Path, checksum: str | None = None) -> Path:
    """Datei herunterladen; fortsetzbar über HTTP-Range (.part-Datei), danach Checksumme prüfen."""
    if dest.exists():
        if verify_checksum(dest, checksum):
            return dest
        log.warning("Checksumme von %s stimmt nicht (Quelle aktualisiert?) – neuer Download", dest.name)
        dest.unlink()
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")
    for attempt in range(3):
        offset = part.stat().st_size if part.exists() else 0
        headers = {"Range": f"bytes={offset}-"} if offset else {}
        with session().get(url, headers=headers, stream=True, timeout=300) as r:
            if r.status_code == 416:  # bereits vollständig
                break
            r.raise_for_status()
            mode = "ab" if (offset and r.status_code == 206) else "wb"
            with open(part, mode) as f:
                for chunk in r.iter_content(chunk_size=1 << 20):
                    f.write(chunk)
        if verify_checksum(part, checksum):
            os.replace(part, dest)
            return dest
        log.warning("Checksumme falsch nach Download von %s (Versuch %d) – Neustart", url, attempt + 1)
        part.unlink(missing_ok=True)
    raise RuntimeError(f"Download fehlgeschlagen oder Checksumme falsch: {url}")


def write_parquet_atomic(df: pd.DataFrame, path: Path) -> None:
    """Zuerst in eine temporäre Datei schreiben, dann umbenennen: kein halbfertiges Ergebnis nach Abbruch."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    df.to_parquet(tmp, index=False)
    os.replace(tmp, path)


def write_json_atomic(obj: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=2, ensure_ascii=False, default=str)
    os.replace(tmp, path)
