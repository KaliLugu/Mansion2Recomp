# AArch32 support (work in progress, branch `aarch32`)

Goal: recompile 32-bit Switch games (npdm `is64=0`, e.g. Luigi's Mansion 2 HD, title 010048701995E000).

## What the game needs (survey of Luigi's Mansion 2 HD, 8.0M words of .text)

- ARM (A32) only: no Thumb code (4 stray `blx imm` words, data).
- 43% data processing, 31% ldr/str, 9% b, 5% bl, 3.5% ldm/stm, ~3% VFP + NEON, 0.6% media, 0.3% ldrex/strex.
- ~460k conditionally executed non-branch instructions.
- Literal pools live inside .text: discovery must follow control flow, never sweep linearly.
- MOD0's eh_frame_hdr fields point at `.ARM.exidx` (prel31 function offset + unwind word): the function list.
- Relocations are Elf32 REL (`R_ARM_RELATIVE` = 23, `R_ARM_ABS32` = 2, `R_ARM_GLOB_DAT` = 21, `R_ARM_JUMP_SLOT` = 22).
  rtld (recompiled like the rest) applies them in guest code, as on 64-bit.

## Design

Recompiler (Python):
- `nxloader.py`: 32-bit dynamic section (Elf32_Dyn, Elf32_Sym, Elf32_Rel), `.ARM.exidx` function starts, module
  base `0x200000` for 32-bit address spaces (npdm address space type 0 or 2).
- `a32.py`: ARM templates. Same contract as `a64.emit_static(w, pc)`: returns C (str), a control-flow tuple, or None.
  Static only (fields are constants); no dynamic interpreter templates.
- Registers: r0-r15 in `c->x[0..15]` (low 32 bits, upper bits kept 0). VFP/NEON share `c->v[]`:
  `Q[i] = v[i]`, `D[i] = v[i>>1].d[i&1]`, `S[i] = v[i>>2].s[i&3]` (the architectural aliasing).
- PC reads give `pc + 8`. Writes to PC become `br` / `ret`. `bx lr`, `pop {.., pc}`, `ldr pc, [sp], #4` -> `ret`.
- Conditional instructions: `if(cond_ok(c, cc)) { ... }` around the body; conditional control flow -> `bc`.
- Fallback interpreter: none at first. An unknown target logs a hint (`<Game>.hints`) and the next recompile picks it up.

Runtime (C):
- `CPU.is32` flag. SVC entry for 32-bit converts the AArch32 SVC ABI to the 64-bit register layout and back.
- 32-bit memory layout (`mem_layout_32bit`, modelled on `mem_layout_36bit`): code at 0x200000, heap, alias, stack,
  TLS and kernel areas all below 4 GB.
- `mrc p15, 0, rX, c13, c0, 3` reads TPIDRURO (`c->tpidrro`, the TLS pointer).
- Thread start: r0 = argument, r13 = stack, entry in ARM state.

## Phases

1. [done] loader + function discovery + integer A32 templates. On Luigi's Mansion 2 HD: 144,162 functions,
   5.99M instructions reached, 19,434 undecoded (13k VFP load/store, 4k NEON, 1.7k VFP data processing; the rest
   is data after calls that don't return). A 3,000-function sample of the generated C compiles with GCC 16.
   Not yet verified instruction by instruction against a reference CPU.
2. [done] VFP inline in `a32.py` (loads/stores, VLDM/VSTM/VPUSH/VPOP, core transfers, VMRS/VMSR, arithmetic,
   fused and non-fused multiply-add, compares, converts, ARMv8 VSEL/VMAXNM/VMINNM/VRINT*/VCVT{A,N,P,M}).
   NEON runs in `runtime/neon32.c` (`swr_neon32`, one call per instruction): element/structure loads and stores,
   3-same, modified immediate, shifts, 3-different, by-scalar, 2-reg misc, VEXT, VTBL/VTBX, VDUP. Also CRC32.
   Coverage: 145,638 functions, 7.60M instructions reached (95% of .text), 777 undecoded (data after calls that
   don't return). Not covered: half-precision and fixed-point VFP converts, SHA/AES, polynomial VMULL.P64.
   VFP spot-checked against capstone; nothing is verified by execution yet.
3. [done] Runtime: 32-bit layout, SVC ABI shim, TLS, thread start. rtld runs and reaches main.
   Done: layout constants are variables; `mem_layout_32bit()` (code 0x200000, heap 0x20000000-0xF0000000 because
   the SDK asks for ~3.2 GB in one SetHeapSize, no alias region, stack 0xF0000000-0xF8000000, kernel/TLS/shared
   memory 0xF8000000-0x100000000); `swr_svc32()` maps the AArch32 SVC register layout (64-bit values in pairs,
   CreateThread/WaitSynchronization/GetInfo argument order) to the AArch64 handlers and back; threads start with
   r13 = stack, r0 = argument; HLE hooks and the Elf64 unresolved-import dump are off for 32-bit games.
   Analysis additions: GCC jump tables (`add pc, rA, rB` over a pc-relative offset table), pc-relative computed
   addresses as seeds, a prologue scan, entry points at every instruction of functions with computed jumps
   (`__aeabi_uidiv`), and 64 KB address-stable C chunks so a rebuild after new hints takes about a minute.
   `tool/dev/hint_loop.py` runs the game, collects addresses the analysis missed and rebuilds until none are new.
   Result (2026-11-08): after 26 hint-loop runs (25 missed addresses) the game boots to the title screen with the
   OpenGL renderer on an Intel UHD 770: ~49 fps, ~250 draws per frame, no failed shaders, title music playing. A
   short stall about 11 s in is the Intel driver compiling shaders (GL thread inside the driver), as on 64-bit games.
   Not tested yet: input past the title screen, gameplay, the Vulkan renderer, other 32-bit games.
4. [in progress] Play past the title screen.
   Done (2026-11-08): `SWR_AUTO_INPUT="SEC[-END]:NAMES:HOLDMS[:PERIODMS];..."` (svc_hid.c) scripts button and stick
   input for unattended runs, `SWR_SHOT8_EVERY=<frames>` saves a screenshot every N frames (OpenGL). With A presses,
   + to skip cutscenes and stick moves, 3 more hint-loop runs (3 missed addresses) take the game through the
   intro cutscene, the bunker and into the first mission: Luigi walks around the mansion garden with the HUD,
   minimap, flashlight, rain and lighting drawn, ~50-57 fps on OpenGL (Intel UHD 770), and a 240 s run with no stop.
   Vulkan (`renderer=vulkan_native`, RTX 3050): runs at the same pace and reaches the mission. Lit surfaces first
   came out black: the game's material shaders use FSWZADD with arbitrary per-lane swizzles (e.g. 0xD7), while
   snxvk's SPIR-V translator only took the four derivative swizzles, so those shaders failed and about half the
   draws were skipped. spirv_translate.c now emits the general form (per quad lane: a+b, b-a, a-b or b, chosen
   from the swizzle by SubgroupLocalInvocationId & 3); no shader fails and no draw is skipped, and the mansion
   renders lit as on OpenGL.
   Jump tables: playing on hit three more misses, all cases of switch tables a32.jump_table didn't read (bound
   checked as `lsr rT, rX, #s ; cmp rT, #N`, or on a register rX was copied from, or in another block). It now
   follows those, and reads a table that sits right behind its `add pc` up to where the case code starts (this
   matches the bound exactly on 2709 tables, and fixes 27 that the backward bound scan sized wrong, from another
   block's cmp). 8 of 3385 dispatches stay unread, probably data. Switch Pro Controller / Joy-Con are read over
   HID (runtime/pad_switch.c). With these the first mission was played through and the game saved
   (save/user/profile1.txt rewritten), no stop.
   After a restart the save loads with the mission shown completed.
   Not tested yet: later missions, other 32-bit games. An AArch32
   fallback interpreter would remove the need for rebuilds after each missed address.

## Launcher (launcher/)

`LuigisMansion2HD Launcher.exe` (launcher.cpp, Win32 + GDI+, built by build_launcher.bat with the bundled gcc) installs
the game from the player's own XCI or NSP and their own prod.keys (found in the usual emulator folders, or picked by
hand): install_game.py extracts the program and control NCAs with hactool + tools/nca_extract.py (titlekey tickets
for NSP) straight into games/LuigisMansion2HD/LuigisMansion2HD_data, merges launcher/LuigisMansion2HD.hints and
recompiles from that folder (no second 6 GB copy; ~8 min extraction, ~14 min full compile). The launcher sets
resolution (docked + resolution scale), fullscreen, game language (Spanish LatAm / Spain, English, which also picks
the launcher's language), renderer and `button_remap` (new runtime ini key) in the game's ini, then starts the game.
Tested: extraction from the real XCI matches the hand extraction file for file, the incremental compile from the
data folder boots. Nothing of the game ships with the launcher.

## 120 FPS and the Vulkan scene-change flash

- `.pchtxt` patches in `<game>/patches` are applied to the code before it is recompiled (nxloader.apply_patches, by
  build id). The launcher ships StevensND and Fl4sh's "FPS Unlocked" (launcher/mods, credits kept): in the sdk module it
  sets the NVN present interval to 0, so the runtime's `fps_limit` sets the frame rate. The launcher's FPS row writes
  `fps_limit=1` (60) or `120`. Measured on the RTX 3050 laptop at 720p, Vulkan: 60.0 and 118-120 FPS. The runtime logs
  `fps:` every 10 s (performance.txt only covers OpenGL).
- Flash at the end of a mission (Vulkan only): when a render target takes the memory of another (other format, same
  address), snxvk parked the old one and the new one started from guest memory that can be older than the GPU's
  pixels, or from undefined pixels for formats memory can't load into. surface.c now copies the old target's pixels
  into the new one when they are the same bytes (rt_carry), and a color target drawn to with no contents starts from
  zero. The log reports both counts, plus every change of the shown frame's source and every target made or taken
  out of parking. A 13-minute play log through the end of a mission showed none of these: the white flash there is
  the game's own (E. Gadd's pixelator taking Luigi back), the same on OpenGL, with a few slow frames while the bunker
  loads. The surface.c changes stay as correctness fixes.
- A jump table whose case jumps back before the table (main 0x4129f0, mission 2) was refused by the inline reading;
  backward cases are allowed now (2 of 3385 dispatches unread, 16 more tables sized right).

## Controller kinds

runtime/pad_switch.c also reads PlayStation pads over HID (DualShock 4 v1/v2/dongle, DualSense, DualSense Edge; USB
and Bluetooth, short 0x01 reports and the full 0x11 / 0x31 ones), mapped by position like the Xbox path (circle A,
cross B, triangle X, square Y, L1/R1/L2/R2 = L/R/ZL/ZR, options +, share -). Not tested on hardware yet (no Sony pad
here). The launcher names the connected kind (PlayStation or Nintendo over HID first, else XInput = Xbox) and draws
that kind's buttons in the controller panel and the remap dialog (left: the pad's button, right: the Switch button the
game gets). SWR_LAUNCHER_PAD=switch|xbox|ps|none and SWR_LAUNCHER_REMAP=1 force them for screenshots.

Motion controls: the game has its own gyro options (OPTIONS_GYRO, gyro sensitivity, look with the gyro). It turns the
console's sensor fusion off and reads the six-axis acceleration and angular velocity itself. svc_hid.c motion_feed takes
a controller's accelerometer and gyro in SDL's frame (m/s^2, rad/s), learns the gyro's resting offset while the pad
lies still, maps it to the Switch's frame like yuzu / Ryujinx (x right, y forward, z up; G toward gravity, turns/s) and
fills the six-axis LIFOs (also an integrated angle and direction). Sources: pad_switch.c on Windows (Pro Controller and
Joy-Con: IMU on with subcommand 0x40, the 0x30 report's three samples; DualShock 4 0x01 USB / 0x11 BT, DualSense 0x01
USB / 0x31 BT), SDL 2.0.14+ sensors on Linux. Xbox pads have none. motion=0 in the .ini turns it off, SWR_MOTION_LOG=1
logs the state once a second. Checked with a Pro Controller at rest (gravity, offset); turning it is not yet checked.

## Resolutions

Patch choices: `.pchtxt` files named GROUP@CHOICE in `<game>/patches` are compiled in as a switch on
`c->rt->patchsel[group]` around each patched instruction (plain instructions only); the runtime fills patchsel from
`patch_<group>=` in the .ini (SwrModule.patch_groups names them; ABI 3). The launcher ships the 1440p / 1800p / 2000p
patches from https://gamebanana.com/mods/524124 and its resolution list writes docked, resolution and
patch_resolution: 720p (handheld), 1080p (TV), 1440p / 1800p / 2000p (the game renders at that size), 4K (1080p at 2x
in the renderer). Measured in Vulkan on the RTX 3050 laptop: 1440p 60 FPS with 2560x1440 targets, 4K 52-55 FPS,
both drawing correctly.

## Icon, packages, Linux

- The game's icon (launcher/LuigisMansion2HD.ico, given by the user) is in the launcher exe (launcher.rc, also drawn
  in its title bar) and is put into the game exe after each compile (tools/set_icon.py, UpdateResource; the runtime's
  window loads resource icon 1).
- XCI / NSP are read in place in Python (tools/container.py: HFS0 secure partition / PFS0), the NCAs decrypted
  straight out of the file: no hactool, no 3.2 GB temporary copy (extraction 4.5 min instead of 8, same 2964 files).
- launcher/package.py builds the player packages, without anything of the game:
  LuigisMansion2HD-Windows (launcher exe, recompiler, runtime, bundled GCC, embedded Python 3.11 + cryptography) and
  LuigisMansion2HD-Linux (LuigisMansion2HD.sh + launcher_linux.py in Tk, recompiler, runtime_linux_x11,
  python-build-standalone 3.11 + cryptography, install_desktop.sh for the menu / "Add to Steam"). README_PACKAGE.txt
  has the player's instructions in Spanish and English.
- Linux: runtime_linux_x11 (OpenGL, SDL2 pads loaded at run time, glibc 2.34+) built in WSL Ubuntu; the code is
  compiled on the player's machine (Bazzite: `brew install gcc`). button_remap is in backend_x11 too. The Linux
  launcher names Steam Deck (28de) and Legion Go (17ef) built-in controls (Xbox-style buttons).

## Vulkan on Linux (Steam Deck)

- snxvk builds for Linux: `SNXVK_TARGET=linux python3 runtime/snxvk/build_lib.py` (in WSL / any Linux with gcc)
  makes runtime/snxvk/libsnxvk_linux.a (Xlib surfaces, no DLSS; the six internal compute shaders reuse the SPIR-V the
  Windows build generated when glslang is missing). switchrecomp.py links it into the x11 runtime.
- snxvk_glue.c has POSIX versions of its Windows calls; backend_x11.c gives the Vulkan loader (libvulkan.so.1), the
  Xlib surface and starts the renderer instead of OpenGL for renderer=vulkan_native.
- Written-page tracking on Linux (plat.c): guest memory registered with userfaultfd in asynchronous write-protect mode
  and read back with PAGEMAP_SCAN (kernel 6.7+, Bazzite has it); without it snxvk's caches compare contents.
- The Linux launcher offers Vulkan (default) or OpenGL, hides itself while the game runs (gamescope shows one window)
  and comes back with the reason when the game closes early (game_output.txt and the log's FATAL line).
