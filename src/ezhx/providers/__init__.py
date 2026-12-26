"""The agents the harness can run. Each one has open(), check() and usage()."""

from .agy import Agy
from .claude import Claude
from .codex import Codex

PROVIDERS = {"claude": Claude, "codex": Codex, "agy": Agy}
