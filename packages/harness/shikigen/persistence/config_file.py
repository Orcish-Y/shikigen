"""配置分组共用的进程内提交锁与原始文档读写。"""

import json
import os
import tempfile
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


def read_configuration(path: Path) -> tuple[bytes, dict]:
  """一次读取原始字节和 JSON 文档；调用方负责配置锁与业务校验。"""
  content = path.read_bytes()
  document = json.loads(content)
  if not isinstance(document, dict):
    raise ValueError("配置文件顶层必须为对象")
  return content, document


def write_configuration(path: Path, raw: dict) -> bytes:
  """原子替换原始文档并返回提交字节；调用方持有配置锁并核对版本。"""
  content = (
    json.dumps(raw, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
  ).encode("utf-8")
  temporary_path = None
  try:
    with tempfile.NamedTemporaryFile(
      mode="wb", delete=False, dir=path.parent
    ) as target:
      temporary_path = Path(target.name)
      target.write(content)
      target.flush()
      os.fsync(target.fileno())
    os.replace(temporary_path, path)
    return content
  finally:
    if temporary_path is not None:
      try:
        temporary_path.unlink(missing_ok=True)
      except OSError:
        pass
