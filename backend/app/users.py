"""Add a user: python run.py adduser <name> <viewer|operator|supervisor>. The password is asked for, never passed."""
import getpass
import os
import sys
from pathlib import Path

from app.db.store import Store

ROOT = Path(__file__).resolve().parents[2]


def main(argv):
    if len(argv) != 2 or argv[1] not in ("viewer", "operator", "supervisor"):
        sys.exit(__doc__)
    data = Path(os.environ.get("CROWDSAFE_DATA") or ROOT / "data")
    data.mkdir(parents=True, exist_ok=True)
    store = Store(os.environ.get("CROWDSAFE_DATABASE_URL") or f"sqlite:///{(data / 'crowdsafe.db').as_posix()}")
    try:
        store.add_user(argv[0], getpass.getpass("Password (10 characters or more): "), argv[1])
    except ValueError as e:
        sys.exit(str(e))
    print(f"Added {argv[0]} as {argv[1]}.")


if __name__ == "__main__":
    main(sys.argv[1:])
