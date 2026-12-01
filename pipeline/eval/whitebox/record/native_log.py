"""Normalize terminal decoration before applying the existing native error policy."""
import re

ANSI_CSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
PRODUCT_ERROR = re.compile(r"(?m)^(?:SCRIPT ERROR|ERROR|Parse Error|USER ERROR)\b")

# Unity Package Manager errors that indicate a product-side problem in the delivery
# (malformed manifest.json, invalid JSON, missing packages), not an eval harness fault.
_UPM_PRODUCT_ERRORS = (
    "is not valid JSON",
    "Failed to update project manifest",
    "No such file or directory",
)


def godot_product_errors(text: str) -> bool:
    return bool(PRODUCT_ERROR.search(ANSI_CSI.sub("", text)))


def unity_package_manager_errors(text: str) -> list[str]:
    """Return a list of UPM error lines that indicate a product-level delivery problem.

    These are distinct from compile errors (godot_product_errors) and from harness
    faults: they mean the author's Packages/manifest.json or package lock is broken.
    An empty list means no such errors were found.
    """
    hits = []
    for line in text.splitlines():
        if "[Package Manager]" in line and any(p in line for p in _UPM_PRODUCT_ERRORS):
            hits.append(line.strip())
    return hits
