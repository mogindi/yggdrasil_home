"""Start an isolated Heat engine with a slow stack read for the live test."""

import functools
import time

from heat.cmd import engine
from heat.engine import service


def main():
    show_stack = service.EngineService.show_stack

    @functools.wraps(show_stack)
    def delayed_show_stack(*args, **kwargs):
        # Model a slow database read so concurrent requests overlap reliably.
        time.sleep(1)
        return show_stack(*args, **kwargs)

    service.EngineService.show_stack = delayed_show_stack
    engine.main()


if __name__ == "__main__":
    main()
