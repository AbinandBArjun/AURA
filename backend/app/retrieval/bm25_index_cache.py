from collections import OrderedDict
from threading import RLock
from typing import Any, Callable


class BM25IndexCache:
    """Thread-safe, bounded LRU cache for workspace BM25 indexes."""

    def __init__(self, max_entries: int = 32):
        if max_entries <= 0:
            raise ValueError("Cache capacity must be positive.")

        self.max_entries = max_entries
        self._entries: OrderedDict[tuple[int, int | None], Any] = OrderedDict()
        self._lock = RLock()

    def get_or_create(
        self,
        workspace_id: int,
        factory: Callable[[], Any],
        *,
        revision: int | None = None,
    ) -> Any:
        key = (workspace_id, revision)
        with self._lock:
            if key in self._entries:
                self._entries.move_to_end(key)
                return self._entries[key]

            entry = factory()

            self._entries[key] = entry
            self._entries.move_to_end(key)

            while len(self._entries) > self.max_entries:
                self._entries.popitem(last=False)

            return entry

    def invalidate(self, workspace_id: int) -> None:
        with self._lock:
            for key in tuple(self._entries):
                if key[0] == workspace_id:
                    self._entries.pop(key)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)


bm25_index_cache = BM25IndexCache()
