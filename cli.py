"""Command line entry point.

    python cli.py load                 store the sample sources in Cognee
    python cli.py ask "<question>"     recall from memory
    python cli.py teach "<fact>"       teach the agent something new
    python cli.py run <image> [--no-memory] [--rebuild]
        turn a photo of your work into output; later frames edit the page instead of
        rebuilding it (--rebuild forces a fresh build)
"""

import asyncio
import sys

from app import memory

USAGE = (
    'Usage: python cli.py load | ask "<question>" | teach "<fact>" '
    "| run <image> [--no-memory] [--rebuild]"
)


async def main(args):
    command = args[0] if args else ""
    text = " ".join(args[1:])

    if command == "run" and len(args) >= 2:
        from app import pipeline

        record = await pipeline.run(
            args[1], use_memory="--no-memory" not in args, rebuild="--rebuild" in args
        )
        print(f"Scene: {record['scene']}  mode: {record['mode']}  timings (s): {record['timings']}")
        for item in record["memories"]:
            print(f"  memory [{item['dataset']}] {item['text'][:150]}")
        for change in record.get("edits", []):
            print(f"  edit: {change}")
        if record.get("note"):
            print(f"  note: {record['note']}")
        print(f"Output: {record['output']}")
    elif command == "load":
        await memory.load()
        print("Done. Memory is stored on disk; you can quit now.")
    elif command == "ask" and text:
        for item in await memory.recall(text):
            print(f"[{item['dataset']}] {item['text']}")
    elif command == "teach" and text:
        await memory.teach(text)
        print("Learned.")
    else:
        print(USAGE)


if __name__ == "__main__":
    try:
        asyncio.run(main(sys.argv[1:]))
    except Exception as error:  # one clear line instead of a stack dump
        print(f"Error: {error}")
        sys.exit(1)
