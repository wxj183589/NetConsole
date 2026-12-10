"""Readable transcript projection. Raw ordered events remain the authority."""

from __future__ import annotations

import re
from collections import deque
from io import StringIO
from itertools import groupby

PROMPT = re.compile(
    r"^(?P<prompt><[^<>\r\n]{1,160}>|\[[^\[\]\r\n]{1,160}\]|[\w.@:/~-]+[#$>])\s*(?P<command>.*)$"
)
PAGER = re.compile(r"^\s*-{2,}\s*More\s*-{2,}\s*$", re.I)
SGR = re.compile(r"\x1b\[[0-9;]*m")
DEFAULT_STYLE = ("39", "49", ())


class InputEditor:
    def __init__(self):
        self.reset()

    def reset(self):
        self.line = ""
        self.cursor = 0
        self.escape = ""
        self.uncertain = False
        self.last_cr = False

    def feed(self, data):
        commands = []
        for char in data:
            if self.escape:
                self.escape += char
                if len(self.escape) == 2 and char in "[O":
                    continue
                if len(self.escape) >= 3 and "@" <= char <= "~":
                    code = self.escape[2:]
                    if code == "D":
                        self.cursor = max(0, self.cursor - 1)
                    elif code == "C":
                        self.cursor = min(len(self.line), self.cursor + 1)
                    elif code in {"H", "1~"}:
                        self.cursor = 0
                    elif code in {"F", "4~"}:
                        self.cursor = len(self.line)
                    elif code == "3~":
                        self.line = (
                            self.line[: self.cursor] + self.line[self.cursor + 1 :]
                        )
                    else:
                        self.uncertain = True
                    self.escape = ""
                elif len(self.escape) > 32:
                    self.escape = ""
                    self.uncertain = True
                continue
            if char == "\x1b":
                self.escape = char
            elif char == "\n" and self.last_cr:
                self.last_cr = False
            elif char in "\r\n":
                commands.append((self.line, not self.uncertain))
                self.line, self.cursor, self.uncertain = "", 0, False
                self.last_cr = char == "\r"
            elif char in "\x08\x7f":
                if self.cursor:
                    self.line = self.line[: self.cursor - 1] + self.line[self.cursor :]
                    self.cursor -= 1
            elif char == "\x15":
                self.line, self.cursor = self.line[self.cursor :], 0
            elif char == "\x17":
                prefix = re.sub(r"\S+\s*$", "", self.line[: self.cursor])
                self.line, self.cursor = prefix + self.line[self.cursor :], len(prefix)
            elif char in "\x03\x04":
                self.line, self.cursor, self.uncertain = "", 0, False
            elif char == "\t":
                self.uncertain = True
            elif char >= " ":
                self.last_cr = False
                # A pager continuation is commonly sent as a bare space. Keep
                # it out of the next command without changing normal editing.
                if not char.isspace() and not self.line.strip():
                    self.line, self.cursor = "", 0
                self.line = self.line[: self.cursor] + char + self.line[self.cursor :]
                self.cursor += 1
        return commands


class InteractiveOutputCleaner:
    """Project device echo/pager control sequences without losing cursor edits."""

    def __init__(self) -> None:
        self._stream = StringIO()
        self._transcript = Transcript(self._stream)

    def feed(self, data: object) -> str:
        before = self._stream.tell()
        self._transcript.output(str(data or ""))
        return self._stream.getvalue()[before:]

    def flush(self) -> str:
        before = self._stream.tell()
        self._transcript.finish()
        return self._stream.getvalue()[before:]


class Transcript:
    def __init__(self, stream, *, retain_color=False, remove_pagers=False):
        self.stream = stream
        self.editor = InputEditor()
        self.pending = deque()
        self.line = []
        self.colors = [] if retain_color else None
        self.foreground, self.background, _ = DEFAULT_STYLE
        self.attributes = set()
        self.style = DEFAULT_STYLE
        self.cursor = 0
        self.escape = ""
        self.prompt = ""
        self.blank = False
        self.last_prompt = ""
        self.pagers = 0
        self.remove_pagers = remove_pagers
        self.uncertain_commands = 0
        self.draft_echo = ""
        self.pager_active = False

    def event(self, event):
        kind, data = event.get("event_type"), str(event.get("data") or "")
        if kind == "COMMAND":
            command = data
            reliable = bool(event.get("reliable", True))
            if command.strip() or not reliable:
                self.pending.append((command, reliable))
        elif kind in {"INPUT", "COMMAND_INPUT"}:
            # A pager's continuation is an interaction control, not a command.
            if self.pager_active or PAGER.search("".join(self.line)):
                self.pagers += 1
                return
            for command, reliable in self.editor.feed(data):
                text = "".join(self.line).rstrip()
                match = PROMPT.match(text)
                if match:
                    self.prompt = match["prompt"]
                    if not match["command"]:
                        self.line, self.cursor = [], 0
                        if self.colors is not None:
                            self.colors.clear()
                if command.strip() or not reliable:
                    self.pending.append((command, reliable))
                if self.draft_echo and (command.strip() or not reliable):
                    if not reliable:
                        self.pending[-1] = (self.draft_echo, True)
                    self.draft_echo = ""
        elif kind in {"OUTPUT", "TERMINAL_OUTPUT"}:
            self.output(data)

    def output(self, data):
        if self.pager_active and data:
            self._flush_pager_prompt()
        for char in data:
            if self.escape:
                self.escape += char
                if self.escape.startswith("\x1b]"):
                    if char == "\x07" or self.escape.endswith("\x1b\\"):
                        self.escape = ""
                elif len(self.escape) >= 3 and "@" <= char <= "~":
                    seq = self.escape[2:]
                    amount = (
                        int(seq[:-1] or "1")
                        if seq[:-1].isdigit() or not seq[:-1]
                        else 1
                    )
                    if char == "K":
                        if seq == "2K":
                            self.line = []
                            if self.colors is not None:
                                self.colors.clear()
                        elif seq == "1K":
                            self.line[: self.cursor] = [" "] * min(
                                self.cursor, len(self.line)
                            )
                            if self.colors is not None:
                                self.colors[: self.cursor] = [DEFAULT_STYLE] * min(self.cursor, len(self.line))
                        else:
                            self.line = self.line[: self.cursor]
                            if self.colors is not None:
                                del self.colors[self.cursor :]
                    elif char == "m" and self.colors is not None:
                        self._color(seq[:-1])
                    elif char == "D":
                        self.cursor = max(0, self.cursor - amount)
                    elif char == "C":
                        self.cursor = min(65536, self.cursor + amount)
                    elif char == "G":
                        self.cursor = max(0, amount - 1)
                    self.escape = ""
                elif len(self.escape) > 4096:
                    self.escape = ""
                continue
            if char == "\x1b":
                self.escape = char
            elif char == "\r":
                self.cursor = 0
            elif char == "\n":
                self.flush_line()
            elif char in "\b\x7f":
                self.cursor = max(0, self.cursor - 1)
            elif char == "\t":
                self._put(" " * (8 - self.cursor % 8))
            elif char >= " ":
                self._put(char)
                if len(self.line) <= 128 and PAGER.search("".join(self.line)):
                    self.pager_active = True
            if self.cursor > 65536:
                self.flush_line()

    def _put(self, text):
        for char in text:
            if self.cursor >= len(self.line):
                if self.colors is not None:
                    self.colors.extend([DEFAULT_STYLE] * (self.cursor - len(self.line) + 1))
                self.line.extend([" "] * (self.cursor - len(self.line) + 1))
            self.line[self.cursor] = char
            if self.colors is not None:
                self.colors[self.cursor] = self.style
            self.cursor += 1

    def _color(self, values):
        codes = iter(values.split(";"))
        for value in codes:
            if value == "0" or not value:
                self.foreground, self.background, _ = DEFAULT_STYLE
                self.attributes.clear()
            elif value.isascii() and value.isdigit() and len(value) <= 3:
                code = int(value)
                if code in {38, 48, 58}:
                    mode = next(codes, "")
                    size = {"2": 3, "5": 1}.get(mode, 0)
                    channels = [next(codes, "") for _ in range(size)]
                    if code != 58 and size and all(
                        part.isascii() and part.isdigit() and len(part) <= 3
                        and int(part) <= 255 for part in channels
                    ):
                        color = ";".join([str(code), mode, *channels])
                        if code == 38:
                            self.foreground = color
                        else:
                            self.background = color
                elif 30 <= code <= 37 or code == 39 or 90 <= code <= 97:
                    self.foreground = str(code)
                elif 40 <= code <= 47 or code == 49 or 100 <= code <= 107:
                    self.background = str(code)
                elif code in {1, 2, 3, 4, 7, 8, 9}:
                    self.attributes.add(code)
                else:
                    self.attributes.difference_update({
                        22: (1, 2), 23: (3,), 24: (4,), 27: (7,), 28: (8,), 29: (9,),
                    }.get(code, ()))
        self.style = (self.foreground, self.background, tuple(sorted(self.attributes)))

    def _write(self, text, colors=None):
        if not text.strip():
            if not self.blank:
                self.stream.write("\n")
            self.blank = True
            return
        self.blank = False
        text = text.rstrip()
        if colors and any(color != DEFAULT_STYLE for color in colors):
            index = 0
            for (foreground, background, attributes), group in groupby(colors[: len(text)]):
                end = index + sum(1 for _ in group)
                codes = ";".join(["0", foreground, background, *map(str, attributes)])
                self.stream.write(f"\x1b[{codes}m{text[index:end]}")
                index = end
            self.stream.write(f"\x1b[0m{text[index:]}\n")
        else:
            self.stream.write(text + "\n")

    def flush_line(self):
        text = "".join(self.line).rstrip()
        colors = self.colors
        if colors is not None:
            self.colors = []
        self.line, self.cursor = [], 0
        if PAGER.search(text):
            self.pagers += 1
            if not self.remove_pagers:
                self._write(text, colors)
            self.pager_active = True
            return
        self.pager_active = False
        match = PROMPT.match(text)
        if match:
            self.prompt = match["prompt"]
            if (
                match["command"]
                and not self.pending
                and (self.editor.line or self.editor.uncertain)
            ):
                # Redraws from Tab/history before Enter are edit states, not executions.
                self.draft_echo = match["command"]
                return
        if self.pending:
            command, reliable = self.pending[0]
            echo = match["command"] if match else text.strip()
            if echo and (
                (not reliable and match is not None)
                or (reliable and echo.strip() == command.strip())
            ):
                self.pending.popleft()
                command_line = f"{self.prompt} {echo}".lstrip()
                self._write(command_line, colors if command_line == text else None)
                self.last_prompt = ""
                return
            if match and not match["command"]:
                self.pending.popleft()
                if reliable:
                    self._write(f"{self.prompt} {command}")
                else:
                    self.uncertain_commands += 1
                    self._write("[命令无法可靠还原：历史/补全未返回完整回显]")
            elif not match:
                self.pending.popleft()
                if reliable:
                    self._write(f"{self.prompt} {command}".lstrip())
                else:
                    self.uncertain_commands += 1
                    self._write("[命令无法可靠还原：历史/补全未返回完整回显]")
        if match and not match["command"]:
            # Coalesce only adjacent empty prompts, never executed commands/output.
            if text == self.last_prompt:
                return
            self.last_prompt = text
        elif text.strip():
            self.last_prompt = ""
        self._write(text, colors)

    def _flush_pager_prompt(self):
        if not self.pager_active:
            return
        if self.line:
            text = "".join(self.line).rstrip()
            colors = self.colors
            if colors is not None:
                self.colors = []
            self.line, self.cursor = [], 0
            if not self.remove_pagers:
                self._write(text, colors)
        self.pager_active = False

    def finish(self):
        if self.line:
            self.flush_line()
        while self.pending:
            command, reliable = self.pending.popleft()
            if reliable:
                self._write(f"{self.prompt} {command}".lstrip())
            else:
                self.uncertain_commands += 1
                self._write("[命令无法可靠还原：历史/补全未返回完整回显]")


def render_events(events, destination, *, retain_color=False, remove_pagers=False):
    transcript = Transcript(
        destination, retain_color=retain_color, remove_pagers=remove_pagers
    )
    for event in events:
        transcript.event(event)
    transcript.finish()
    return {
        "uncertain_commands": transcript.uncertain_commands,
        "pagers_removed": transcript.pagers,
    }


def render_colored_preview(events, limit=1_000_000):
    class PreviewFull(Exception):
        pass

    class PreviewBuffer(StringIO):
        def write(self, value):
            remaining = limit - self.tell()
            if len(value) > remaining:
                if not value.startswith("\x1b["):
                    super().write(value[:remaining])
                raise PreviewFull
            return super().write(value)

    with PreviewBuffer() as stream:
        try:
            render_events(events, stream, retain_color=True)
        except PreviewFull:
            return stream.getvalue(), True
        return stream.getvalue(), False


def search_transcript(events, keyword, ordinal, cancelled, *, count_all=True):
    pattern = re.compile(re.escape(keyword), re.IGNORECASE)
    tail = ""
    offset = 0
    consumed = 0
    total = 0
    selected = None

    class SearchComplete(Exception):
        pass

    class SearchBuffer:
        def write(self, value):
            nonlocal tail, offset, consumed, total, selected
            plain = SGR.sub("", value)
            text = tail + plain
            start = offset - len(tail)
            for match in pattern.finditer(text, max(0, consumed - start)):
                if match.end() <= len(tail):
                    continue
                total += 1
                consumed = start + match.end()
                if total == ordinal:
                    left = max(0, match.start() - 160)
                    right = min(len(text), match.end() + 160)
                    selected = {
                        "text": text[left:right],
                        "start": match.start() - left,
                        "length": len(match.group()),
                        "offset": start + match.start(),
                    }
                    if not count_all:
                        raise SearchComplete
            offset += len(plain)
            tail = text[-(len(keyword) + 159):]

    transcript = Transcript(SearchBuffer())
    try:
        for event in events:
            if cancelled.is_set():
                return None
            transcript.event(event)
        transcript.finish()
    except SearchComplete:
        pass
    return {"total": total, "match": selected}
