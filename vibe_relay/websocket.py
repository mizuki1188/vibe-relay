"""Серверная сторона WebSocket (RFC 6455) на стандартной библиотеке. Только текст."""

from __future__ import annotations

import base64
import hashlib
import struct
import threading
from typing import Any, Mapping, Optional, Tuple

_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
MAX_MESSAGE = 64 * 1024  # клиент присылает только короткие сообщения
TEXT, BINARY, CLOSE, PING, PONG = 0x1, 0x2, 0x8, 0x9, 0xA


class Closed(Exception):
    """Соединение закрыто. code по RFC, для ответного кадра."""

    def __init__(self, code: int = 1000) -> None:
        super().__init__(code)
        self.code = code


def accept_key(headers: Mapping[str, str]) -> Optional[str]:
    """Значение Sec-WebSocket-Accept или None, если запрос не похож на WebSocket."""
    key = headers.get("Sec-WebSocket-Key", "").strip()
    tokens = [item.strip().lower() for item in headers.get("Connection", "").split(",")]
    if headers.get("Upgrade", "").lower() != "websocket" or "upgrade" not in tokens:
        return None
    if headers.get("Sec-WebSocket-Version") != "13":
        return None
    try:
        if len(base64.b64decode(key, validate=True)) != 16:
            return None
    except ValueError:
        return None
    return base64.b64encode(hashlib.sha1((key + _GUID).encode("ascii")).digest()).decode("ascii")


def frame(opcode: int, payload: bytes) -> bytes:
    size = len(payload)
    if size < 126:
        head = struct.pack("!BB", 0x80 | opcode, size)
    elif size < 65536:
        head = struct.pack("!BBH", 0x80 | opcode, 126, size)
    else:
        head = struct.pack("!BBQ", 0x80 | opcode, 127, size)
    return head + payload


class Connection:
    """Один клиент. Писать можно из разных потоков, читать из одного."""

    def __init__(self, reader: Any, writer: Any) -> None:
        self._reader = reader
        self._writer = writer
        self._lock = threading.Lock()
        self._closed = False

    def send(self, text: str) -> None:
        self._write(TEXT, text.encode("utf-8"))

    def ping(self) -> None:
        self._write(PING, b"")

    def close(self, code: int = 1000) -> None:
        try:
            self._write(CLOSE, struct.pack("!H", code))
        except OSError:
            pass

    def _write(self, opcode: int, payload: bytes) -> None:
        """Закрывающий кадр всегда последний и один, даже если закрывают сразу два потока."""
        with self._lock:
            if self._closed:
                raise BrokenPipeError("the WebSocket is closed")
            self._closed = opcode == CLOSE
            self._writer.write(frame(opcode, payload))
            self._writer.flush()

    def receive(self) -> str:
        """Следующее текстовое сообщение. На ping отвечает сам, на close бросает Closed."""
        message = b""
        started = False
        while True:
            final, opcode, payload = self._frame(MAX_MESSAGE - len(message))
            if opcode == PING:
                self._write(PONG, payload)
            elif opcode == PONG:
                continue
            elif opcode == CLOSE:
                raise Closed(struct.unpack("!H", payload[:2])[0] if len(payload) >= 2 else 1000)
            elif opcode in (TEXT, 0x0):
                if (opcode == TEXT) == started:
                    raise Closed(1002)  # продолжение без начала или новое сообщение внутри старого
                started = True
                message += payload
                if final:
                    try:
                        return message.decode("utf-8")
                    except UnicodeDecodeError:
                        raise Closed(1007) from None
            elif opcode == BINARY:
                raise Closed(1003)
            else:
                raise Closed(1002)

    def _frame(self, allowed: int) -> Tuple[bool, int, bytes]:
        first, second = self._read(2)
        if first & 0x70 or not second & 0x80:
            raise Closed(1002)  # расширений нет, а кадры клиента обязаны быть под маской
        opcode, size = first & 0x0F, second & 0x7F
        if opcode >= 0x8 and (size > 125 or not first & 0x80):
            raise Closed(1002)
        if size == 126:
            size = struct.unpack("!H", self._read(2))[0]
        elif size == 127:
            size = struct.unpack("!Q", self._read(8))[0]
        if size > max(allowed, 125):
            raise Closed(1009)
        mask = self._read(4)
        data = self._read(size)
        return bool(first & 0x80), opcode, bytes(byte ^ mask[index & 3] for index, byte in enumerate(data))

    def _read(self, size: int) -> bytes:
        data = self._reader.read(size) if size else b""
        if len(data) < size:
            raise Closed(1006)
        return bytes(data)
