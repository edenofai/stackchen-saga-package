"""One isolated Lua invocation. Only validated drawing instructions go to stdout."""

import os
import sys


def main():
    if sys.flags.no_site:
        sys.path.append(sys.argv[1])
    from lupa.lua54 import LuaError, LuaRuntime

    with open(os.path.join(os.path.dirname(__file__), "_scene.lua"), "rb") as script:
        compiler = script.read()
    lua = LuaRuntime(encoding=None, register_eval=False, register_builtins=False, max_memory=1024 * 1024)
    try:
        scene = lua.execute(compiler, sys.stdin.buffer.read(), mode="t")
    except (LuaError, MemoryError) as exc:
        message = str(exc).split("\n", 1)[0] or "drawing memory limit exceeded"
        sys.stderr.write(message[:200] + "\n")
        sys.exit(65)  # EX_DATAERR is reserved for drawing errors.
    sys.stdout.buffer.write(scene)


if __name__ == "__main__":
    main()
