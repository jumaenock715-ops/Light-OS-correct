# SPDX-License-Identifier: Apache-2.0
"""GUI-free logic for the Ethereal home screen: paging, ordering, search, and
reading real device state (battery, brightness). Everything here is unit-tested
so the GTK layer can stay thin."""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Optional

MAX_DOCK = 6


# ---- home grid and paging ------------------------------------------------
def grid_for_size(width: int, height: int) -> tuple:
    """(columns, rows) of icons per page for the usable home area.

    Wide desktop displays use a single bottom row (the Ethereal desktop look);
    portrait or small touch screens use a conventional multi-row phone grid."""
    width, height = max(int(width), 1), max(int(height), 1)
    if width >= 900 and width > height:
        return max(4, min(10, width // 110)), 1
    columns = max(3, min(6, width // 96))
    rows = max(2, min(7, (height - 160) // 112))
    return columns, rows


def paginate(items: list, per_page: int) -> list:
    if per_page < 1:
        raise ValueError("per_page must be at least 1")
    return [items[i:i + per_page] for i in range(0, len(items), per_page)] or [[]]


def nearest_page(offset: float, page_width: float, page_count: int) -> int:
    """Page index a horizontal scroll offset should snap to."""
    if page_width <= 0 or page_count <= 1:
        return 0
    return max(0, min(page_count - 1, int(round(offset / page_width))))


def page_after_scroll(current: int, step: int, page_count: int) -> int:
    return max(0, min(page_count - 1, current + step))


# ---- app list ---------------------------------------------------------------
def order_apps(apps: list, order: list) -> list:
    """Apps in the user's saved order first, then everything else A–Z."""
    rank = {package: index for index, package in enumerate(order)}
    known = sorted((a for a in apps if a["package"] in rank), key=lambda a: rank[a["package"]])
    rest = sorted((a for a in apps if a["package"] not in rank), key=lambda a: a["name"].casefold())
    return known + rest


def filter_apps(apps: list, query: str) -> list:
    query = query.strip().casefold()
    if not query:
        return list(apps)
    starts = [a for a in apps if a["name"].casefold().startswith(query)]
    contains = [a for a in apps if query in a["name"].casefold() and a not in starts]
    return starts + contains


def move_app(order: list, package: str, new_index: int) -> list:
    order = [p for p in order if p != package]
    order.insert(max(0, min(new_index, len(order))), package)
    return order


def normalise_apps(raw: list) -> list:
    """Adapter app dicts -> [{package, name}], de-duplicated, hiding nothing real."""
    seen, apps = set(), []
    for item in raw:
        package = str(item.get("packageName") or item.get("package") or "").strip()
        if not package or package in seen:
            continue
        seen.add(package)
        apps.append({"package": package, "name": str(item.get("name") or package)})
    return apps


class HomeLayoutStore:
    """Persisted icon order and dock for the Ethereal user."""

    def __init__(self, path: Optional[Path] = None):
        base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
        self.path = Path(path) if path else Path(base) / "light-os" / "ethereal-home.json"
        self.order: list = []
        self.dock: list = []
        self._load()

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if isinstance(data, dict):
            for key in ("order", "dock"):
                value = data.get(key)
                if isinstance(value, list) and all(isinstance(v, str) for v in value):
                    setattr(self, key, value[:500] if key == "order" else value[:MAX_DOCK])

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(dir=self.path.parent, prefix=".home-")
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump({"order": self.order, "dock": self.dock}, handle)
        os.replace(temporary, self.path)

    def toggle_dock(self, package: str) -> bool:
        if package in self.dock:
            self.dock.remove(package)
        elif len(self.dock) < MAX_DOCK:
            self.dock.append(package)
        else:
            return False
        self.save()
        return True


# ---- real device state ------------------------------------------------------
def _read(path: Path) -> Optional[str]:
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return None


def read_battery(root: Path = Path("/sys/class/power_supply")) -> Optional[tuple]:
    """(percent, charging) from the first battery, or None on a desktop PC."""
    try:
        supplies = sorted(root.iterdir())
    except OSError:
        return None
    for supply in supplies:
        if _read(supply / "type") != "Battery":
            continue
        capacity = _read(supply / "capacity")
        if capacity is None or not capacity.isdigit():
            continue
        status = (_read(supply / "status") or "").casefold()
        return max(0, min(100, int(capacity))), status in ("charging", "full")
    return None


def read_brightness(root: Path = Path("/sys/class/backlight")) -> Optional[int]:
    """Backlight percent, or None when there is no controllable backlight."""
    try:
        devices = sorted(root.iterdir())
    except OSError:
        return None
    for device in devices:
        current, maximum = _read(device / "brightness"), _read(device / "max_brightness")
        if current and maximum and current.isdigit() and maximum.isdigit() and int(maximum) > 0:
            return max(0, min(100, round(int(current) * 100 / int(maximum))))
    return None


def parse_wpctl_volume(output: str) -> Optional[tuple]:
    """'Volume: 0.45 [MUTED]' -> (45, True)."""
    import re
    match = re.search(r"Volume:\s*([0-9.]+)", output or "")
    if not match:
        return None
    return round(float(match.group(1)) * 100), "[MUTED]" in output


def format_clock(now) -> tuple:
    """('12:26 PM', 'Tue, 3/3') style strings for the navigation bar."""
    hour = now.hour % 12 or 12
    return f"{hour}:{now.minute:02d} {'AM' if now.hour < 12 else 'PM'}", \
        f"{now.strftime('%a')}, {now.month}/{now.day}"
