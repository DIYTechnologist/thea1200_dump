"""Read-only U-Boot version check and shared UART transport."""

import argparse
import contextlib
import datetime
import fcntl
import math
import re
import sys
import termios
import time
from pathlib import Path

import serial

PROMPT = b"redquark-six#"
CLEAR = b"\x15" * 4  # Fixed padding, never another Enter


def require(condition, message):
    if not condition:
        raise ValueError(message)


# Restrict the transport to command shapes used by the backup and diagnostics.
COMMAND = re.compile(
    r"version|usb (?:start|storage|dev|stop)|md\.b 4007fc00 40|"
    r"crc32 4007f800 [0-9a-f]+|"
    r"(?:sunxi_flash read|usb (?:read|write)) 4007f800 [0-9a-f]+ [0-9a-f]+"
)


class Console:
    def __init__(self, port, log, ending=b"\r", delay=0.01, quiet=0.15):
        require(ending in (b"\r", b"\n"), "Use a single CR or LF")
        require(math.isfinite(delay) and 0 <= delay <= 1, "Invalid pacing")
        self.port, self.log = port, log
        self.ending, self.delay, self.quiet = ending, delay, quiet
        self.ready = False

    def record(self, direction, data):
        timestamp = datetime.datetime.now(datetime.UTC).isoformat()
        print(timestamp, direction, repr(data), file=self.log, flush=True)
        if direction == "RX":
            print(data.decode("ascii", errors="backslashreplace"), end="", flush=True)

    def receive(self):
        data = self.port.read(max(1, self.port.in_waiting))
        if data:
            self.record("RX", data)
        return data

    def send(self, data):
        for byte in data:
            char = bytes([byte])
            require(self.port.write(char) == 1, "Short UART write")
            self.record("TX", char)
            time.sleep(self.delay)

    def collect(self):
        buf = bytearray()
        start = last = time.monotonic()
        while time.monotonic() - last < self.quiet:
            if data := self.receive():
                buf.extend(data)
                require(len(buf) < 65536, "Excess UART data")
                last = time.monotonic()
            require(time.monotonic() - start < 3, "UART never became idle")

        return bytes(buf)

    def settle(self):
        data = self.collect()
        require(not data, f"Unexpected UART data {data!r}")

    def wait(self, stage, timeout, echo=None):
        deadline = time.monotonic() + timeout
        buf = bytearray()
        while time.monotonic() < deadline:
            buf.extend(self.receive())
            require(len(buf) < 65536, "Excess UART output")
            if echo is not None:
                require(echo.startswith(buf), f"Bad echo {buf!r}, withholding Enter")
                if buf == echo:
                    return
            elif buf.endswith(b"\n" + PROMPT):
                require(buf.count(PROMPT) == 1, "Multiple prompts")
                self.settle()
                return bytes(buf[: -len(PROMPT)])
        raise TimeoutError(
            f"{stage} after {timeout}s, ending={self.ending!r}, "
            f"pace={self.delay}s, tail={bytes(buf[-256:])!r}. "
            "Check port ownership and TX log. No retry sent."
        )

    def sync(self):
        self.ready = False
        self.collect()  # Stale input is logged but cannot satisfy synchronization.
        self.lag = None
        # Ctrl-U clears the editing line without submitting an empty command.
        self.send(CLEAR)
        startup = self.collect()
        # A prior withheld Enter may leave a partially typed command.
        erased = re.fullmatch(rb" ?(?:\x08 \x08){1,256}", startup)
        # Vendor line editor erases N characters with N backspaces,
        # N spaces, then N backspaces. Require all three counts to match.
        grouped = re.fullmatch(rb" ?(\x08{1,256})( +)\1", startup)
        erased = erased or (grouped and len(grouped[1]) == len(grouped[2]))
        require(
            erased or startup in (b"", b"<INTERRUPT>\r\n" + PROMPT),
            f"Unexpected startup {startup!r}",
        )
        self.ready = True
        version(self)

    def command(self, command, timeout=10):
        require(self.ready, "No synchronized prompt")
        self.ready = False
        require(COMMAND.fullmatch(command), f"Unsupported command, nothing sent: {command!r}")
        self.settle()
        raw = command.encode("ascii")
        if self.lag is None:
            # A trailing space lets even a one-byte-delayed console echo the
            # complete command. Learn the timing only from the first version.
            require(command == "version", "Expected version for synchronization")
            self.send(raw + b" ")
            echo = self.collect()
            require(echo in (raw, raw + b" "), f"Bad startup echo {echo!r}, withholding Enter")
            self.lag = echo == raw
            print(f"\nUART echo appears {'one byte behind' if self.lag else 'immediate'}")
        else:
            self.send(raw + (b" " if self.lag else b""))
            self.wait(command + " echo", 3, raw)
            self.settle()
        self.send(self.ending)
        if self.lag:
            # Only advance a pending terminator if the space appeared exactly
            # as predicted. Ctrl-U cannot submit a second command.
            self.wait(command + " trailing space", 3, b" ")
            self.settle()
            self.send(CLEAR)
        reply = self.wait(command + " response", timeout)
        require(reply.startswith((b"\r", b"\n")), "Missing echo line break")
        body = reply.decode("ascii").strip()
        require(body, "Empty command response")
        self.ready = True
        return body


def version(console):
    body = console.command("version")
    require(
        re.fullmatch(
            r"U-Boot 2014\.07 \([^\r\n]+\) Allwinner Tech[ \t]*"
            r"(?:\r?\narm-[^\r\n]*gcc [^\r\n]+\r?\nGNU ld [^\r\n]+)?",
            body,
        ),
        f"Unexpected version {body!r}",
    )


def parser():
    p = argparse.ArgumentParser()
    p.add_argument("--port", default="/dev/ttyUSB0")
    p.add_argument("--ending", choices=["cr", "lf"], default="cr")
    p.add_argument("--pace-ms", type=float, default=10)
    return p


@contextlib.contextmanager
def connect(args):
    path = Path("uart-" + datetime.datetime.now(datetime.UTC).strftime("%Y%m%dT%H%M%S%fZ.log"))
    print(f"Opening {args.port} at 115200 8N1, log {path}")
    with (
        path.open("x") as log,
        serial.Serial(
            args.port,
            115200,
            timeout=0.02,
            write_timeout=1,
            exclusive=True,
            xonxoff=False,
            rtscts=False,
            dsrdtr=False,
        ) as port,
    ):
        fcntl.ioctl(port.fileno(), termios.TIOCEXCL)
        try:
            console = Console(
                port, log, b"\r" if args.ending == "cr" else b"\n", args.pace_ms / 1000
            )
            console.sync()
            yield console
        finally:
            fcntl.ioctl(port.fileno(), termios.TIOCNXCL)


def run(main):
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("\nStopped. Check for an outstanding command before reconnecting.")
    except (OSError, ValueError, EOFError) as exc:
        sys.exit(f"\nStopped: {exc}")


def main():
    with connect(parser().parse_args()) as console:
        version(console)
        print("\nTwo version replies verified.")


if __name__ == "__main__":
    run(main)
