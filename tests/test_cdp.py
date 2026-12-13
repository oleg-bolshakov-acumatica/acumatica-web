import asyncio
import base64
from hashlib import sha1
import json
import struct
import unittest

from acumatica_contract import OperationError, json_bytes
from acumatica_proxy.cdp import CDP, WEB_SOCKET_GUID, WebSocket


async def upgrade(reader, writer, *, valid=True):
    request = await reader.readuntil(b"\r\n\r\n")
    key = next(line.split(b":", 1)[1].strip() for line in request.splitlines()
               if line.lower().startswith(b"sec-websocket-key:"))
    accept = base64.b64encode(sha1(key + WEB_SOCKET_GUID).digest()) if valid else b"wrong"
    writer.write(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                 b"Sec-WebSocket-Accept: " + accept + b"\r\n\r\n")
    await writer.drain()


async def read_client_frame(reader):
    flags, length = await reader.readexactly(2)
    if not length & 128:
        raise ValueError("Expected a masked client frame.")
    length &= 127
    if length == 126:
        length = struct.unpack("!H", await reader.readexactly(2))[0]
    elif length == 127:
        length = struct.unpack("!Q", await reader.readexactly(8))[0]
    mask = await reader.readexactly(4)
    data = await reader.readexactly(length)
    return flags & 0x0F, bytes(value ^ mask[i % 4] for i, value in enumerate(data))


def frame(flags, data):
    if len(data) < 126:
        return bytes([flags, len(data)]) + data
    return bytes([flags, 126]) + struct.pack("!H", len(data)) + data


class ChromeTransportTests(unittest.IsolatedAsyncioTestCase):
    async def serve(self, handler):
        server = await asyncio.start_server(handler, "127.0.0.1", 0)
        self.addAsyncCleanup(server.wait_closed)
        self.addCleanup(server.close)
        return f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}/devtools/browser/test"

    async def test_multiplexed_commands_fragmentation_and_ping(self):
        pong = asyncio.get_running_loop().create_future()

        async def handler(reader, writer):
            try:
                await upgrade(reader, writer)
                commands = [json.loads((await read_client_frame(reader))[1]) for _ in range(2)]
                for command in reversed(commands):
                    response = json_bytes({"id": command["id"], "sessionId": command["sessionId"],
                                           "result": {"method": command["method"]}})
                    writer.write(frame(1, response[:12]) + frame(0x89, b"ping") + frame(0x80, response[12:]))
                    await writer.drain()
                    received = await read_client_frame(reader)
                    if received != (10, b"ping"):
                        pong.set_exception(ValueError("Expected a matching pong."))
                        return
                pong.set_result(True)
            finally:
                writer.close()

        endpoint = await self.serve(handler)
        client = CDP(await WebSocket.connect(endpoint, 2), 2, lambda *_: None)
        self.addAsyncCleanup(client.close)
        first, second = await asyncio.gather(client.call("first", session="one"),
                                             client.call("second", session="two"))
        self.assertEqual((first, second), ({"method": "first"}, {"method": "second"}))
        self.assertTrue(await asyncio.wait_for(pong, 2))

    async def test_invalid_upgrade(self):
        async def handler(reader, writer):
            try:
                await upgrade(reader, writer, valid=False)
            finally:
                writer.close()

        with self.assertRaisesRegex(OperationError, "upgrade response is invalid"):
            await WebSocket.connect(await self.serve(handler), 2)

    async def test_disconnect_completes_pending_command(self):
        async def handler(reader, writer):
            try:
                await upgrade(reader, writer)
                await read_client_frame(reader)
            finally:
                writer.close()

        endpoint = await self.serve(handler)
        client = CDP(await WebSocket.connect(endpoint, 2), 2, lambda *_: None)
        self.addAsyncCleanup(client.close)
        with self.assertRaises(OperationError) as error:
            await client.call("Target.getTargets")
        self.assertEqual(error.exception.details["code"], "chrome_disconnected")
