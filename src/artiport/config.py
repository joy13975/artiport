import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

CONTENT_SANDBOX = "allow-scripts allow-downloads allow-popups allow-popups-to-escape-sandbox"


def content_headers(package_url):
    return {
        "Access-Control-Allow-Origin": "*",
        "Content-Security-Policy": (
            f"sandbox {CONTENT_SANDBOX}; "
            f"default-src {package_url} data: blob:; "
            f"script-src {package_url} 'unsafe-inline' 'unsafe-eval'; "
            f"style-src {package_url} 'unsafe-inline'; connect-src {package_url}; "
            "object-src 'none'; base-uri 'none'; form-action 'none'"
        ),
    }


def validate_origin(value):
    if not isinstance(value, str):
        raise ValueError("Origins must be absolute HTTP(S) URLs without a path")
    parsed = urlparse(value)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.path
        or parsed.query
        or parsed.fragment
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise ValueError("Origins must be absolute HTTP(S) URLs without a path or credentials")
    # Accessing port validates its syntax and range.
    if parsed.port == 0:
        raise ValueError("Origin port must be positive")
    return parsed.scheme, parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80)


@dataclass(frozen=True)
class Settings:
    data: Path
    origin: str = "http://localhost:8765"
    content_origin: str = "http://localhost:8766"
    renderer_url: str = "http://127.0.0.1:8767"
    max_upload: int = 64 * 1024 * 1024
    max_expanded: int = 256 * 1024 * 1024
    max_files: int = 2000
    max_attachment: int = 25 * 1024 * 1024
    # A page script can attach files without the person's click.
    max_unsent: int = 200 * 1024 * 1024
    dormant_days: int = 7
    archive_days: int = 30
    delete_days: int = 180
    session_seconds: int = 12 * 3600

    def __post_init__(self):
        origins = [
            validate_origin(value)
            for value in (self.origin, self.content_origin, self.renderer_url)
        ]
        if origins[0] == origins[1]:
            raise ValueError("Artifact content requires an origin separate from the portal")

    @classmethod
    def environment(cls):
        return cls(
            data=Path(os.environ.get("ARTIPORT_DATA", ".artiport")),
            origin=os.environ.get("ARTIPORT_ORIGIN", "http://localhost:8765").rstrip("/"),
            content_origin=os.environ.get(
                "ARTIPORT_CONTENT_ORIGIN", "http://localhost:8766"
            ).rstrip("/"),
            renderer_url=os.environ.get("ARTIPORT_RENDERER_URL", "http://127.0.0.1:8767").rstrip(
                "/"
            ),
        )
