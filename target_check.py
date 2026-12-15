#!/usr/bin/env python3
"""Verify that a dynamically linked executable targets a QNX 8.0 architecture."""

import argparse
from collections import deque
import json
import os
from pathlib import Path, PurePosixPath
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory


TARGETS = {
    "aarch64": (183, "gcc_ntoaarch64le"),
    "x86_64": (62, "gcc_ntox86_64"),
}
INTERPRETER = "/usr/lib/ldqnx-64.so.2"
ELF_HEADER = struct.Struct("<16sHHIQQQIHHHHHH")
PROGRAM_HEADER = struct.Struct("<IIQQQQQQ")
DYNAMIC_ENTRY = struct.Struct("<qQ")

PT_LOAD, PT_DYNAMIC, PT_INTERP = 1, 2, 3
DT_NULL, DT_NEEDED, DT_STRTAB, DT_STRSZ, DT_RPATH, DT_RUNPATH = 0, 1, 5, 10, 15, 29
MAX_DYNAMIC_SIZE = 4_096 * DYNAMIC_ENTRY.size
MAX_STRING_TABLE = 16 * 1024 * 1024
MAX_DYNAMIC_STRING = 4_096


def read_exact(handle, size):
    data = handle.read(size)
    if len(data) != size:
        raise ValueError("file is truncated")
    return data


def read_elf_header(handle):
    fields = ELF_HEADER.unpack(read_exact(handle, ELF_HEADER.size))
    ident, object_type, _, version = fields[:4]
    if ident[:7] != b"\x7fELF\x02\x01\x01" or version != 1:
        raise ValueError("expected a little-endian ELF64 binary")
    if object_type not in (2, 3):
        raise ValueError("expected an ELF executable or dynamic object")
    return fields


def read_program_headers(handle, fields, size):
    program_offset = fields[5]
    header_size, entry_size, count = fields[8:11]
    if (
        header_size != ELF_HEADER.size or entry_size != PROGRAM_HEADER.size
        or not 1 <= count <= 1024 or program_offset < ELF_HEADER.size
        or program_offset + entry_size * count > size
    ):
        raise ValueError("invalid or unsupported ELF program header table")
    handle.seek(program_offset)
    return list(PROGRAM_HEADER.iter_unpack(read_exact(handle, entry_size * count)))


def read_dynamic(handle, headers, file_size):
    segments = [header for header in headers if header[0] == PT_DYNAMIC]
    if len(segments) != 1:
        raise ValueError("expected one dynamic linking segment")
    _, _, offset, _, _, length, _, _ = segments[0]
    if (not 0 < length <= MAX_DYNAMIC_SIZE or length % DYNAMIC_ENTRY.size
            or offset + length > file_size):
        raise ValueError("invalid dynamic linking segment")

    handle.seek(offset)
    entries = {}
    for tag, value in DYNAMIC_ENTRY.iter_unpack(read_exact(handle, length)):
        if tag == DT_NULL:
            break
        if tag in (DT_NEEDED, DT_STRTAB, DT_STRSZ, DT_RPATH, DT_RUNPATH):
            entries.setdefault(tag, []).append(value)
    else:
        raise ValueError("dynamic segment lacks a DT_NULL terminator")

    for tag in (DT_STRTAB, DT_STRSZ):
        if len(entries.get(tag, [])) != 1:
            raise ValueError("expected one dynamic string table address and size")
    address, table_size = entries[DT_STRTAB][0], entries[DT_STRSZ][0]
    if not 0 < table_size <= MAX_STRING_TABLE:
        raise ValueError("invalid dynamic string table size")

    table_offsets = []
    for kind, _, start, virtual, _, bytes_in_file, bytes_in_memory, _ in headers:
        if kind != PT_LOAD or bytes_in_file > bytes_in_memory or start + bytes_in_file > file_size:
            continue
        relative = address - virtual
        if 0 <= relative and relative + table_size <= bytes_in_file:
            table_offsets.append(start + relative)
    if len(table_offsets) != 1:
        raise ValueError("dynamic string table must map to one file-backed load segment")
    handle.seek(table_offsets[0])
    table = read_exact(handle, table_size)

    def strings(tag):
        values = []
        for start in entries.get(tag, []):
            end = table.find(b"\x00", start, start + MAX_DYNAMIC_STRING)
            if end < 0:
                raise ValueError("invalid offset, length, or terminator in dynamic string")
            values.append(table[start:end].decode("utf-8", errors="surrogateescape"))
        return values

    needed = strings(DT_NEEDED)
    if any(not name for name in needed):
        raise ValueError("empty dependency name")
    return {"needed": needed, "rpath": strings(DT_RPATH), "runpath": strings(DT_RUNPATH)}


def inspect(path, target, *, include_dependencies=False):
    expected_machine, _ = TARGETS[target]
    with path.open("rb") as handle:
        size = os.fstat(handle.fileno()).st_size
        fields = read_elf_header(handle)
        machine = fields[2]
        headers = read_program_headers(handle, fields, size)
        interpreter_headers = [(header[2], header[5]) for header in headers if header[0] == PT_INTERP]
        if len(interpreter_headers) != 1:
            raise ValueError("expected one dynamic interpreter segment")
        offset, length = interpreter_headers[0]
        if not 2 <= length <= 256 or offset + length > size:
            raise ValueError("invalid dynamic interpreter segment")
        handle.seek(offset)
        raw = read_exact(handle, length)
        if not raw.endswith(b"\x00") or b"\x00" in raw[:-1]:
            raise ValueError("dynamic interpreter must be a single terminated path")
        interpreter = raw[:-1].decode("ascii")
        report = {
            "target": target,
            "machine": machine,
            "machine_matches": machine == expected_machine,
            "interpreter": interpreter,
            "interpreter_matches": interpreter == INTERPRETER,
            "ok": machine == expected_machine and interpreter == INTERPRETER,
        }
        if include_dependencies:
            report["dynamic"] = read_dynamic(handle, headers, size)
    return report


def target_path(value):
    path = PurePosixPath(value)
    if path.root != "/" or ".." in path.parts or any(c in value for c in "\\:$"):
        raise ValueError(f"expected an absolute target path, got {value!r}")
    return path


def staged_dependency(name, root, directories, machine):
    if name.startswith("/"):
        try:
            candidates = [target_path(name)]
        except ValueError:
            return {"name": name, "status": "unmodelled"}, None
    elif name in (".", "..") or any(c in name for c in "/\\:$"):
        return {"name": name, "status": "unmodelled"}, None
    else:
        candidates = [directory / name for directory in directories]

    for candidate in candidates:
        try:
            path = root.joinpath(*candidate.parts[1:]).resolve()
            if not path.is_relative_to(root):
                return {"name": name, "status": "outside_stage", "path": str(candidate)}, None
            if not path.is_file():
                continue
            with path.open("rb") as handle:
                header = read_elf_header(handle)
            status = "present" if header[1] == 3 and header[2] == machine else "wrong_elf_type_or_machine"
        except (OSError, RuntimeError, ValueError):
            status = "unreadable_elf"
        return {"name": name, "status": status, "path": str(candidate)}, path if status == "present" else None
    return {"name": name, "status": "missing"}, None


def check_stage(report, root, library_dirs, *, transitive=False):
    root = root.resolve(strict=True)
    if not root.is_dir():
        raise ValueError("stage must be a directory")
    directories = [target_path(directory) for directory in library_dirs]
    machine, _ = TARGETS[report["target"]]
    direct = [staged_dependency(name, root, directories, machine) for name in report["dynamic"]["needed"]]
    stage = {
        "library_dirs": library_dirs,
        "direct_dependencies": [edge for edge, _ in direct],
        "ok": all(path is not None for _, path in direct),
    }
    if transitive:
        stage["shared_objects"] = inspect_stage_objects(direct, root, directories, machine)
        stage["ok"] = stage["ok"] and all(obj["ok"] for obj in stage["shared_objects"])
    report["stage"] = stage
    report["ok"] = report["ok"] and stage["ok"]


def inspect_stage_objects(direct, root, directories, machine):
    pending = deque(path for _, path in direct if path is not None)
    inspected = {}
    while pending:
        path = pending.popleft()
        if path in inspected:
            continue
        result = {"path": "/" + path.relative_to(root).as_posix()}
        inspected[path] = result
        try:
            with path.open("rb") as handle:
                size = os.fstat(handle.fileno()).st_size
                fields = read_elf_header(handle)
                headers = read_program_headers(handle, fields, size)
                dynamic = read_dynamic(handle, headers, size)
        except (OSError, ValueError) as error:
            result.update(ok=False, error=str(error))
            continue
        children = [staged_dependency(name, root, directories, machine) for name in dynamic["needed"]]
        result["dependencies"] = [edge for edge, _ in children]
        result["ok"] = all(child is not None for _, child in children)
        pending.extend(child for _, child in children if child is not None and child not in inspected)
    return list(inspected.values())


def probe(target):
    _, variant = TARGETS[target]
    sdk_host = os.environ.get("QNX_HOST")
    sdk_target = os.environ.get("QNX_TARGET")
    if not sdk_host or not sdk_target:
        raise ValueError("load the QNX 8.0 SDP environment before running probe")
    if not (Path(sdk_target) / "usr" / "include" / "sys" / "neutrino.h").is_file():
        raise ValueError("QNX_TARGET does not contain QNX Neutrino headers")
    binary = Path(sdk_host).resolve() / "usr" / "bin" / ("qcc.exe" if os.name == "nt" else "qcc")
    if not binary.is_file():
        raise ValueError("qcc is missing under QNX_HOST/usr/bin")
    source = Path(__file__).with_name("probe.c").resolve()
    with TemporaryDirectory(prefix="qnx-target-check-") as directory:
        output = Path(directory) / "probe"
        subprocess.run(
            [str(binary), "-V" + variant, "-o", str(output), str(source)],
            cwd=directory, check=True, timeout=45,
        )
        return inspect(output, target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="command", required=True)
    audit = subcommands.add_parser("inspect", help="read an existing ELF without executing it")
    audit.add_argument("elf", type=Path)
    audit.add_argument("--dependencies", action="store_true", help="list direct imports and recorded search paths")
    audit.add_argument("--stage", type=Path, help="check direct imports against a staged target filesystem")
    audit.add_argument("--transitive", action="store_true", help="also check imports of staged shared objects")
    audit.add_argument("--library-dir", action="append", default=[], help="absolute target library directory, repeatable")
    compile_probe = subcommands.add_parser("probe", help="cross-compile the QNX-specific sample")
    for command in (audit, compile_probe):
        command.add_argument("--target", required=True, choices=TARGETS)
    args = parser.parse_args()
    try:
        if args.command == "probe":
            report = probe(args.target)
        else:
            if (args.stage is None) != (not args.library_dir):
                parser.error("use --stage and at least one --library-dir together")
            if args.transitive and args.stage is None:
                parser.error("--transitive requires --stage and at least one --library-dir")
            report = inspect(args.elf, args.target, include_dependencies=args.dependencies or args.stage is not None)
            if args.stage is not None:
                check_stage(report, args.stage, args.library_dir, transitive=args.transitive)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}))
        return 2
    print(json.dumps(report, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
