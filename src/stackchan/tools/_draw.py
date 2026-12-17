"""One isolated Lua invocation. Only validated drawing instructions go to stdout."""

from pathlib import Path
import sys

from lupa.lua54 import LuaError, LuaRuntime


def main():
    lua = LuaRuntime(encoding=None, register_eval=False, register_builtins=False, max_memory=1024 * 1024)
    try:
        scene = lua.execute(Path(__file__).with_name("_scene.lua").read_bytes(), sys.stdin.buffer.read(), mode="t")
    except (LuaError, MemoryError) as exc:
        message = str(exc).split("\n", 1)[0] or "drawing memory limit exceeded"
        sys.stderr.write(message[:200] + "\n")
        sys.exit(65)  # EX_DATAERR is reserved for drawing errors.
    sys.stdout.buffer.write(scene)


if __name__ == "__main__":
    main()
