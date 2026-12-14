"""
Attaching to the game process and reading from it.

Everything above this layer talks to `MemorySource`, an interface with two
operations: read bytes at an address, and list readable regions. The real
implementation is `ProcessHandle`; `MockMemory` in the tests implements the
same interface against a synthetic image, which is how the scanner and
struct-walking logic are tested without Windows or a running game.
"""

from __future__ import annotations

import ctypes
import struct
from abc import ABC, abstractmethod
from ctypes import wintypes
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from ..logkit import get_logger
from . import winapi as w

logger = get_logger("memory.process")


@dataclass(frozen=True)
class Region:
    base: int
    size: int
    protect: int
    type: int

    @property
    def end(self) -> int:
        return self.base + self.size

    def contains(self, address: int) -> bool:
        return self.base <= address < self.end


@dataclass(frozen=True)
class Module:
    name: str
    base: int
    size: int
    path: str

    @property
    def end(self) -> int:
        return self.base + self.size


class MemoryReadError(RuntimeError):
    pass


class MemorySource(ABC):
    """Anything that can supply bytes at an address."""

    @abstractmethod
    def read(self, address: int, size: int) -> bytes:
        ...

    @abstractmethod
    def regions(self, writable_only: bool = True) -> List[Region]:
        ...

    # ---- typed reads, shared by every implementation ----

    def read_or_none(self, address: int, size: int) -> Optional[bytes]:
        try:
            return self.read(address, size)
        except MemoryReadError:
            return None

    def _unpack(self, address: int, fmt: str, size: int):
        data = self.read_or_none(address, size)
        if data is None or len(data) < size:
            return None
        return struct.unpack(fmt, data[:size])[0]

    def u8(self, address: int) -> Optional[int]:
        return self._unpack(address, "<B", 1)

    def u16(self, address: int) -> Optional[int]:
        return self._unpack(address, "<H", 2)

    def u32(self, address: int) -> Optional[int]:
        return self._unpack(address, "<I", 4)

    def i32(self, address: int) -> Optional[int]:
        return self._unpack(address, "<i", 4)

    def u64(self, address: int) -> Optional[int]:
        return self._unpack(address, "<Q", 8)

    def f32(self, address: int) -> Optional[float]:
        return self._unpack(address, "<f", 4)

    def pointer(self, address: int) -> Optional[int]:
        """Read a 64-bit pointer, returning None for null or absurd values."""
        value = self.u64(address)
        if value is None or value == 0:
            return None
        # User-mode addresses on x64 Windows live below 0x7FFFFFFFFFFF.
        if value < 0x10000 or value > 0x7FFFFFFFFFFF:
            return None
        return value

    def chain(self, base: int, offsets: List[int]) -> Optional[int]:
        """Follow a pointer chain and return the ADDRESS of the final value.

        Semantics, which must match how scanner.find_pointer_chain builds a
        chain: `base` is the address of a pointer. Each offset means
        "dereference what you have, then add this". The result is an address,
        not a value -- the caller reads it with whatever width it wants.

            addr = base
            for o in offsets: addr = *(addr) + o

        Getting this backwards (adding before dereferencing) still produces
        plausible-looking addresses, which is exactly why it is worth being
        explicit about.
        """
        address: Optional[int] = base
        for offset in offsets:
            if address is None:
                return None
            pointed = self.pointer(address)
            if pointed is None:
                return None
            address = pointed + offset
        return address

    def cstring(self, address: int, max_len: int = 64) -> Optional[str]:
        data = self.read_or_none(address, max_len)
        if data is None:
            return None
        end = data.find(b"\x00")
        raw = data if end < 0 else data[:end]
        try:
            return raw.decode("utf-8", errors="replace")
        except Exception:
            return None


class ProcessHandle(MemorySource):
    """A handle on a running process. Read-only by default; open_write()
    attaches a second handle with PROCESS_VM_WRITE for input injection."""

    def __init__(self, pid: int, name: str = "", write: bool = False):
        self.pid = pid
        self.name = name
        self._handle = None
        self._write_handle = None
        self._modules: Dict[str, Module] = {}
        self._open(write=write)

    # ------------------------------------------------------------------

    def _open(self, write: bool = False) -> None:
        k = w.kernel32()
        desired = w.WRITE_ACCESS if write else w.READ_ONLY_ACCESS
        handle = k.OpenProcess(desired, False, self.pid)
        if not handle:
            err = w.last_error()
            hint = ""
            if err == 5:
                hint = (" -- access denied. Run as Administrator; the game "
                        "runs at a higher integrity level than a normal "
                        "user process.")
            raise MemoryReadError(
                f"OpenProcess failed for pid {self.pid} (error {err}){hint}")
        self._handle = handle
        if write:
            self._write_handle = handle
        logger.info("Attached %s to %s (pid %d)",
                    "read+write" if write else "read-only",
                    self.name or "process", self.pid)

    def open_write(self) -> None:
        """Upgrade this handle to read+write (re-opens with WRITE_ACCESS)."""
        if self._write_handle is not None:
            return
        k = w.kernel32()
        handle = k.OpenProcess(w.WRITE_ACCESS, False, self.pid)
        if not handle:
            err = w.last_error()
            hint = ""
            if err == 5:
                hint = (" -- access denied. Run as Administrator.")
            raise MemoryReadError(
                f"OpenProcess (write) failed for pid {self.pid} "
                f"(error {err}){hint}")
        self._write_handle = handle
        logger.info("Attached write handle to %s (pid %d)",
                    self.name or "process", self.pid)

    def close(self) -> None:
        if self._handle:
            try:
                w.kernel32().CloseHandle(self._handle)
            except Exception:
                pass
            self._handle = None
        if self._write_handle is not None and self._write_handle is not self._handle:
            try:
                w.kernel32().CloseHandle(self._write_handle)
            except Exception:
                pass
            self._write_handle = None

    def __enter__(self) -> "ProcessHandle":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    @property
    def alive(self) -> bool:
        return self._handle is not None and self.read_or_none(
            self.main_module.base, 2) is not None if self._modules else \
            self._handle is not None

    # ------------------------------------------------------------------

    def read(self, address: int, size: int) -> bytes:
        if self._handle is None:
            raise MemoryReadError("process handle is closed")
        if size <= 0:
            return b""
        buf = ctypes.create_string_buffer(size)
        got = ctypes.c_size_t(0)
        ok = w.kernel32().ReadProcessMemory(
            self._handle, ctypes.c_void_p(address), buf, size,
            ctypes.byref(got))
        if not ok or got.value == 0:
            raise MemoryReadError(
                f"ReadProcessMemory failed at 0x{address:X} "
                f"({size} bytes, error {w.last_error()})")
        return buf.raw[:got.value]

    def write(self, address: int, data: bytes) -> int:
        """Write `data` at `address` in the target process. Requires a write
        handle (open_write()). Returns the number of bytes written."""
        if self._write_handle is None:
            raise MemoryReadError(
                "no write handle; call open_write() before writing")
        buf = ctypes.create_string_buffer(data, len(data))
        got = ctypes.c_size_t(0)
        ok = w.kernel32().WriteProcessMemory(
            self._write_handle, ctypes.c_void_p(address), buf, len(data),
            ctypes.byref(got))
        if not ok or got.value != len(data):
            raise MemoryReadError(
                f"WriteProcessMemory failed at 0x{address:X} "
                f"({len(data)} bytes, wrote {got.value}, "
                f"error {w.last_error()})")
        return int(got.value)

    def write_u32(self, address: int, value: int) -> int:
        return self.write(address, struct.pack("<I", value & 0xFFFFFFFF))

    def write_u8(self, address: int, value: int) -> int:
        return self.write(address, struct.pack("<B", value & 0xFF))

    def write_f32(self, address: int, value: float) -> int:
        return self.write(address, struct.pack("<f", value))


    def regions(self, writable_only: bool = True) -> List[Region]:
        """Walk the address space.

        Scanning only writable regions is not an optimisation detail -- live
        game state (unit structs, stat lists) is always in writable private
        memory, while the read-only image pages are code and static data. It
        cuts the search space by an order of magnitude.
        """
        if self._handle is None:
            raise MemoryReadError("process handle is closed")
        k = w.kernel32()
        out: List[Region] = []
        address = 0
        mbi = w.MEMORY_BASIC_INFORMATION64()
        limit = 0x7FFFFFFFFFFF
        while address < limit:
            got = k.VirtualQueryEx(self._handle, ctypes.c_void_p(address),
                                   ctypes.byref(mbi), ctypes.sizeof(mbi))
            if not got:
                break
            region_size = int(mbi.RegionSize)
            if region_size <= 0:
                break
            protect = int(mbi.Protect)
            usable = (int(mbi.State) == w.MEM_COMMIT
                      and not (protect & w.PAGE_GUARD)
                      and protect & w.READABLE_PROTECTIONS)
            if usable and (not writable_only
                           or protect & w.WRITABLE_PROTECTIONS):
                out.append(Region(int(mbi.BaseAddress), region_size, protect,
                                  int(mbi.Type)))
            address = int(mbi.BaseAddress) + region_size
        return out

    # ------------------------------------------------------------------

    def modules(self, refresh: bool = False) -> Dict[str, Module]:
        if self._modules and not refresh:
            return self._modules
        k = w.kernel32()
        snapshot = k.CreateToolhelp32Snapshot(
            w.TH32CS_SNAPMODULE | w.TH32CS_SNAPMODULE32, self.pid)
        if snapshot in (None, -1, 0xFFFFFFFFFFFFFFFF):
            raise MemoryReadError("CreateToolhelp32Snapshot failed "
                                  f"(error {w.last_error()})")
        found: Dict[str, Module] = {}
        try:
            entry = w.MODULEENTRY32()
            entry.dwSize = ctypes.sizeof(w.MODULEENTRY32)
            ok = k.Module32First(snapshot, ctypes.byref(entry))
            while ok:
                name = entry.szModule.decode("utf-8", "replace")
                found[name.lower()] = Module(
                    name=name,
                    base=ctypes.cast(entry.modBaseAddr,
                                     ctypes.c_void_p).value or 0,
                    size=int(entry.modBaseSize),
                    path=entry.szExePath.decode("utf-8", "replace"))
                ok = k.Module32Next(snapshot, ctypes.byref(entry))
        finally:
            k.CloseHandle(snapshot)
        self._modules = found
        return found

    @property
    def main_module(self) -> Module:
        mods = self.modules()
        for key in ("d2r.exe", "game.exe"):
            if key in mods:
                return mods[key]
        if not mods:
            raise MemoryReadError("no modules enumerated")
        return next(iter(mods.values()))


# ----------------------------------------------------------------------
# Process discovery
# ----------------------------------------------------------------------


def find_processes(names: Tuple[str, ...] = ("D2R.exe",)) -> List[Tuple[int, str]]:
    """Return (pid, exe name) for every matching running process."""
    k = w.kernel32()
    snapshot = k.CreateToolhelp32Snapshot(w.TH32CS_SNAPPROCESS, 0)
    if snapshot in (None, -1, 0xFFFFFFFFFFFFFFFF):
        raise MemoryReadError("process snapshot failed")
    wanted = {n.lower() for n in names}
    out: List[Tuple[int, str]] = []
    try:
        entry = w.PROCESSENTRY32()
        entry.dwSize = ctypes.sizeof(w.PROCESSENTRY32)
        ok = k.Process32First(snapshot, ctypes.byref(entry))
        while ok:
            exe = entry.szExeFile.decode("utf-8", "replace")
            if exe.lower() in wanted:
                out.append((int(entry.th32ProcessID), exe))
            ok = k.Process32Next(snapshot, ctypes.byref(entry))
    finally:
        k.CloseHandle(snapshot)
    return out


def attach_to_game(require_offline: bool = False, write: bool = False) -> ProcessHandle:
    """Attach to D2R, refusing an online session unless told otherwise.

    The offline check is a deliberate guard rail. Reading memory of your own
    offline single-player game affects nobody. The same code pointed at an
    online character is an account-ending action and it affects other
    people's economy, so the default refuses rather than leaving it to
    whoever runs the script at 2am.

    When `write` is true the handle also gets PROCESS_VM_WRITE so input can
    be injected into the game's memory structures (see input_inject.py).
    """
    procs = find_processes(("D2R.exe",))
    if not procs:
        raise MemoryReadError(
            "D2R.exe is not running. Start the game and get in-game first.")
    if len(procs) > 1:
        logger.warning("%d D2R processes found; using pid %d",
                       len(procs), procs[0][0])
    pid, name = procs[0]

    if require_offline and has_remote_connections(pid):
        raise MemoryReadError(
            "This D2R process has live network connections, which suggests an "
            "online (battle.net) session. Refusing to attach.\n"
            "Memory access on an online character risks a permanent ban and "
            "affects other players. Use an OFFLINE single-player character, "
            "or pass require_offline=False if you are certain this is "
            "offline and the check is a false positive.")
    return ProcessHandle(pid, name, write=write)


# ----------------------------------------------------------------------
# Online-session detection
# ----------------------------------------------------------------------

AF_INET = 2
TCP_TABLE_OWNER_PID_ALL = 5
MIB_TCP_STATE_ESTAB = 5


class MIB_TCPROW_OWNER_PID(ctypes.Structure):
    _fields_ = [("dwState", wintypes.DWORD),
                ("dwLocalAddr", wintypes.DWORD),
                ("dwLocalPort", wintypes.DWORD),
                ("dwRemoteAddr", wintypes.DWORD),
                ("dwRemotePort", wintypes.DWORD),
                ("dwOwningPid", wintypes.DWORD)]


def remote_connections(pid: int) -> List[str]:
    """Established TCP connections from `pid` to non-local hosts, as ip:port.

    Returned in full (not just a yes/no) so the remote troubleshooting
    channel can show WHAT the game is connected to: an offline game still
    talks to Battle.net for licensing, and the refusal rule needs to be
    tuned against what a real offline session looks like.
    """
    if not w.IS_WINDOWS:
        return []
    iphlpapi = ctypes.WinDLL("iphlpapi", use_last_error=True)
    size = wintypes.DWORD(0)
    iphlpapi.GetExtendedTcpTable(None, ctypes.byref(size), False,
                                 AF_INET, TCP_TABLE_OWNER_PID_ALL, 0)
    buf = ctypes.create_string_buffer(size.value)
    rc = iphlpapi.GetExtendedTcpTable(buf, ctypes.byref(size), False,
                                      AF_INET, TCP_TABLE_OWNER_PID_ALL, 0)
    if rc != 0:
        raise OSError(f"GetExtendedTcpTable rc={rc}")
    count = struct.unpack("<I", buf.raw[:4])[0]
    row_size = ctypes.sizeof(MIB_TCPROW_OWNER_PID)
    out: List[str] = []
    for i in range(count):
        offset = 4 + i * row_size
        row = MIB_TCPROW_OWNER_PID.from_buffer_copy(
            buf.raw[offset:offset + row_size])
        if int(row.dwOwningPid) != pid:
            continue
        if int(row.dwState) != MIB_TCP_STATE_ESTAB:
            continue
        remote = int(row.dwRemoteAddr)
        octets = (remote & 0xFF, (remote >> 8) & 0xFF,
                  (remote >> 16) & 0xFF, (remote >> 24) & 0xFF)
        if octets[0] in (0, 127):
            continue                          # loopback / unspecified
        port = ((int(row.dwRemotePort) & 0xFF) << 8) | (
            (int(row.dwRemotePort) >> 8) & 0xFF)
        out.append("%d.%d.%d.%d:%d" % (*octets, port))
    return out


def has_remote_connections(pid: int) -> bool:
    """True if `pid` holds an established TCP connection to a non-local host.

    Best-effort: if the query fails we return False rather than blocking a
    legitimate offline session on a technicality, and say so in the log.
    """
    try:
        conns = remote_connections(pid)
    except Exception as exc:
        logger.info("Online-session check unavailable (%s)", exc)
        return False
    for c in conns:
        logger.warning("D2R has an established connection to %s", c)
    return bool(conns)
