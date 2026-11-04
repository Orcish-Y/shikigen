"""配置分组共用的进程内提交锁与原始文档读取。"""

import json
import os
from pathlib import Path
from threading import RLock
from weakref import WeakValueDictionary

_locks: WeakValueDictionary = WeakValueDictionary()
_registry_lock = RLock()


def configuration_lock(path: Path):
  with _registry_lock:
    key = str(path.resolve()).casefold() if os.name == "nt" else str(path.resolve())
    lock = _locks.get(key)
    if lock is None:
      lock = _locks[key] = RLock()
    return lock


def read_configuration(path: Path) -> dict:
  raw = json.loads(path.read_bytes())
  if not isinstance(raw, dict):
    raise ValueError("Configuration must be an object")
  return raw
