"""Print one cycle of the journal: `python -m kelly.journal [cycle_id]`, the last one
without an id."""

import argparse

from kelly.journal.queries import latest_cycle_id, load_cycle, make_engine
from kelly.journal.render import cycle_text
from kelly.settings import get_settings

parser = argparse.ArgumentParser(
    prog="python -m kelly.journal", description="Print one cycle of the journal."
)
parser.add_argument("cycle_id", nargs="?", type=int, help="default: the last cycle")
args = parser.parse_args()
engine = make_engine(get_settings().database_url)
print(cycle_text(load_cycle(engine, args.cycle_id or latest_cycle_id(engine))))
