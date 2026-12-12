import argparse
from pathlib import Path
import sys
import tkinter as tk

from .lang import MAX_SOURCE
from .studio import Studio, sample


def main():
    parser = argparse.ArgumentParser(description="Spool / OpenUI Lang for Tk")
    files = parser.add_mutually_exclusive_group()
    files.add_argument("path", nargs="?", type=Path, help="a UTF-8 OpenUI Lang file")
    files.add_argument("--stdin", action="store_true", help="read a UTF-8 stream")
    files.add_argument("--tour", action="store_true", help="play a narrated-by-caption Tk tour")
    parser.add_argument("--patch", type=Path, help="apply an OpenUI Lang edit to a file")
    parser.add_argument("--replay", action="store_true", help="start in chunked replay")
    args = parser.parse_args()
    if args.path:
        with args.path.open(encoding="utf-8-sig") as handle:
            source = handle.read(MAX_SOURCE+1)
    else:
        source = sample("Alpine pass")
    if args.patch:
        if not args.path:
            parser.error("--patch needs a program path")
        from .editing import merge
        try:
            with args.patch.open(encoding="utf-8-sig") as patch:
                source = merge(source, patch.read(MAX_SOURCE+1))
        except ValueError as err:
            parser.error(str(err))
    window = tk.Tk()
    studio = Studio(window)
    if args.tour:
        from .tour import Tour
        Tour(studio).play()
    elif args.stdin:
        studio.sample.set("stdin")
        studio.pipe(sys.stdin.buffer)
    else:
        if args.path:
            studio.sample.set(args.path.name)
        studio.load(source)
        if args.replay:
            studio.replay()
    window.mainloop()


if __name__ == "__main__":
    main()
