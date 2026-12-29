"""Ed25519 key that signs an agent's browser into a read-only Artiport session."""

import shlex
import shutil
import subprocess

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

SERVICE = "artiport-viewer-key"
_NOT_FOUND = 44
CHALLENGE_PATH = "/api/auth/key/challenge"
VERIFY_PATH = "/api/auth/key/verify"


def message(origin, challenge):
    return f"artiport-viewer\n{origin}\n{challenge}".encode()


def public_hex(key):
    return key.public_key().public_bytes_raw().hex()


def _security(arguments, **options):
    tool = shutil.which("security")
    if not tool:
        raise ValueError("Viewer keys are stored in macOS Keychain; `security` is unavailable")
    return subprocess.run([tool, *arguments], capture_output=True, text=True, timeout=60, **options)


def load(url):
    found = _security(["find-generic-password", "-s", SERVICE, "-a", url, "-w"])
    if found.returncode == _NOT_FOUND:
        return None
    if found.returncode:
        raise ValueError(f"Keychain read failed ({found.returncode}): {found.stderr}")
    return Ed25519PrivateKey.from_private_bytes(bytes.fromhex(found.stdout.strip()))


def create(url):
    """Returns the key for this portal, generating it only when none exists."""
    if key := load(url):
        return key
    key = Ed25519PrivateKey.generate()
    command = ["add-generic-password", "-s", SERVICE, "-a", url]
    command += ["-w", key.private_bytes_raw().hex()]
    # Passed on stdin so the private key never appears in the process list.
    added = _security(["-i"], input=shlex.join(command) + "\n")
    stored = load(url)
    if added.returncode or not stored or stored.private_bytes_raw() != key.private_bytes_raw():
        raise ValueError(f"Keychain write failed: {added.stderr}")
    return key
