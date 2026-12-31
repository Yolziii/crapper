"""Which source lines a program with a PDB runs, on 64-bit Windows.

The program runs under this debugger. dbghelp.dll, a part of Windows, gives all addresses of each source line:
a line of a generic function has some for each of its copies. Each address gets a breakpoint. A breakpoint
that is reached is noted and taken away, so the run is hardly slower. It needs no special build and no other
program.

A line can have more addresses in one function, and not all of them belong to what the line says: the last
`return` can also have the end of the function, which every call reaches. So the first address decides.
A `defer` or an `errdefer` of Zig is different: it has a copy at each exit of its block, and each copy is what
the line says.
"""

import ctypes as C
import ctypes.wintypes as W
import linecache
import subprocess
from pathlib import Path

from crapper.line_hits import LineHits

_KERNEL = C.WinDLL("kernel32", use_last_error=True)
_HELP = C.WinDLL("dbghelp", use_last_error=True)

_DEBUG_ONLY_THIS_PROCESS = 0x2
_HANDLED = 0x00010002
_NOT_HANDLED = 0x80010001
_BREAKPOINT = 0x80000003
_EXCEPTION, _CREATE_PROCESS, _EXIT_PROCESS, _LOAD_DLL = 1, 3, 5, 6
_INFINITE = 0xFFFFFFFF
_THREAD_ACCESS = 0x1A  # suspend, get and set the context
_CONTEXT_SIZE, _CONTEXT_FLAGS, _CONTEXT_RIP, _CONTEXT_CONTROL = 1232, 0x30, 0xF8, 0x100001
_LOAD_LINES = 0x10


class _Event(C.Structure):
    """DEBUG_EVENT; `words` is its union."""

    _fields_ = [
        ("code", W.DWORD),
        ("pid", W.DWORD),
        ("tid", W.DWORD),
        ("padding", W.DWORD),
        ("words", C.c_uint64 * 20),
    ]


class _Line(C.Structure):
    """SRCCODEINFOW"""

    _fields_ = [
        ("size", W.DWORD),
        ("key", C.c_void_p),
        ("base", C.c_uint64),
        ("object", C.c_wchar * 261),
        ("file", C.c_wchar * 261),
        ("line", W.DWORD),
        ("address", C.c_uint64),
    ]


class _Symbol(C.Structure):
    """SYMBOL_INFOW"""

    _fields_ = [
        ("size", W.DWORD),
        ("type", W.DWORD),
        ("reserved", C.c_uint64 * 2),
        ("index", W.DWORD),
        ("length", W.DWORD),
        ("base", C.c_uint64),
        ("flags", W.DWORD),
        ("value", C.c_uint64),
        ("address", C.c_uint64),
        ("register", W.DWORD),
        ("scope", W.DWORD),
        ("tag", W.DWORD),
        ("name_length", W.DWORD),
        ("name_space", W.DWORD),
        ("name", C.c_wchar * 1),
    ]


_LINE_CALLBACK = C.WINFUNCTYPE(W.BOOL, C.POINTER(_Line), C.c_void_p)


def _declare(library, name: str, result, *arguments):
    function = getattr(library, name)
    function.restype = result
    function.argtypes = arguments
    return function


_wait = _declare(_KERNEL, "WaitForDebugEvent", W.BOOL, C.POINTER(_Event), W.DWORD)
_continue = _declare(_KERNEL, "ContinueDebugEvent", W.BOOL, W.DWORD, W.DWORD, W.DWORD)
_read = _declare(_KERNEL, "ReadProcessMemory", W.BOOL, W.HANDLE, C.c_void_p, C.c_void_p, C.c_size_t, C.c_void_p)
_write = _declare(_KERNEL, "WriteProcessMemory", W.BOOL, W.HANDLE, C.c_void_p, C.c_void_p, C.c_size_t, C.c_void_p)
_flush = _declare(_KERNEL, "FlushInstructionCache", W.BOOL, W.HANDLE, C.c_void_p, C.c_size_t)
_open_thread = _declare(_KERNEL, "OpenThread", W.HANDLE, W.DWORD, W.BOOL, W.DWORD)
_close = _declare(_KERNEL, "CloseHandle", W.BOOL, W.HANDLE)
_get_context = _declare(_KERNEL, "GetThreadContext", W.BOOL, W.HANDLE, C.c_void_p)
_set_context = _declare(_KERNEL, "SetThreadContext", W.BOOL, W.HANDLE, C.c_void_p)
_set_options = _declare(_HELP, "SymSetOptions", W.DWORD, W.DWORD)
_symbols = _declare(_HELP, "SymInitializeW", W.BOOL, W.HANDLE, W.LPCWSTR, W.BOOL)
_no_symbols = _declare(_HELP, "SymCleanup", W.BOOL, W.HANDLE)
_load_module = _declare(
    _HELP, "SymLoadModuleExW", C.c_uint64,
    W.HANDLE, W.HANDLE, W.LPCWSTR, W.LPCWSTR, C.c_uint64, W.DWORD, C.c_void_p, W.DWORD,
)  # fmt: skip
_enumerate = _declare(
    _HELP, "SymEnumLinesW", W.BOOL, W.HANDLE, C.c_uint64, W.LPCWSTR, W.LPCWSTR, _LINE_CALLBACK, C.c_void_p
)
_symbol_at = _declare(_HELP, "SymFromAddrW", W.BOOL, W.HANDLE, C.c_uint64, C.c_void_p, C.POINTER(_Symbol))


def _function_at(process: int, address: int) -> int:
    symbol = _Symbol(size=C.sizeof(_Symbol))
    return symbol.address if _symbol_at(process, address, None, C.byref(symbol)) else 0


def _is_deferred(name: str, line: int) -> bool:
    text = linecache.getline(name, line).split(maxsplit=1)
    return bool(text) and text[0] in ("defer", "errdefer")


def _lines(process: int, program: Path, base: int, root: Path) -> dict[int, set[tuple[str, int]]]:
    """The source lines in `root` that start at an address, for each function of the program."""

    addresses: dict[tuple[str, int], set[int]] = {}
    prefix = str(root).lower() + "\\"

    def add(info, _):
        name = info.contents.file.replace("/", "\\")
        if name.lower().startswith(prefix):
            addresses.setdefault((name, info.contents.line), set()).add(info.contents.address)
        return True

    _set_options(_LOAD_LINES)
    if not _symbols(process, str(program.parent), False):
        return {}
    if _load_module(process, None, str(program), None, base, 0, None, 0):
        _enumerate(process, base, None, None, _LINE_CALLBACK(add), None)
    starts: dict[int, set[tuple[str, int]]] = {}
    linecache.checkcache()
    for line, places in addresses.items():
        if _is_deferred(*line):
            for address in places:
                starts.setdefault(address, set()).add(line)
            continue
        first: dict[int, int] = {}
        for address in sorted(places):
            first.setdefault(_function_at(process, address), address)
        for address in first.values():
            starts.setdefault(address, set()).add(line)
    _no_symbols(process)
    return starts


class _Program:
    """The process, with a breakpoint at each address of a line."""

    def __init__(self, handle: int, path: Path, base: int, root: Path):
        self.handle = handle
        self.started = False
        self.lines = _lines(handle, path, base, root)
        self.original = {address: self._byte(address) for address in self.lines}
        self.reached: set[int] = set()
        for address in self.original:
            self._put(address, b"\xcc")

    def _byte(self, address: int) -> bytes:
        value = C.create_string_buffer(1)
        _read(self.handle, address, value, 1, None)
        return value.raw

    def _put(self, address: int, value: bytes) -> None:
        _write(self.handle, address, value, 1, None)
        _flush(self.handle, address, 1)

    def stop_at(self, address: int, thread_id: int) -> bool:
        """Take the breakpoint away and go back to its instruction. False if it is not ours."""

        if address not in self.original:
            # The first one is of Windows: the program is ready to start.
            first, self.started = not self.started, True
            return first
        if address not in self.reached:
            self.reached.add(address)
            self._put(address, self.original[address])
        thread = _open_thread(_THREAD_ACCESS, False, thread_id)
        memory = C.create_string_buffer(_CONTEXT_SIZE + 16)
        context = (C.addressof(memory) + 15) & ~15
        C.cast(context + _CONTEXT_FLAGS, C.POINTER(W.DWORD))[0] = _CONTEXT_CONTROL
        _get_context(thread, context)
        C.cast(context + _CONTEXT_RIP, C.POINTER(C.c_uint64))[0] = address
        _set_context(thread, context)
        _close(thread)
        return True

    def hits(self) -> LineHits:
        found: LineHits = {}
        for address, lines in self.lines.items():
            for line in lines:
                found[line] = found.get(line, 0) + (address in self.reached)
        return found


def run(command: list[str], cwd: Path, root: Path) -> tuple[int, LineHits]:
    """Run the program to its end. Returns its exit code and the lines of the sources in `root`."""

    path = (cwd / command[0]).resolve()
    process = subprocess.Popen(
        [str(path), *command[1:]],
        cwd=cwd,
        creationflags=_DEBUG_ONLY_THIS_PROCESS,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    event = _Event()
    words = event.words
    program = None
    ended = False
    while not ended:
        if not _wait(C.byref(event), _INFINITE):
            raise C.WinError(C.get_last_error())
        answer = _HANDLED
        if event.code == _CREATE_PROCESS:
            program = _Program(words[1], path, words[3], root.resolve())
        elif event.code == _EXCEPTION:
            breakpoint_ = words[0] & 0xFFFFFFFF == _BREAKPOINT
            if not (breakpoint_ and program.stop_at(words[2], event.tid)):
                answer = _NOT_HANDLED
        ended = event.code == _EXIT_PROCESS
        if event.code in (_CREATE_PROCESS, _LOAD_DLL):
            _close(words[0])  # the file of the image
        _continue(event.pid, event.tid, answer)
    return process.wait(), program.hits()
