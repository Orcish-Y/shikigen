"""Runtime 存储的进程级排他锁；旁路文件始终保留，原生锁才是占用依据。"""

import os
from collections.abc import Generator
from contextlib import ExitStack, contextmanager
from pathlib import Path

from portalocker import LockFlags
from portalocker.exceptions import AlreadyLocked
from portalocker.portalocker import BaseLocker

from shikigen.app_config import AppConfig
from shikigen.persistence.data_paths import (
  UnsupportedRuntimeDataPath,
  resolve_data_path,
)


class RuntimeStorageInUse(RuntimeError):
  """另一个 runtime 正在使用所请求的存储。"""


def _locker() -> BaseLocker:
  if os.name == "nt":
    from portalocker.portalocker import Win32Locker

    return Win32Locker()
  from portalocker.portalocker import PosixLocker

  return PosixLocker()


@contextmanager
def hold_runtime_storage_lock(config: AppConfig) -> Generator[AppConfig]:
  """在任何数据库打开前取得全部锁，失败时按逆序回滚。"""
  storage_path = resolve_data_path(config.storage.path)
  resources = [storage_path]
  paths = {resource.identity: resource.path for resource in resources}
  for path in paths.values():
    if path.name.lower().endswith(".runtime.lock"):
      raise UnsupportedRuntimeDataPath(
        f"Unsupported runtime data path: {path} (reserved lock filename)"
      )
  resolved_config = config.model_copy(
    update={
      "storage": config.storage.model_copy(update={"path": str(storage_path.path)}),
    }
  )
  with ExitStack() as stack:
    acquired: set[tuple[int, int]] = set()
    for path in sorted(
      paths.values(), key=lambda path: (os.path.normcase(path), str(path))
    ):
      lock_path = resolve_data_path(Path(str(path) + ".runtime.lock")).path
      file = stack.enter_context(lock_path.open("a+b"))
      os.set_inheritable(file.fileno(), False)
      info = os.fstat(file.fileno())
      identity = (info.st_dev, info.st_ino)
      # 新数据库尚无文件身份；实际创建的旁路文件也能统一大小写别名。
      if identity in acquired:
        continue
      locker = _locker()
      try:
        locker.lock(file, LockFlags.EXCLUSIVE | LockFlags.NON_BLOCKING)
      except AlreadyLocked as error:
        raise RuntimeStorageInUse(f"Runtime data is in use: {path}") from error
      stack.callback(locker.unlock, file)
      acquired.add(identity)
    yield resolved_config
