"""Canvas CLI for preparing, checking and explicitly running one FL2VA shot."""

import argparse
import sys
from pathlib import Path

from h3 import graphs, runner
from h3.validation import require


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["打包", "核包", "执行"])
    parser.add_argument("plan", type=Path)
    parser.add_argument("shot")
    parser.add_argument("package", type=Path)
    parser.add_argument("--method", choices=graphs.METHODS)
    parser.add_argument("--run", action="store_true")
    args = parser.parse_args()
    require((args.action == "执行") == args.run, "只有执行时需要明确传入 --run")
    params = (args.plan.resolve(), args.shot, args.package.resolve(), args.method)
    if args.action == "打包":
        graphs.pack(*params)
    else:
        stages, receipt = runner.validate(*params)
        if args.run:
            runner.execute(args.package.resolve(), stages, receipt)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, KeyError, IndexError, TypeError) as exc:
        sys.exit(f"FL2VA 未完成 · {exc}")
