"""Low-overhead Linux process memory composition diagnostics."""
from pathlib import Path


def _read_kib_values(path: Path) -> dict:
    values = {}
    try:
        for line in path.read_text(encoding="ascii").splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[1].isdigit() and parts[0].endswith(":"):
                values[parts[0][:-1]] = int(parts[1])
    except (OSError, UnicodeError):
        pass
    return values


def read_linux_memory_breakdown(proc_root="/proc") -> dict:
    """Return selected smaps/status counters; never reads command lines or env."""
    root = Path(proc_root)
    smaps = _read_kib_values(root / "self" / "smaps_rollup")
    status = _read_kib_values(root / "self" / "status")
    fd_count = None
    try:
        fd_count = sum(1 for _ in (root / "self" / "fd").iterdir())
    except OSError:
        pass
    keys = ("Rss", "Pss", "Anonymous", "Private_Dirty", "Shared_Clean", "Shared_Dirty", "Swap")
    return {
        "available": bool(smaps or status),
        "unit": "KiB",
        "rss": smaps.get("Rss", status.get("VmRSS")),
        "pss": smaps.get("Pss"),
        "anonymous": smaps.get("Anonymous"),
        "private_dirty": smaps.get("Private_Dirty"),
        "shared_clean": smaps.get("Shared_Clean"),
        "shared_dirty": smaps.get("Shared_Dirty"),
        "swap": smaps.get("Swap"),
        "peak_rss": status.get("VmHWM"),
        "threads": status.get("Threads"),
        "open_fds": fd_count,
    }
