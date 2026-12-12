# filepath: tests/hello_world.py
# %% [ai_schema:pointer]
# CellSmith-annotated file. Cells marked with `# %% [<cell_id>]`.
# To modify safely: load `CELLSMITH_PATCH_SCHEMA.md` at the project root
# for the full JSON patch schema (incl. required `changelog` block).
# Run `cellsmith status` first — if it errors, ignore these markers and
# edit the file directly per the user's request.
# %% [ai_schema:end]

# %% [module:init:start]
"""Complex Hello World CLI driver for CellSmith stress testing."""
# %% [module:init:end]

# %% [imports:start][comment:Standard library and local greeter_pkg imports]
import json
import sys

from greeter_pkg import Greeter, GreetingConfig, resolve_theme
# %% [imports:end]


# %% [func:run_cli:start]
def run_cli(names: list[str], mode: str = "standard") -> list[str]:
    """Execute the greeting pipeline across all requested targets."""
    cfg = GreetingConfig(mode=mode, excited=(mode == "party"))
    greeter = Greeter(cfg)
    banner = resolve_theme(mode)
    outputs: list[str] = [banner]

    # %% [func:run_cli.format_line:start]
    def format_line(index: int, raw_text: str) -> str:
        return "#%02d -> %s" % (index, raw_text)
    # %% [func:run_cli.format_line:end]

    if not names:
        outputs.append(format_line(0, greeter.render_greeting("world")))
    elif mode == "json":
        payload = dict(
            banner=banner,
            count=len(names),
            items=[greeter.render_greeting(n) for n in names],
        )
        outputs.append(json.dumps(payload, sort_keys=True))
    else:
        for idx, person in enumerate(names, 1):
            if person.strip():
                outputs.append(format_line(idx, greeter.render_greeting(person)))

    return outputs
# %% [func:run_cli:end]

# %% [func:summarize_greetings:start]
def summarize_greetings(lines: list[str]) -> str:
    """Return a compact one-line count summary."""
    return "total_lines=%d" % len(lines)
# %% [func:summarize_greetings:end]


# %% [func:main:start]
def main() -> None:
    """CLI entrypoint invoked when executed as a script."""
    targets = sys.argv[1:] if len(sys.argv) > 1 else ["world", "cellsmith"]
    for line in run_cli(targets, mode="standard"):
        print(line)
# %% [func:main:end]


# %% [module:main_guard:start]
if __name__ == "__main__":
    main()
# %% [module:main_guard:end]
