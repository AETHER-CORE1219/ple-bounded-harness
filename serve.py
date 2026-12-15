# SPDX-License-Identifier: Apache-2.0
"""Read a PLE v1 task and handle supported literal deliverables over the relay."""

import asyncio
import base64
import json
import os
from pathlib import PurePosixPath
import re

from websockets.asyncio.server import serve

from poc import protocol_result


FILE_HEADER = re.compile(
    r"\A(?:create|write|save) (?:a |the )?(?:text )?file(?: named| called| at)? "
    r"\x60(?P<path>[^\x60\r\n]+)\x60"
    r"(?: in (?:the )?current working directory(?: \(\x60(?P<directory>[^\x60\r\n]+)\x60\))?)?"
    r"(?: whose (?:entire )?contents? (?:is|are)| with(?: the following)?(?: literal)? contents?)"
    r"(?P<single> (?:the |a )?single line)?[ \t]*:(?:[ \t]*\n(?:[ \t]*\n)?|[ \t]+)",
    re.IGNORECASE,
)
FENCED_CONTENT = re.compile(
    r"\A\x60{3}[\w+-]*\n(?P<content>.*?)^\x60{3}[ \t]*(?=\n|\Z)", re.DOTALL | re.MULTILINE
)
FILE_SUFFIX = re.compile(
    r"\s*(?:Do not create any other files\.\s*)?"
    r"(?:(?:When the file exists,\s*)?(?:reply|respond) with(?: the word)? "
    r"(?P<reply>[A-Za-z0-9_-]+)(?: and stop)?\.?)?\s*\Z",
    re.IGNORECASE,
)
PATH_COMPONENT = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_. -]{0,79}")
MAX_LITERAL_BYTES = 64 * 1024


def relative_path(raw, workdir):
    """Keep requests within the evaluator's announced workdir lexically."""
    if len(raw) > 240 or "\\" in raw or not isinstance(workdir, str):
        return None
    root = PurePosixPath(workdir)
    path_parts = raw.split("/")
    if raw.startswith("/"):
        prefix = list(root.parts[1:])
        if not root.is_absolute() or path_parts[1:len(prefix) + 1] != prefix:
            return None
        path_parts = path_parts[len(prefix) + 1:]
    if not path_parts or any(not PATH_COMPONENT.fullmatch(part) for part in path_parts):
        return None
    return "/".join(path_parts)


def literal_file_task(task):
    prompt = task.get("instruction")
    if not isinstance(prompt, str) or len(prompt) > MAX_LITERAL_BYTES:
        return None
    prompt = prompt.replace("\r\n", "\n")
    header = FILE_HEADER.match(prompt)
    if not header:
        return None
    workdir = task.get("workdir")
    if header["directory"] and header["directory"] != workdir:
        return None
    path = relative_path(header["path"], workdir)
    body = prompt[header.end():]
    if header["single"]:
        line, _, suffix = body.partition("\n")
        content = line + "\n"
    else:
        fence = FENCED_CONTENT.match(body)
        if not fence:
            return None
        content, suffix = fence["content"], body[fence.end():]
    ending = FILE_SUFFIX.fullmatch(suffix)
    if not path or not ending:
        return None
    payload = content.encode("utf-8")
    limits = task.get("limits")
    limit = limits.get("max_write_bytes") if isinstance(limits, dict) else None
    if len(payload) > MAX_LITERAL_BYTES or (type(limit) is int and len(payload) > limit):
        return None
    return path, payload, ending["reply"]


class RelayError(Exception):
    """An evaluator failure or mismatched response."""


class TaskCancelled(Exception):
    """The evaluator cancelled before a deliverable could be confirmed."""


async def relay(conn, kind, request_id, path, **fields):
    await conn.send(json.dumps({"type": kind, "id": request_id, "path": path, **fields}))
    raw = await asyncio.wait_for(conn.recv(), timeout=65)
    if not isinstance(raw, str):
        raise RelayError
    reply = json.loads(raw)
    if isinstance(reply, dict) and reply.get("type") == "cancel":
        raise TaskCancelled
    if (
        not isinstance(reply, dict) or reply.get("type") != "result"
        or reply.get("id") != request_id or reply.get("ok") is not True
    ):
        raise RelayError
    return reply


async def create_file(conn, path, payload, response):
    encoded = base64.b64encode(payload).decode("ascii")
    written = await relay(conn, "write_file", "write-deliverable", path, content_b64=encoded, append=False)
    if written.get("size") != len(payload):
        raise RelayError
    readback = await relay(conn, "read_file", "verify-deliverable", path)
    if readback.get("truncated", False) or readback.get("content_b64") != encoded:
        raise RelayError
    return response or f"Wrote and verified {path}"


async def handler(conn):
    try:
        raw = await conn.recv()
        task = json.loads(raw) if isinstance(raw, str) else None
        if not isinstance(task, dict) or task.get("type") != "task" or task.get("protocol") != 1:
            answer = {"type": "error", "message": "unsupported_protocol"}
        else:
            file_task = literal_file_task(task)
            if file_task:
                final = await create_file(conn, *file_task)
                answer = {"type": "done", "final_message": final}
            else:
                answer = protocol_result(task)
    except TaskCancelled:
        answer = {"type": "done", "final_message": "Task cancelled before output verification"}
    except (RelayError, TimeoutError):
        answer = {"type": "error", "message": "file_delivery_could_not_be_verified"}
    except (ValueError, ArithmeticError):
        answer = {"type": "error", "message": "invalid_task_or_result"}
    await conn.send(json.dumps(answer, ensure_ascii=False))


async def main():
    async with serve(
        handler, "0.0.0.0", int(os.environ.get("PORT", "8000")),
        ping_interval=None, max_size=16 * 1024 * 1024,
    ):
        await asyncio.Future()


if __name__ == "__main__":
    asyncio.run(main())
