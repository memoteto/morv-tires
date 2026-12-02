"""Diagnostic hook: records widgets destroyed while a window is open, with GC attribution; never merge."""
import gc
import traceback


class DestroyHook:
    def __init__(self):
        self.inside = False
        self.gc_running = False
        self.hits = []
        self.seen = 0
        self.watched = set()
        gc.callbacks.append(self._on_gc)

    def _on_gc(self, phase, info):
        self.gc_running = phase == "start"

    def record(self, name, object_name):
        self.seen += 1
        if self.inside:
            stack = [f"{f.name}:{f.lineno}" for f in traceback.extract_stack(limit=9)[:-1]]
            self.hits.append({"widget": name, "object": object_name,
                              "during_gc": self.gc_running, "stack": stack})

    def watch(self, widget):
        from shiboken6 import getCppPointer
        key = getCppPointer(widget)[0]
        if key in self.watched:
            return
        self.watched.add(key)
        name = f"{type(widget).__module__}.{type(widget).__name__}"
        object_name = widget.objectName()
        widget.destroyed.connect(lambda: (self.watched.discard(key), self.record(name, object_name)))

    def window(self):
        hook = self

        class Window:
            def __enter__(self):
                hook.inside, hook.hits = True, []
                return hook

            def __exit__(self, *exc):
                hook.inside = False

        return Window()
