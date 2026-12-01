import yaml
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from threading import RLock
from typing import Any


class Quality(Enum):
    GOOD = "good"
    STALE = "stale"
    INVALID = "invalid"


@dataclass
class Point:
    name: str
    value: float
    unit: str
    writable: bool = False
    quality: Quality = Quality.GOOD
    timestamp: datetime = field(
        default_factory=lambda: datetime.now(timezone.utc)
    )
    source: str = "initial"


class PointTable:
    def __init__(self):
        self._points: dict[str, Point] = {}
        self._lock = RLock()

    def add_point(self, point: Point):
        with self._lock:
            if point.name in self._points:
                raise ValueError(f"Point already exists: {point.name}")
            self._points[point.name] = point

    def update(self, name: str, value: float, source: str):
        with self._lock:
            point = self._points[name]
            point.value = float(value)
            point.source = source
            point.quality = Quality.GOOD
            point.timestamp = datetime.now(timezone.utc)

    def mark_stale(self, name: str):
        with self._lock:
            self._points[name].quality = Quality.STALE

    def write(self, name: str, value: float, source: str):
        with self._lock:
            point = self._points[name]

            if not point.writable:
                raise PermissionError(f"{name} is read-only")

            self.update(name, value, source)

    def get(self, name: str) -> Point:
        with self._lock:
            return self._points[name]

    def snapshot(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            return {
                name: {
                    "value": point.value,
                    "unit": point.unit,
                    "writable": point.writable,
                    "quality": point.quality.value,
                    "timestamp": point.timestamp.isoformat(),
                    "source": point.source,
                }
                for name, point in self._points.items()
            }


def create_default_table(config=None) -> PointTable:
    if config is None:
        with open("config/points.yaml", "r") as file:
            config = yaml.safe_load(file)

    table = PointTable()

    for name, settings in config["points"].items():
        point = Point(
            name=name,
            value=float(settings["initial_value"]),
            unit=settings["unit"],
            writable=settings["writable"],
        )
        table.add_point(point)

    return table
