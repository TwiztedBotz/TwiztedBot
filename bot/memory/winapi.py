"""
ctypes bindings for the Windows APIs needed to read another process.

Read-only by default.  PROCESS_VM_WRITE and WriteProcessMemory are bound
only when WRITE_ACCESS is explicitly requested (see process.open_write()),
which is required for opt-in memory-based input injection (input_inject.py).
"""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes

IS_WINDOWS = sys.platform.startswith("win")

# Access rights. Read-only by default: PROCESS_VM_WRITE (0x0020) and
# PROCESS_VM_OPERATION (0x0008) are absent unless WRITE_ACCESS is requested.
# Write access is required only for input injection into the game process,
# which is opt-in and disabled by default.
PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_VM_READ = 0x0010
PROCESS_VM_WRITE = 0x0020
PROCESS_VM_OPERATION = 0x0008
READ_ONLY_ACCESS = PROCESS_QUERY_INFORMATION | PROCESS_VM_READ
WRITE_ACCESS = PROCESS_QUERY_INFORMATION | PROCESS_VM_READ | PROCESS_VM_WRITE | PROCESS_VM_OPERATION

# Memory state / protection constants
MEM_COMMIT = 0x1000
MEM_PRIVATE = 0x20000
MEM_IMAGE = 0x1000000
MEM_MAPPED = 0x40000

PAGE_NOACCESS = 0x01
PAGE_READONLY = 0x02
PAGE_READWRITE = 0x04
PAGE_WRITECOPY = 0x08
PAGE_EXECUTE = 0x10
PAGE_EXECUTE_READ = 0x20
PAGE_EXECUTE_READWRITE = 0x40
PAGE_EXECUTE_WRITECOPY = 0x80
PAGE_GUARD = 0x100

READABLE_PROTECTIONS = (
    PAGE_READONLY | PAGE_READWRITE | PAGE_WRITECOPY
    | PAGE_EXECUTE_READ | PAGE_EXECUTE_READWRITE | PAGE_EXECUTE_WRITECOPY
)

# Writable-by-the-game pages: where live state (HP, unit structs) lives.
# Scanning only these skips megabytes of read-only code and resources.
WRITABLE_PROTECTIONS = (
    PAGE_READWRITE | PAGE_WRITECOPY | PAGE_EXECUTE_READWRITE
    | PAGE_EXECUTE_WRITECOPY
)

TH32CS_SNAPMODULE = 0x00000008
TH32CS_SNAPMODULE32 = 0x00000010
TH32CS_SNAPPROCESS = 0x00000002
MAX_PATH = 260


class MEMORY_BASIC_INFORMATION64(ctypes.Structure):
    _fields_ = [
        ("BaseAddress", ctypes.c_ulonglong),
        ("AllocationBase", ctypes.c_ulonglong),
        ("AllocationProtect", wintypes.DWORD),
        ("__alignment1", wintypes.DWORD),
        ("RegionSize", ctypes.c_ulonglong),
        ("State", wintypes.DWORD),
        ("Protect", wintypes.DWORD),
        ("Type", wintypes.DWORD),
        ("__alignment2", wintypes.DWORD),
    ]


class MODULEENTRY32(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("th32ModuleID", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("GlblcntUsage", wintypes.DWORD),
        ("ProccntUsage", wintypes.DWORD),
        ("modBaseAddr", ctypes.POINTER(ctypes.c_byte)),
        ("modBaseSize", wintypes.DWORD),
        ("hModule", wintypes.HMODULE),
        ("szModule", ctypes.c_char * 256),
        ("szExePath", ctypes.c_char * MAX_PATH),
    ]


class PROCESSENTRY32(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", ctypes.c_char * MAX_PATH),
    ]


_kernel32 = None
_psapi = None


def kernel32():
    global _kernel32
    if _kernel32 is None:
        if not IS_WINDOWS:
            raise RuntimeError(
                "Process memory reading is Windows-only; this build is "
                f"running on {sys.platform}.")
        _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        _kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL,
                                          wintypes.DWORD]
        _kernel32.OpenProcess.restype = wintypes.HANDLE
        _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        _kernel32.CloseHandle.restype = wintypes.BOOL
        _kernel32.ReadProcessMemory.argtypes = [
            wintypes.HANDLE, wintypes.LPCVOID, wintypes.LPVOID,
            ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
        _kernel32.ReadProcessMemory.restype = wintypes.BOOL
        _kernel32.WriteProcessMemory.argtypes = [
            wintypes.HANDLE, wintypes.LPVOID, wintypes.LPCVOID,
            ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
        _kernel32.WriteProcessMemory.restype = wintypes.BOOL
        _kernel32.VirtualQueryEx.argtypes = [
            wintypes.HANDLE, wintypes.LPCVOID,
            ctypes.POINTER(MEMORY_BASIC_INFORMATION64), ctypes.c_size_t]
        _kernel32.VirtualQueryEx.restype = ctypes.c_size_t
        _kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD,
                                                       wintypes.DWORD]
        _kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        _kernel32.Module32First.argtypes = [wintypes.HANDLE,
                                            ctypes.POINTER(MODULEENTRY32)]
        _kernel32.Module32First.restype = wintypes.BOOL
        _kernel32.Module32Next.argtypes = [wintypes.HANDLE,
                                           ctypes.POINTER(MODULEENTRY32)]
        _kernel32.Module32Next.restype = wintypes.BOOL
        _kernel32.Process32First.argtypes = [wintypes.HANDLE,
                                             ctypes.POINTER(PROCESSENTRY32)]
        _kernel32.Process32First.restype = wintypes.BOOL
        _kernel32.Process32Next.argtypes = [wintypes.HANDLE,
                                            ctypes.POINTER(PROCESSENTRY32)]
        _kernel32.Process32Next.restype = wintypes.BOOL
        _kernel32.IsWow64Process.argtypes = [wintypes.HANDLE,
                                             ctypes.POINTER(wintypes.BOOL)]
        _kernel32.IsWow64Process.restype = wintypes.BOOL
    return _kernel32


def last_error() -> int:
    return ctypes.get_last_error() if IS_WINDOWS else 0


def is_admin() -> bool:
    if not IS_WINDOWS:
        return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False
