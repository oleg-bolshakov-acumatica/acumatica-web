import asyncio
import base64
from hashlib import sha1
import secrets
import struct
from time import perf_counter
from urllib.parse import urlsplit

from acumatica_contract import OperationError, decode_json, json_bytes
from . import metrics


MAX_FRAME = 4 * 1024 * 1024
WEB_SOCKET_GUID = b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class WebSocket:
    def __init__(self, reader, writer):
        self.reader, self.writer = reader, writer

    @classmethod
    async def connect(cls, endpoint, timeout):
        url = urlsplit(endpoint)
        if (url.scheme != "ws" or url.hostname != "127.0.0.1" or not url.port
                or not url.path.startswith("/devtools/browser/") or url.query or url.fragment):
            raise OperationError("invalid_debug_endpoint", "Expected a local Chrome browser WebSocket.")
        writer = None
        try:
            async with asyncio.timeout(timeout):
                reader, writer = await asyncio.open_connection(url.hostname, url.port, limit=16384)
                key = base64.b64encode(secrets.token_bytes(16))
                writer.write(b"GET " + url.path.encode("ascii") + b" HTTP/1.1\r\n"
                             + f"Host: {url.hostname}:{url.port}\r\n".encode()
                             + b"Upgrade: websocket\r\nConnection: Upgrade\r\n"
                             + b"Sec-WebSocket-Version: 13\r\nSec-WebSocket-Key: " + key + b"\r\n\r\n")
                await writer.drain()
                lines = (await reader.readuntil(b"\r\n\r\n")).split(b"\r\n")[:-2]
                status = lines[0].split(b" ", 2)
                if len(status) < 2 or status[1] != b"101":
                    rejected = status[1:2] in ([b"401"], [b"403"])
                    raise OperationError("debug_connection_denied" if rejected else "debug_upgrade_failed",
                                         "Chrome rejected the WebSocket upgrade.")
                headers = {}
                for line in lines[1:]:
                    name, value = line.split(b":", 1)
                    headers[name.lower()] = value.strip()
                expected = base64.b64encode(sha1(key + WEB_SOCKET_GUID).digest())
                if (headers.get(b"upgrade", b"").lower() != b"websocket"
                        or b"upgrade" not in [part.strip() for part in headers.get(b"connection", b"").lower().split(b",")]
                        or headers.get(b"sec-websocket-accept") != expected
                        or b"sec-websocket-extensions" in headers or b"sec-websocket-protocol" in headers):
                    raise OperationError("debug_upgrade_failed", "The WebSocket upgrade response is invalid.")
                return cls(reader, writer)
        except BaseException:
            if writer is not None:
                writer.close()
            raise

    async def send(self, opcode, data):
        mask = secrets.token_bytes(4)
        length = len(data)
        if length < 126:
            size = bytes([0x80 | length])
        elif length <= 65535:
            size = b"\xfe" + struct.pack("!H", length)
        else:
            size = b"\xff" + struct.pack("!Q", length)
        masked = bytes(value ^ mask[i % 4] for i, value in enumerate(data))
        self.writer.write(bytes([0x80 | opcode]) + size + mask + masked)
        await self.writer.drain()

    async def receive(self):
        message = bytearray()
        fragmented = False
        while True:
            flags, length = await self.reader.readexactly(2)
            final, opcode = bool(flags & 0x80), flags & 0x0F
            if flags & 0x70 or length & 0x80:
                raise ValueError("Invalid server WebSocket frame.")
            if opcode >= 8 and (not final or length > 125):
                raise ValueError("Invalid control frame.")
            if length == 126:
                length = struct.unpack("!H", await self.reader.readexactly(2))[0]
                if length < 126:
                    raise ValueError("Nonminimal WebSocket frame length.")
            elif length == 127:
                length = struct.unpack("!Q", await self.reader.readexactly(8))[0]
                if length < 65536:
                    raise ValueError("Nonminimal WebSocket frame length.")
            if length > MAX_FRAME or (opcode < 8 and len(message) + length > MAX_FRAME):
                raise ValueError("WebSocket message exceeds the configured limit.")
            data = await self.reader.readexactly(length)
            if opcode == 8:
                if len(data) == 1:
                    raise ValueError("Invalid close payload.")
                await self.send(8, data)
                raise EOFError("Chrome closed the connection.")
            if opcode == 9:
                await self.send(10, data)
            elif opcode != 10:
                if opcode != (0 if fragmented else 1):
                    raise ValueError("Unexpected WebSocket data frame.")
                message.extend(data)
                fragmented = True
                if final:
                    return decode_json(message)

    def close(self):
        self.writer.close()


class CDP:
    def __init__(self, socket, timeout, on_event):
        self.socket, self.timeout, self.on_event = socket, timeout, on_event
        self.next_id = 0
        self.pending = {}
        self.reader = asyncio.create_task(self._read())

    @property
    def connected(self):
        return not self.reader.done() and not self.socket.writer.is_closing()

    async def _read(self):
        try:
            while True:
                message = await self.socket.receive()
                if not isinstance(message, dict):
                    raise ValueError("Invalid CDP response.")
                if "id" not in message:
                    self.on_event(message.get("sessionId"), message.get("method"), message.get("params", {}))
                    continue
                command = self.pending.get(message["id"])
                if command is not None and not command[1].done():
                    session_id, future = command
                    if message.get("sessionId") != session_id:
                        raise ValueError("Unexpected CDP response session.")
                    if "error" in message:
                        future.set_exception(OperationError("cdp_command_failed", "Chrome rejected a CDP command."))
                    else:
                        future.set_result(message.get("result", {}))
        except (OSError, EOFError, ValueError, TypeError, RecursionError):
            pass
        finally:
            self.socket.close()
            for _, future in self.pending.values():
                if not future.done():
                    future.set_exception(OperationError(
                        "chrome_disconnected", "Chrome disconnected. Refresh site discovery.", "unknown"))

    async def call(self, method, params=None, *, session=None):
        if not self.connected:
            raise OperationError("chrome_disconnected", "Chrome disconnected. Refresh site discovery.")
        self.next_id += 1
        command_id = self.next_id
        command = {"id": command_id, "method": method, "params": params or {}}
        if session is not None:
            command["sessionId"] = session
        future = asyncio.get_running_loop().create_future()
        self.pending[command_id] = (session, future)
        start = perf_counter()
        metrics.add("cdp_calls")
        try:
            async with asyncio.timeout(self.timeout):
                await self.socket.send(1, json_bytes(command))
                return await future
        except TimeoutError as error:
            raise OperationError("chrome_timeout", "Chrome did not answer the CDP command.", "unknown") from error
        except OSError as error:
            raise OperationError("chrome_disconnected", "Chrome disconnected during the command.", "unknown") from error
        finally:
            metrics.elapsed("cdp_wait_ms", start)
            self.pending.pop(command_id, None)
            if future.done() and not future.cancelled():
                future.exception()
            elif not future.done():
                future.cancel()

    async def close(self):
        self.reader.cancel()
        await asyncio.gather(self.reader, return_exceptions=True)
        self.socket.close()
