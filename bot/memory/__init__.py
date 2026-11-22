"""
Read-only process memory access for D2R.

Scope, deliberately: this package READS process memory. It contains no
WriteProcessMemory binding and no way to modify the game. The bot needs to
know the game's state in order to decide which keys to press; it does not
need to change that state, and keeping the write primitive out means the
code cannot be repurposed into a trainer by flipping a flag.

Offsets are NOT hardcoded. D2R's layout moves with every patch, so this
package discovers them on the local machine (see discovery.py) and stores
them in profiles/offsets.json with the game build they were found against.
When a read stops making sense -- because the game updated -- the telemetry
layer falls back to screen reading rather than feeding garbage to the
survival thread.
"""

__all__ = ["process", "scanner", "structs", "discovery", "telemetry", "offsets"]
