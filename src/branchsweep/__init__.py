"""branchsweep — find and safely delete stale and merged git branches."""

from .core import (
    BranchInfo,
    BranchSweepError,
    delete_branches,
    format_age,
    parse_duration,
    scan_repo,
)

__all__ = [
    "BranchInfo",
    "BranchSweepError",
    "delete_branches",
    "format_age",
    "parse_duration",
    "scan_repo",
]

__version__ = "1.0.0"
