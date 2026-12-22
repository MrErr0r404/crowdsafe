"""Tunable defaults live in defaults.json, never in code."""
import json
from pathlib import Path

from ..models import Thresholds

CONFIG: dict = json.loads((Path(__file__).parent / "defaults.json").read_text("utf-8"))


def default_thresholds() -> Thresholds:
    return Thresholds(**CONFIG["thresholds"])
