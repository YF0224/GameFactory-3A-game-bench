"""Thin re-export so that dual_client* modules can do `from .paths import ...`."""
from pipeline.eval.whitebox.core.paths import (
    BENCH,
    FRAMEWORK,
    OUTPUTS,
    read_json,
    write_json,
    sha256,
)

def read_profiles(path):
    return read_json(path)
