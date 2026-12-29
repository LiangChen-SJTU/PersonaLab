"""Per-turn tool hook for synchronous and asynchronous Python dispatchers."""

import inspect
from functools import wraps
from threading import Lock

from ._protocol import encode, loads, require
from ._traces import _action


class ToolRecorder:
    """Register dispatches in invocation order. Capture explicitly selected fields."""

    def __init__(self):
        self._lock = Lock()
        self._items = []
        self._failed = False

    @property
    def actions(self):
        with self._lock:
            require(not self._failed and None not in self._items, "Incomplete tool capture")
            return loads(encode(self._items))

    def tool(self, name, *, fields=(), result=None):
        """Decorator. 'result' projects the tool response to a safe status string."""
        require(type(fields) in (tuple, list) and all(type(k) is str for k in fields))
        require(result is None or callable(result))
        _action({"name": name, "args": {}, "result": None}, {})

        def decorate(fn):
            signature = inspect.signature(fn)
            require(set(fields) <= set(signature.parameters), "Unknown tool parameter")

            def begin(args, kwargs):
                with self._lock:
                    index = len(self._items)
                    if index >= 32:
                        self._failed = True
                        raise ValueError("Too many tool calls")
                    self._items.append(None)
                bound = signature.bind(*args, **kwargs)
                bound.apply_defaults()
                params = loads(encode({key: bound.arguments[key] for key in fields}))
                return index, {"name": name, "args": params, "result": None}

            def finish(index, action, status):
                action["result"] = status
                with self._lock:
                    self._items[index] = _action(action, {})

            @wraps(fn)
            def sync(*args, **kwargs):
                index, action = begin(args, kwargs)
                try:
                    value = fn(*args, **kwargs)
                except Exception:
                    finish(index, action, "error")
                    raise
                finish(index, action, result(value) if result else None)
                return value

            @wraps(fn)
            async def asynchronous(*args, **kwargs):
                index, action = begin(args, kwargs)
                try:
                    value = await fn(*args, **kwargs)
                except Exception:
                    finish(index, action, "error")
                    raise
                finish(index, action, result(value) if result else None)
                return value

            return asynchronous if inspect.iscoroutinefunction(fn) else sync

        return decorate
