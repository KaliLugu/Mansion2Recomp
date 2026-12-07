# Luigi's Mansion 2 Recomp
<img width="1557" height="872" alt="image" src="https://github.com/user-attachments/assets/8dba050e-ba7c-4cfc-b41d-00e74f9d8a99" />
<img width="1032" height="432" alt="image" src="https://github.com/user-attachments/assets/76a62e51-a890-4d09-a42e-4bae168fa197" />
<img width="853" height="480" alt="image" src="https://github.com/user-attachments/assets/d67bb762-4858-4470-91d8-ef93e3dce6b0" />


Static recompiler for Nintendo Switch games, based on SwitchRecomp by MZ Labs. The game code (ExeFS) is translated
from ARM to C once and compiled into a native module. A C runtime emulates the Horizon OS services and the Maxwell
GPU, with an OpenGL renderer and an optional Vulkan renderer. The game data (RomFS) is read as it is.

This repository has the source only. No games, keys or firmware are included, and none are downloaded.

## Status

| Part | State |
| --- | --- |
| Recompiler (64-bit and 32-bit games) | Complete |
| Runtime, Linux x11 | Builds |
| Runtime, other targets (headless, Windows) and the GUI | Not built yet in this repository |
| 64-bit games | Should run as with upstream SwitchRecomp v190 |
| Luigi's Mansion 2 HD (32-bit) | Recompiles, but the runtime stops at start: the 32-bit runtime parts are missing |

What is missing and why: `docs/DESIGN.md`, section "Where the runtime comes from".

## Documentation

| File | For |
| --- | --- |
| `README.md` (this file) | Setting up the repository, building, recompiling a game |
| `README.txt` | Player manual: dumping a game, the GUI, controls, `.ini` options, third-party licenses |
| `docs/DESIGN.md` | Why the project is built this way, where everything lives, what is missing |
| `docs/DEVELOPER_GUIDE.md` | Code layout, logs, F5 traces, debugging, code style |
| `docs/AARCH32.md` | 32-bit (AArch32) support: design and progress |
| `docs/REGRESSION.md` | Checks to run before a change goes in |
| `docs/CHANGELOG_v190.txt` | Changes |

## Setup on Linux

### 1. System packages

You need a C compiler, Python 3.8 or newer, and the development packages of SDL2, X11 and OpenGL.

Arch Linux:

```sh
sudo pacman -S --needed base-devel python sdl2 sdl2_ttf sdl2_image pkgconf libx11 mesa
```

Debian / Ubuntu:

```sh
sudo apt install build-essential python3 pkg-config libsdl2-dev libsdl2-ttf-dev libsdl2-image-dev \
    libx11-dev libgl-dev libegl-dev
```

To also build the Windows runtime and GUI from Linux, add mingw: `mingw-w64-gcc` (Arch) or
`mingw-w64 gcc-mingw-w64-x86-64-win32` (Debian / Ubuntu).

### 2. Get the repository

```sh
git clone https://github.com/LuisDevGaming/Mansion2Recomp.git
cd Mansion2Recomp
```

### 3. `./Install.sh` (optional)

Downloads into the repository folder, nothing goes on the system:

- `lib/`: the SDL2 libraries the GUI runs with (not the headers: building still needs the packages of step 1);
- `gcc/`: GCC 16 from conda-forge, only when the system has no `gcc`.

Each download is checked against its SHA-256 (`tool/get_deps.py`). `./Install.sh sdl` or `./Install.sh gcc` installs
only that part.

### 4. Build the runtime

```sh
./build_runtime.sh
```

This builds `bin/runtime_linux_x11`, using `gcc/` if `Install.sh` filled it, otherwise the system `gcc`. It is the
same as `python3 switchrecomp.py --build-runtime --target linux --backend x11 --cc gcc`.

### 5. Build the GUI (optional)

```sh
tool/build_tool_linux.sh
```

This builds `SwitchRecomp.bin` at the repository root. `tool/build_tool.sh` is the Windows GUI, cross-built with
mingw.

### 6. Recompile a game

Dump the game from a console you own and extract it with `hactool` and that console's keys (steps in `README.txt`).
You get a folder with `exefs/` and `romfs/` inside. Then:

```sh
python3 switchrecomp.py /path/to/game -o MyGame --outdir games/MyGame
./games/MyGame/MyGame
```

The output goes to the current folder when `--outdir` is not given. `games/` is ignored by git.

| Output | What it is |
| --- | --- |
| `MyGame` | A copy of the runtime |
| `MyGame_code.so` | The recompiled game code |
| `MyGame_data/` | `exefs/`, `romfs/` and the save data |
| `MyGame.ini` | Options, rewritten with comments on the first start |
| `MyGame.log` | The log: read it first when something goes wrong |

A big game takes several minutes to compile the first time. Later runs only recompile what changed.
`python3 switchrecomp.py --help` lists the options (`--native`, `-O`, `--jobs`, `--cc`...).

## Setup on Windows

1. Double-click `Install.bat`. It downloads Python 3.14 (`python\`) and GCC (`gcc\`) into the folder, with SHA-256
   checks and no admin rights. It needs curl and tar, which Windows 10 1803 and newer have.
2. Double-click `build_runtime.bat`. It builds `bin\runtime_win64_win32.exe`.
3. Recompile a game: `python\python.exe switchrecomp.py C:\path\to\game -o MyGame --outdir games\MyGame`.

The Windows GUI (`SwitchRecomp.exe`) is cross-built from Linux, see "Building everything" below.

## What you provide

None of this is in the repository, and `.gitignore` keeps it out of commits:

| What | Where it usually goes |
| --- | --- |
| The game dump (`.nca`, `.nsp`, `.xci`, `exefs/`, `romfs/`) | Anywhere outside the repository, or `games/` |
| Console keys (`prod.keys`, `title.keys`) and firmware | Outside the repository |
| `.pchtxt` patches (FPS unlock, resolution) | `<game folder>/patches/` |
| Optional libraries (H.264, Opus, VP9, LSFG, Vulkan) | `runtime/<library>/<os>/`, see below |

These files are also created by setup or play, and git ignores them: `bin/`, `lib/`, `gcc/`, `python/`, `tcc/`,
`games/`, `*.ini`, `*.log`, `captures/`, `__pycache__/`.

## Building everything

### Runtimes

From the repository root. The results go to `bin/`.

```sh
python3 switchrecomp.py --build-runtime --target linux --backend x11      --cc gcc
python3 switchrecomp.py --build-runtime --target linux --backend headless --cc gcc
python3 switchrecomp.py --build-runtime --target win64 --backend win32    --cc x86_64-w64-mingw32-gcc
python3 switchrecomp.py --build-runtime --target win64 --backend headless --cc x86_64-w64-mingw32-gcc
```

`x11` and `win32` open a window; `headless` runs without one, for tests. The Windows builds use the win32 thread
model variant of `x86_64-w64-mingw32-gcc`.

### GUI

```sh
tool/build_tool_linux.sh                   # Linux: SwitchRecomp.bin
tool/build_tool.sh SwitchRecomp.exe        # Windows, cross-built with mingw
```

The Windows GUI links SDL2 2.30.9, SDL2_ttf 2.22.0 and SDL2_image 2.8.2 statically. It expects their mingw devel
packages unpacked in `tool/deps/` (`SDL2-devel-2.30.9-mingw`, `SDL2_ttf-devel-2.22.0-mingw`,
`SDL2_image-devel-2.8.2-mingw`, from the libsdl-org GitHub releases), or in the folder named by `SDLW`.

### Optional libraries

The runtime builds without any of these. Each one adds a feature when its static library is in place:

| File | Adds | Source |
| --- | --- | --- |
| `runtime/oh264/win/libdecoder.a`, `libcommon.a` (or `<os>/libopenh264.a`) | H.264 game videos | OpenH264 (BSD-2), headers in `runtime/oh264/include` |
| `runtime/opus/<os>/libopus.a` | Opus audio | libopus (BSD-3), headers in `runtime/opus/include` |
| `runtime/vp9/<os>/libvpx.a` | VP9 WebM movies | libvpx 1.14.0, build steps in `runtime/vp9/win/README.md` and `runtime/vp9/lin/README.md` |
| `runtime/spvc/<os>/libspvc.a` | LSFG frame generation | SPIRV-Cross (Apache-2.0), headers in `runtime/spvc` |
| `runtime/snxvk/libsnxvk.a`, `libsnxvk_linux.a` | Vulkan renderer | `runtime/snxvk/src`, built by `runtime/snxvk/build_lib.py` |

`<os>` is `win` or `lin`. `SWR_NO_SNXVK=1` builds the runtime without the Vulkan renderer even when the library is
there. The `.a` files are ignored by git.

## Troubleshooting

| Message | Cause and fix |
| --- | --- |
| `x86_64-w64-mingw32-gcc: command not found` | `tool/build_tool.sh` builds the Windows GUI. On Linux run `tool/build_tool_linux.sh`, or install mingw (step 1). |
| `Package 'SDL2_ttf' not found`, `SDL.h: No such file or directory` | The SDL2 development packages are missing (step 1). `Install.sh` does not install headers. |
| `Python 3.8 or newer is missing` (`Install.sh`) | Install `python` (Arch) or `python3` (Debian / Ubuntu). |
| `The recompiled code is from another SwitchRecomp version` | The game was recompiled with a different recompiler than the runtime: recompile it. |
| `This game is 32-bit (AArch32)...` | Expected for Luigi's Mansion 2 HD for now, see Status. |
| `Unsupported instruction ... at ...` | An instruction the recompiler or runtime doesn't handle. The address is in `<game>.log`. |

## Layout

| Path | Contents |
| --- | --- |
| `switchrecomp.py`, `a64.py`, `a32.py`, `codegen.py`, `nxloader.py` | The recompiler (Python 3) |
| `Install.bat` / `Install.sh` | Download the missing tools into the folder (Windows / Linux) |
| `build_runtime.bat` / `build_runtime.sh` | Build the runtime (win32 / x11) |
| `runtime/` | The runtime (C): kernel, IPC, services, GPU, audio, video, window backends |
| `runtime/snxvk/` | The optional Vulkan renderer (GPL-3.0, see `runtime/snxvk/README.txt`) |
| `tool/` | The GUI, `get_deps.py` (used by `Install.bat` / `Install.sh`) |
| `tests/` | Unit and regression tests (`docs/REGRESSION.md`) |
| `scripts/` | Dev helpers: `brt.py` (builds the Linux x11 runtime), `tools_sym.py` (address to symbol) |
| `docs/` | Design, developer guide, AArch32 notes, regression checklist, changelog |

`runtime/`, `tool/` and `tests/` come from upstream SwitchRECOMP v190, brought up to this recompiler's ABI.

## License

SwitchRecomp is under the GNU AGPL v3 (`LICENSE.txt`) with the additional terms in `NOTICE.txt`: copies, forks and
derived works keep the credit to "SwitchRecomp by MZ Labs" and the startup screen. The Vulkan renderer in
`runtime/snxvk` is GPL-3.0-or-later, and a runtime built with it is a GPL-3.0 work. Third-party components keep
their own licenses, listed at the end of `README.txt`.
