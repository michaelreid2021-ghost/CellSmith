# filepath: tests/greeter_pkg/engine.py
# %% [ai_schema:pointer]
# CellSmith-annotated file. Cells marked with `# %% [<cell_id>]`.
# To modify safely: load `CELLSMITH_PATCH_SCHEMA.md` at the project root
# for the full JSON patch schema (incl. required `changelog` block).
# Run `cellsmith status` first — if it errors, ignore these markers and
# edit the file directly per the user's request.
# %% [ai_schema:end]

# %% [module:init:start]
"""Greeting engine exercising classes, properties, comments, and control flow."""
# %% [module:init:end]

# %% [imports:start][comment:Dataclass import for configuration modeling]
from dataclasses import dataclass
# %% [imports:end]


# %% [class:GreetingConfig:start]
# %% [class_header:GreetingConfig:start]
@dataclass
class GreetingConfig:
    """Configuration options controlling greeting tone."""

    mode: str = "standard"
    excited: bool = False
# %% [class_header:GreetingConfig:end]
# %% [class:GreetingConfig:end]


# %% [func:resolve_theme:start]
def resolve_theme(mode: str) -> str:
    """Normalize theme names into display headers
    Promoted automatically into a first-class docstring on annotate
    """
    if mode == "party":
        return "=== PARTY MODE ==="
    elif mode == "json":
        return "=== JSON MODE ==="
    else:
        return "=== STANDARD MODE ==="
# %% [func:resolve_theme:end]


# %% [class:AuditSink:start]
# %% [class_header:AuditSink:start]
class AuditSink:
    """Decoy class sharing a `record` method name to test static receiver typing."""

# %% [class_header:AuditSink:end]
    # %% [method:AuditSink.record:start]
    def record(self, item: str) -> str:
        return "audit:%s" % item
    # %% [method:AuditSink.record:end]
# %% [class:AuditSink:end]


# %% [class:HistoryBuffer:start]
# %% [class_header:HistoryBuffer:start]
class HistoryBuffer:
    """Typed collaborator attached to Greeter (`self.buffer`)."""

# %% [class_header:HistoryBuffer:end]
    # %% [method:HistoryBuffer.__init__:start]
    def __init__(self) -> None:
        self.items: list[str] = []
    # %% [method:HistoryBuffer.__init__:end]

    # %% [method:HistoryBuffer.record:start]
    def record(self, item: str) -> None:
        self.items.append(item)
    # %% [method:HistoryBuffer.record:end]
# %% [class:HistoryBuffer:end]


# %% [class:Greeter:start]
# %% [class_header:Greeter:start]
class Greeter:
    """Stateful greeter with property accessors and nested sanitizer."""

# %% [class_header:Greeter:end]
    # %% [method:Greeter.__init__:start]
    def __init__(self, config: GreetingConfig) -> None:
        self.config = config
        self._prefix = "Hello"
        self.buffer = HistoryBuffer()
    # %% [method:Greeter.__init__:end]

    # %% [method:Greeter.prefix:start]
    @property
    def prefix(self) -> str:
        return self._prefix
    # %% [method:Greeter.prefix:end]

    # %% [method:Greeter.prefix.setter:start]
    @prefix.setter
    def prefix(self, value: str) -> None:
        cleaned = value.strip()
        if cleaned:
            self._prefix = cleaned
    # %% [method:Greeter.prefix.setter:end]

    # %% [method:Greeter.render_greeting:start]
    def render_greeting(self, raw_name: str) -> str:
        """Render a single greeting for the given target
        Collapses repeated whitespace via an inner closure
        """
        # %% [method:Greeter.render_greeting.sanitize:start]
        def sanitize(text: str) -> str:
            out = text.strip().replace("\t", " ")
            while "  " in out:
                out = out.replace("  ", " ")
            return out
        # %% [method:Greeter.render_greeting.sanitize:end]

        clean_name = sanitize(raw_name)
        if not clean_name:
            clean_name = "stranger"

        punct = "!" if self.config.excited else "."
        message = "%s, %s%s" % (self._prefix, clean_name, punct)
        self.buffer.record(message)
        return message
    # %% [method:Greeter.render_greeting:end]

    # %% [method:Greeter.history_count:start]
    def history_count(self) -> int:
        """Number of greetings recorded so far."""
        return len(self.buffer.items)
    # %% [method:Greeter.history_count:end]
# %% [class:Greeter:end]
