"""Command line entry point.

    python cli.py load                 store the sample sources in Cognee
    python cli.py ask "<question>"     recall from memory
    python cli.py teach "<fact>"       teach the agent something new
"""

import asyncio
import sys

from app import memory

USAGE = 'Usage: python cli.py load | ask "<question>" | teach "<fact>"'


async def main(args):
    command = args[0] if args else ""
    text = " ".join(args[1:])

    if command == "load":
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
