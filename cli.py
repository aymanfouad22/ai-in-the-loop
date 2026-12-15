"""Command line entry point.

    python cli.py load                 store the sample sources in Cognee
    python cli.py ask "<question>"     recall from memory
    python cli.py teach "<fact>"       teach the agent something new
    python cli.py run <image> [--goal "<what you want>"] [--no-memory] [--rebuild]
        turn a photo of your work into output; later frames edit the page instead of
        rebuilding it (--rebuild forces a fresh build). The goal is kept for later frames.
    python cli.py say "<instruction>"  change the current page from words alone
    python cli.py objects              list the produced parts you can edit one by one
    python cli.py edit <id> "<instruction>"   change exactly one part, e.g. edit nav "darker"
"""

import asyncio
import sys

from app import memory

USAGE = (
    'Usage: python cli.py load | ask "<question>" | teach "<fact>" '
    '| run <image> [--goal "<text>"] [--no-memory] [--rebuild] | say "<instruction>" '
    '| objects | edit <id> "<instruction>"'
)


def option(args, name):
    """Value after a --name flag, e.g. --goal "landing page"."""
    return args[args.index(name) + 1] if name in args[:-1] else None


async def main(args):
    command = args[0] if args else ""
    text = " ".join(args[1:])

    if command == "objects":
        from app import pipeline

        for scene, object_id, summary in pipeline.list_objects():
            print(f"[{scene}] {object_id:<16} {summary}")
    elif command == "edit" and len(args) >= 3:
        from app import pipeline

        record = await pipeline.edit_object(args[1], " ".join(args[2:]))
        print(f"Edited '{record['object']}'  timings (s): {record['timings']}")
        print(f"Output: {record['output']}")
    elif (command == "run" and len(args) >= 2) or (command == "say" and text):
        from app import pipeline

        if command == "run":
            record = await pipeline.run(
                args[1], goal=option(args, "--goal"),
                use_memory="--no-memory" not in args, rebuild="--rebuild" in args,
            )
        else:
            record = await pipeline.run(None, instruction=text)
        print(f"Scene: {record['scene']}  mode: {record['mode']}  timings (s): {record['timings']}")
        if record.get("goal"):
            print(f"  goal: {record['goal']}")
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
