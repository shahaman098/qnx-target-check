# QNX Target Check

A host-side check for QNX 8.0 cross-compilation outputs. An AArch64 ELF built for Linux can have the expected CPU architecture and still have the wrong loader. The check reads both the ELF machine field and the QNX dynamic interpreter before a binary is packaged or transferred to a target.

**QNX Global Hackathon entry, category: Developer Tooling & Host Tools.** Licence: MIT.

## How it connects to QNX 8.0

- `target_check.py` checks for the QNX 8.0 dynamic loader `/usr/lib/ldqnx-64.so.2` (`INTERPRETER`) and the ELF machine values for the two QNX 8.0 targets, AArch64 (183) and x86-64 (62) (`TARGETS`).
- `verify_public_samples.py` downloads curl as published for QNX SDP 8.0 from curl.se, checks the archive's SHA-256 and inspects the real QNX binaries. [Captured output](evidence/qnx80-curl-sample-check.txt)
- `probe` compiles a Neutrino channel example (`probe.c`: `ChannelCreate`, `ChannelDestroy`, guarded by `__QNXNTO__`) with QNX `qcc` using `gcc_ntoaarch64le` or `gcc_ntox86_64`, then inspects the linked output.

## Build and run

| | |
|---|---|
| QNX version | QNX SDP 8.0 |
| Targets inspected | QNX 8.0 AArch64 and x86-64 dynamic ELF64 executables and shared objects |
| Host | Any OS with Python 3.10+ (tested on macOS arm64, Python 3.14). No dependencies beyond the standard library |
| Toolchain | QNX `qcc` from SDP 8.0, only for the `probe` command |

```sh
git clone https://github.com/shahaman098/qnx-target-check && cd qnx-target-check
python3 -m unittest -v                 # 14 offline tests, no SDK needed
python3 verify_public_samples.py       # real QNX SDP 8.0 curl builds; needs `ar` and internet
```

## What has been verified

| Check | Status |
|---|---|
| Unit tests (synthetic ELF graphs, cycles, malformed objects) | 14 pass |
| Published QNX SDP 8.0 curl, AArch64 and x86-64 | loader and six direct imports verified |
| Partial stages of the same builds | five missing `libcurl.so.12` imports found per target |
| Library missing only at the second level, and cyclic imports | `test_transitive_stage_checks_cycle_and_reports_unavailable_child`: direct mode passes, transitive mode fails and names the parent |
| Debian AArch64 curl | rejected: right architecture, Linux loader |
| `qcc` probe compile and running on a QNX target | not yet run |

```sh
python3 target_check.py inspect ./build/my_app --target aarch64
python3 target_check.py inspect ./build/my_app --target x86_64 --dependencies
python3 target_check.py inspect ./build/my_app --target aarch64 \
  --stage ./target-root --library-dir /proc/boot --library-dir /system/lib --transitive
python3 -m unittest -v
```

The command returns 0 when the requested checks pass, 1 on a mismatch, and 2 for unreadable inputs or unsupported formats. It reads program headers without executing or modifying the inspected binary. This version covers dynamically linked little-endian ELF64 executables for AArch64 and x86-64.

`--dependencies` reports `DT_NEEDED`, `DT_RPATH` and `DT_RUNPATH` directly from the file. `--stage` checks the first matching direct library in the supplied target directories or the exact path for an absolute import. In direct mode, `present` means the path resolves inside the stage and the ELF header records a dynamic object of the expected architecture. `--transitive` also reads each staged object's dynamic metadata, applies the same directory order and reports which object needs each dependency. A canonical staged path is inspected once, including when libraries import one another.

Supply directories in the intended order and use a stable staging tree. The check reports an escaping symlink at the candidate where it is encountered. Recorded search paths, relative import paths, environment expansion, symbol binding and libraries loaded at runtime are outside the static check. Verify actual loader behavior separately on QNX. [QNX runtime linker](https://qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.sys_arch/topic/dll_Runtime_linker.html)

## Published sample verification

`python3 verify_public_samples.py` downloads the pinned, published curl builds for QNX SDP 8.0 and Debian and inspects them without running them. It takes Python 3.10+, `ar`, and internet access. On macOS it verified the two QNX targets and their six direct imports, reported the five imports of each published `libcurl.so.12` that were absent from the deliberately partial stages, and rejected Debian AArch64 curl based on its loader. Archive SHA-256 values are checked before reading any member. Offline tests cover a complete synthetic graph and a dependency missing only from its second level. [curl for QNX](https://curl.se/qnx/) · [Debian package](https://packages.debian.org/bookworm/arm64/curl/download)

## SDK probe

Install QNX SDP 8.0 and load the SDK environment for your supported host, then run:

```sh
python3 target_check.py probe --target aarch64
python3 target_check.py probe --target x86_64
```

The probe compiles a small Neutrino channel example with QNX's `qcc` using the selected compiler variant, then reads the linked output. The target program is not executed by the host tool. The local tests use clearly labelled synthetic ELF headers and can run before the SDK is installed.

[QNX 8.0 qcc](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.utilities/topic/q/qcc.html) · [QNX cross-compilation environment](https://www.qnx.com/developers/docs/qnxeverywhere/com.qnx.doc.qpg/topic/porting_QNX_cross_env.html) · [QNX 8.0 loader paths](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.security.system/topic/manual/chroot.html)

## Demo

`vhs demo/demo.tape` records the submission video. It runs the commands above against the published QNX SDP 8.0 curl builds. `python3 verify_public_samples.py --keep samples` (a new directory) keeps the extracted binaries for manual inspection.
