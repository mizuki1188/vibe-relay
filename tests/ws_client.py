"""Маленький клиент WebSocket для тестов: рукопожатие и кадры вручную."""

import base64
import json
import os
import socket
import struct


class WebSocketClient:
    def __init__(self, port, token="", host=None, origin=None, path="/ws/events", protocols=None, version="13"):
        self.socket = socket.create_connection(("127.0.0.1", port), timeout=15)
        key = base64.b64encode(os.urandom(16)).decode()
        protocols = protocols or ["vibe.v1", "bearer." + token]
        lines = ["GET %s HTTP/1.1" % path, "Host: %s" % (host or "127.0.0.1:%d" % port), "Upgrade: websocket",
                 "Connection: keep-alive, Upgrade", "Sec-WebSocket-Key: " + key, "Sec-WebSocket-Version: " + version,
                 "Sec-WebSocket-Protocol: " + ", ".join(protocols)]
        if origin:
            lines.append("Origin: " + origin)
        self.socket.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
        self.stream = self.socket.makefile("rb")
        self.status = int(self.stream.readline().split()[1])
        self.headers = {}
        while True:
            line = self.stream.readline().decode().strip()
            if not line:
                break
            name, _, value = line.partition(":")
            self.headers[name.lower()] = value.strip()

    def frame(self):
        first, second = self.stream.read(2)
        size = second & 0x7F
        if size == 126:
            size = struct.unpack("!H", self.stream.read(2))[0]
        elif size == 127:
            size = struct.unpack("!Q", self.stream.read(8))[0]
        return first & 0x0F, self.stream.read(size)

    def receive(self):
        """Следующее сообщение JSON; None, если сервер закрыл соединение."""
        while True:
            try:
                opcode, data = self.frame()
            except ValueError:
                return None
            if opcode == 0x1:
                return json.loads(data)
            if opcode == 0x8:
                return None

    def until(self, condition, limit=3000):
        """Читает до сообщения, которое подходит под условие. Возвращает все прочитанные."""
        seen = []
        for _ in range(limit):
            message = self.receive()
            if message is None:
                break
            seen.append(message)
            if condition(message):
                return seen
        raise AssertionError("не дождались, последние: %s" % [(m["kind"], str(m["data"])[:120]) for m in seen[-6:]])

    def send(self, opcode, payload, final=True, masked=True):
        mask = os.urandom(4)
        size = len(payload)
        head = bytes([(0x80 if final else 0) | opcode])
        bit = 0x80 if masked else 0
        if size < 126:
            head += bytes([bit | size])
        elif size < 65536:
            head += bytes([bit | 126]) + struct.pack("!H", size)
        else:
            head += bytes([bit | 127]) + struct.pack("!Q", size)
        body = bytes(byte ^ mask[i % 4] for i, byte in enumerate(payload)) if masked else payload
        self.socket.sendall(head + (mask if masked else b"") + body)

    def close(self):
        self.stream.close()
        self.socket.close()
