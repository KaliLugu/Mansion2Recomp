# Design choices

Why the project is built the way it is, and why the repository is laid out the way it is. The details live in the
other documents; this file only records the decisions and their reasons.

## Project

**Static recompilation, not emulation.** The game code (ExeFS) is translated from ARM to C once, ahead of time, and
compiled into a native module (`<Game>_code.dll` / `.so`). This is the same approach as GBRecomp and PSXRecomp: no JIT
or interpreter runs the game at play time. A fallback interpreter built from the same instruction templates
(`a64.py`) covers code the static pass did not reach.

**Only the code is translated.** The game data (RomFS: models, textures, music) is read as it is from
`<Game>_data/romfs`. Nothing in it is converted.

**The OS and GPU are high-level emulated (HLE) in a C runtime.** The runtime reimplements the Horizon kernel, the
SVCs, IPC and services (fs, hid, vi, am, audio, nvdrv...) and the Maxwell GPU. The game's own code calls it as if it
were the console.

**Python recompiler, C runtime.** The recompiler (`switchrecomp.py`, `nxloader.py`, `a64.py`, `a32.py`,
`codegen.py`) is Python 3. It only runs once per game, so speed matters less than being easy to change. The runtime
runs on every frame, so it is plain C (C99 with GNU extensions). C++ is used only where a library needs it.

**OpenGL renderer, Vulkan optional.** OpenGL 4.6 is the main renderer. The Vulkan renderer (ScarletNX's GPU front end,
`runtime/snxvk`) is optional and Windows only. It is GPL-3.0, so a runtime built with it is a GPL-3.0 work.
`SWR_NO_SNXVK=1` builds without it.

**Optional libraries stay optional.** H.264, Opus, VP9 and LSFG frame generation are linked only when their static
library is present. The runtime builds without any of them.

**Two Windows backends and two Linux backends.** `win32` / `x11` for playing, `headless` for tests. Windows builds
are cross-compiled from Linux with the win32 thread model of MinGW.

**AArch32 for Luigi's Mansion 2 HD.** The game is a 32-bit Switch title. SwitchRecomp targeted AArch64 only, so this
project adds an ARM (A32) front end (`a32.py`) and 32-bit support in the loader and the runtime instead of writing a
separate recompiler. The plan and its progress are in `AARCH32.md`.

## Rules the project keeps

- **Legal:** no games, keys or firmware are included, and the recompiler downloads none of them. The user brings a
  legally owned copy.
- **License:** GNU AGPL v3 plus the extra terms in `NOTICE.txt`: forks keep the "SwitchRecomp by MZ Labs" credit
  and the startup screen.
- **No GPL-2.0-only code.** yuzu, Eden and similar emulators may be read to understand the hardware, but their code
  is not copied, because GPL-2.0-only does not combine with the AGPL v3.
- **Small packages (under 20 MB).** Python, GCC and SDL2 are downloaded by `Install.bat` / `Install.sh`, with checked
  SHA-256 sums, rather than shipped.
- **One version number (v190).** Every change goes in `CHANGELOG_v190.txt`.
- **A fix needs a mechanism.** A fix is done only when a log, a trace or a replay explains why it works, not when
  trial and error makes the symptom go away.

## Repository layout

| Where | What | Why there |
| --- | --- | --- |
| root | `switchrecomp.py`, `nxloader.py`, `a64.py`, `a32.py`, `codegen.py` | `switchrecomp.py` finds `runtime/`, `bin/`, `gcc/`, `tcc/` and `python/` next to itself (`HERE`), and the modules import each other by name. Moving them breaks the build. |
| root | `Install.bat` / `Install.sh`, `build_runtime.bat` / `build_runtime.sh` | They `cd` to their own folder and use paths relative to the root (`python\`, `gcc\`, `tool\get_deps.py`). |
| root | `README.md`, `README.txt`, `LICENSE.txt`, `NOTICE.txt` | `README.txt` is the player manual, shipped next to the executable. The license files are named in every source file's header and must be easy to find. |
| `docs/` | Developer guide, changelog, AArch32 notes, regression checklist, this file | Documentation for people working on the code, not needed at run time. |
| `scripts/` | `brt.py`, `tools_sym.py` | Small development helpers, not part of the recompiler. They add the root to `sys.path` and work from any folder. |
| `runtime/`, `tool/`, `tests/` | Runtime, GUI, tests | Imported from upstream (see below). |
| not tracked | game dumps, keys, firmware, `bin/`, `gcc/`, `python/`, `tcc/`, `games/`, `*.ini`, `*.log` | Everything the user provides or the build produces (see `.gitignore`). |

## Where the runtime comes from

This repository started as an incomplete fork: the recompiler (with AArch32 support, ABI 3) without the runtime it
was written for. `runtime/`, `tool/` and `tests/` were imported from the public upstream
[SwitchRECOMP-Dev/SwitchRECOMP](https://github.com/SwitchRECOMP-Dev/SwitchRECOMP), tag `v190`
(commit `713c861`), same license and credits. That runtime is older (ABI 1, 64-bit only), so it was brought up to
what this recompiler emits:

- ABI 3: `RtAPI.patchsel` (filled from `patch_<group>=` in the `.ini`), `SwrModule.is32` and `patch_groups`
  (`runtime/cpu.h`, `runtime/rt.h`, `runtime/main.c`).
- The helpers the AArch32 templates call (`a32_shreg`, `a32_sel`, `a32_parallel`, `a32_usad8`, `a32_qaddsub`,
  `a32_crc32`, `a32_fcmp`) and the `a32_q` / `a32_ge` CPU fields (`runtime/cpu.h`).
- `pad_switch.c` is linked only when the file exists.

Still missing (described in `AARCH32.md`, never published): `runtime/neon32.c` (`swr_neon32` is a stub that reports
every NEON instruction as undefined), the 32-bit memory layout, the SVC shim (`swr_svc32`), 32-bit thread start,
`pad_switch.c`, the launcher and its tools. Until they exist, 64-bit games build and run, a 32-bit game (Luigi's
Mansion 2 HD) recompiles and its code compiles, and the runtime stops at start with a message saying so.
