"""Shared helpers for AutoDOCK."""

from __future__ import annotations

import json
import os
import re
import socket
import tempfile
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

SENSITIVE_KEY_RE = re.compile(
    r"(?i)(password|passwd|secret|token|api[_-]?key|access[_-]?key|"
    r"private[_-]?key|authorization|credential|cookie|session)"
)
SENSITIVE_TEXT_RE = re.compile(
    r"(?i)\b(password|passwd|secret|token|api[_-]?key|access[_-]?key|"
    r"private[_-]?key|authorization)\b(\s*[:=]\s*)(\"[^\"]*\"|'[^']*'|[^\s,;]+)"
)
URL_CREDENTIAL_RE = re.compile(r"(://[^:/\s@]+:)([^@/\s]+)(@)")
REDACTED = "***REDACTED***"
MAX_READ_BYTES = 2_000_000


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def slugify(value: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", value.strip().lower()).strip("-")
    return slug or "project"


def ensure_dir(path: Path) -> Path:
    path = Path(path)
    path.mkdir(parents=True, exist_ok=True)
    return path


def write_json(path: Path, payload: Any) -> Path:
    path = Path(path)
    ensure_dir(path.parent)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".autodock-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2, sort_keys=False, default=str)
            fh.write("\n")
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return path


def read_text_safe(path: Path, max_bytes: int = MAX_READ_BYTES) -> Optional[str]:
    """Read a text file, returning None for binaries or oversized files."""
    try:
        if path.stat().st_size > max_bytes:
            return None
        data = path.read_bytes()
    except OSError:
        return None
    if b"\x00" in data:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def load_yaml(path: Path) -> Any:
    try:
        import yaml  # type: ignore
    except ImportError as exc:  # pragma: no cover - dependency guard
        raise RuntimeError(
            "PyYAML is required. Install with: python -m pip install pyyaml"
        ) from exc
    text = read_text_safe(Path(path))
    if text is None:
        raise ValueError(f"Cannot read YAML file: {path}")
    return yaml.safe_load(text) or {}


def dump_yaml(payload: Any) -> str:
    try:
        import yaml  # type: ignore
    except ImportError as exc:  # pragma: no cover - dependency guard
        raise RuntimeError(
            "PyYAML is required. Install with: python -m pip install pyyaml"
        ) from exc
    return yaml.safe_dump(
        payload, sort_keys=False, default_flow_style=False, allow_unicode=True
    )


def redact_value(key: str, value: Any) -> Any:
    if SENSITIVE_KEY_RE.search(str(key)) and value not in (None, "", [], {}):
        return REDACTED
    if isinstance(value, dict):
        return {k: redact_value(k, v) for k, v in value.items()}
    if isinstance(value, list):
        return [redact_value(key, v) for v in value]
    return value


def redact_mapping(payload: Dict[str, Any]) -> Dict[str, Any]:
    return {k: redact_value(k, v) for k, v in payload.items()}


def redact_text(text: str, extra_secrets: Optional[Iterable[str]] = None) -> str:
    if not text:
        return text
    result = SENSITIVE_TEXT_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}{REDACTED}", text)
    result = URL_CREDENTIAL_RE.sub(lambda m: f"{m.group(1)}{REDACTED}{m.group(3)}", result)
    for secret in extra_secrets or ():
        if secret and len(secret) >= 4:
            result = result.replace(secret, REDACTED)
    return result


def http_probe(url: str, timeout: float = 5.0) -> Tuple[bool, str]:
    """Return (ok, detail). Any HTTP status < 500 counts as reachable/ok."""
    request = urllib.request.Request(url, method="GET", headers={"User-Agent": "AutoDOCK/1.0"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            code = response.getcode()
            return (code < 500, f"HTTP {code}")
    except urllib.error.HTTPError as exc:
        return (exc.code < 500, f"HTTP {exc.code}")
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return (False, f"unreachable: {exc}")


def tcp_probe(host: str, port: int, timeout: float = 3.0) -> Tuple[bool, str]:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return (True, f"tcp {host}:{port} reachable")
    except OSError as exc:
        return (False, f"tcp {host}:{port} unreachable: {exc}")


def templates_dir() -> Path:
    return Path(__file__).resolve().parent.parent / "templates"


def load_template(name: str) -> str:
    path = templates_dir() / name
    return path.read_text(encoding="utf-8")


def dedupe(items: Iterable[str]) -> List[str]:
    seen: set = set()
    result: List[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            result.append(item)
    return result
