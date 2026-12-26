"""The agents the harness can run. Each one has open(), check() and usage()."""

from .claude import Claude

PROVIDERS = {"claude": Claude}
