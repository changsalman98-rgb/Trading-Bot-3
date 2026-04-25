import yaml
import logging
from pathlib import Path

logger = logging.getLogger("config")

class ConfigManager:
    def __init__(self, path: str = "config/settings.yaml"):
        self._path = Path(path)
        self._data = {}
        self.reload()

    def reload(self):
        with open(self._path) as f:
            self._data = yaml.safe_load(f)

    def get(self, key: str, default=None):
        parts = key.split(".")
        val = self._data
        for p in parts:
            if not isinstance(val, dict):
                return default
            val = val.get(p, default)
            if val is None:
                return default
        return val

    def set(self, key: str, value):
        """Update a value and save to disk."""
        parts = key.split(".")
        d = self._data
        for p in parts[:-1]:
            d = d.setdefault(p, {})
        d[parts[-1]] = value
        with open(self._path, "w") as f:
            yaml.dump(self._data, f, default_flow_style=False)
