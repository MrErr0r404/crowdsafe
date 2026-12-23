from ..models import LEVELS, Level, LevelBands


LEVEL_NAMES = {"unknown": "Unknown", "green": "Normal", "yellow": "Watch", "red": "High risk", "critical": "Critical"}


def density_level(d: float, b: LevelBands, factor: float = 1.0) -> Level:
    """factor < 1 lowers the thresholds: used to hold a level until density is clearly below it."""
    return "critical" if d >= b.critical * factor else "red" if d >= b.red * factor else \
        "yellow" if d >= b.yellow * factor else "green"


def rank(level: Level) -> int:
    return -1 if level == "unknown" else LEVELS.index(level)
