# SPDX-License-Identifier: Apache-2.0
"""Exercise the WebSocket protocol against an in-memory task-file relay."""

import asyncio
import base64
import json
import unittest

from websockets.asyncio.client import connect
from websockets.asyncio.server import serve

from serve import handler, literal_file_task


def task(instruction, **fields):
    return {"type": "task", "protocol": 1, "instruction": instruction, "workdir": "/work", **fields}


class FileTaskTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.server = await self.enterAsyncContext(serve(handler, "127.0.0.1", 0, ping_interval=None))
        self.url = f"ws://127.0.0.1:{self.server.sockets[0].getsockname()[1]}"

    async def frame(self, ws):
        return json.loads(await asyncio.wait_for(ws.recv(), timeout=3))

    async def file_roundtrip(self, message, path, expected, confirmation):
        async with connect(self.url) as ws:
            await ws.send(json.dumps(message))
            write = await self.frame(ws)
            self.assertEqual((write["type"], write["path"], write["append"]), ("write_file", path, False))
            stored = base64.b64decode(write["content_b64"], validate=True)
            self.assertEqual(stored, expected)
            await ws.send(json.dumps({"type": "result", "id": write["id"], "ok": True, "size": len(stored)}))
            read = await self.frame(ws)
            self.assertEqual((read["type"], read["path"]), ("read_file", path))
            self.assertNotEqual(read["id"], write["id"])
            await ws.send(json.dumps({
                "type": "result", "id": read["id"], "ok": True, "truncated": False,
                "content_b64": base64.b64encode(stored).decode(),
            }))
            self.assertEqual(await self.frame(ws), {"type": "done", "final_message": confirmation})

    async def test_literal_line_and_requested_confirmation(self):
        prompt = (
            "Write a text file called \x60out/inspection.txt\x60 in the current working directory (\x60/work\x60)"
            " whose entire content is the single line:\n\n  Inspection complete\n\n"
            "Do not create any other files. When the file exists, reply with the word verified and stop."
        )
        await self.file_roundtrip(
            task(prompt), "out/inspection.txt", b"  Inspection complete\n", "verified",
        )

    async def test_nested_absolute_path_and_multiline_unicode(self):
        prompt = "Save the file at \x60/work/reports/example.md\x60 with literal content:\n\x60\x60\x60md\n# Note\n\n20 \u00b0C\n\x60\x60\x60"
        await self.file_roundtrip(
            task(prompt), "reports/example.md", "# Note\n\n20 \u00b0C\n".encode(),
            "Wrote and verified reports/example.md",
        )

    async def test_invalid_write_result_cannot_claim_success(self):
        async with connect(self.url) as ws:
            await ws.send(json.dumps(task("Create a file named \x60status.txt\x60 whose content is a single line:\nReady")))
            write = await self.frame(ws)
            await ws.send(json.dumps({"type": "result", "id": write["id"], "ok": False}))
            self.assertEqual((await self.frame(ws))["type"], "error")

    async def test_same_size_readback_with_different_bytes_fails(self):
        async with connect(self.url) as ws:
            await ws.send(json.dumps(task("Create a file named \x60status.txt\x60 whose content is a single line:\nReady")))
            write = await self.frame(ws)
            await ws.send(json.dumps({"type": "result", "id": write["id"], "ok": True, "size": 6}))
            read = await self.frame(ws)
            await ws.send(json.dumps({
                "type": "result", "id": read["id"], "ok": True,
                "content_b64": base64.b64encode(b"Wrong\n").decode(),
            }))
            self.assertEqual((await self.frame(ws))["type"], "error")

    async def test_rejects_paths_outside_workspace_and_oversized_content(self):
        for path in ("../out.txt", "/work-other/out.txt", "other/../../out.txt", ".git/extra", "out\\data.txt"):
            with self.subTest(path=path):
                self.assertIsNone(literal_file_task(task(f"Create a file at \x60{path}\x60 with content:\n\x60\x60\x60\ntext\n\x60\x60\x60")))
        self.assertIsNone(literal_file_task(task(
            "Create a file at \x60output.txt\x60 with content:\n\x60\x60\x60\ntext\n\x60\x60\x60",
            limits={"max_write_bytes": 2},
        )))

    async def test_unstructured_instruction_abstains_without_tool_calls(self):
        async with connect(self.url) as ws:
            await ws.send(json.dumps(task("Inspect project drawings and produce a deliverable.")))
            self.assertEqual(await self.frame(ws), {"type": "done", "final_message": "unsupported_input"})


if __name__ == "__main__":
    unittest.main()
