import tempfile
import unittest
from pathlib import Path

from target_check import DYNAMIC_ENTRY, ELF_HEADER, INTERPRETER, PROGRAM_HEADER, check_stage, inspect


def fixture(machine, interpreter):
    text = interpreter.encode("ascii") + b"\x00"
    ident = b"\x7fELF\x02\x01\x01" + b"\x00" * 9
    offset = ELF_HEADER.size + PROGRAM_HEADER.size
    elf = ELF_HEADER.pack(ident, 3, machine, 1, 0, ELF_HEADER.size, 0, 0,
                          ELF_HEADER.size, PROGRAM_HEADER.size, 1, 0, 0, 0)
    phdr = PROGRAM_HEADER.pack(3, 0, offset, 0, 0, len(text), len(text), 1)
    return elf + phdr + text


def dynamic_fixture(*, table=None, invalid_table=False, terminate=True, imports=None):
    interpreter = INTERPRETER.encode("ascii") + b"\x00" if imports is None else b""
    virtual_base = 0x400000
    if imports is None:
        if table is None:
            table = b"\x00libtest.so.1\x00/proc/boot/libdemo.so.2\x00/lib\x00$ORIGIN/lib\x00"
        entries = [(1, 1), (1, 14), (15, 38), (29, 43)]
    else:
        table = bytearray(b"\x00")
        entries = []
        for name in imports:
            entries.append((1, len(table)))
            table.extend(name.encode("ascii") + b"\x00")
    count = 3 if interpreter else 2
    interpreter_offset = ELF_HEADER.size + count * PROGRAM_HEADER.size
    table_offset = interpreter_offset + len(interpreter)
    dynamic_offset = table_offset + len(table)
    table_address = virtual_base + (0x10000 if invalid_table else table_offset)
    entries.extend([(5, table_address), (10, len(table))])
    if terminate:
        entries.append((0, 0))
    dynamic = b"".join(DYNAMIC_ENTRY.pack(*entry) for entry in entries)
    size = dynamic_offset + len(dynamic)
    ident = b"\x7fELF\x02\x01\x01" + b"\x00" * 9
    elf = ELF_HEADER.pack(ident, 3, 183, 1, 0, ELF_HEADER.size, 0, 0,
                          ELF_HEADER.size, PROGRAM_HEADER.size, count, 0, 0, 0)
    program_headers = [
        (1, 0, 0, virtual_base, 0, size, size + 0x20000, 1),
        (2, 0, dynamic_offset, virtual_base + dynamic_offset, 0, len(dynamic), len(dynamic), 1),
    ]
    if interpreter:
        program_headers.insert(0, (3, 0, interpreter_offset, 0, 0, len(interpreter), len(interpreter), 1))
    headers = b"".join(PROGRAM_HEADER.pack(*header) for header in program_headers)
    return elf + headers + interpreter + table + dynamic


class InspectTests(unittest.TestCase):
    def check(self, data, target="aarch64", **options):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "fixture"
            path.write_bytes(data)
            return inspect(path, target, **options)

    def test_arm64_loader(self):
        self.assertTrue(self.check(fixture(183, INTERPRETER))["ok"])

    def test_x64_loader(self):
        self.assertTrue(self.check(fixture(62, INTERPRETER), "x86_64")["ok"])

    def test_wrong_architecture(self):
        self.assertFalse(self.check(fixture(62, INTERPRETER))["machine_matches"])

    def test_linux_loader(self):
        report = self.check(fixture(183, "/lib/ld-linux-aarch64.so.1"))
        self.assertTrue(report["machine_matches"])
        self.assertFalse(report["interpreter_matches"])
        self.assertFalse(report["ok"])

    def test_truncated_interpreter(self):
        with self.assertRaises(ValueError):
            self.check(fixture(183, INTERPRETER)[:-2])

    def test_rejects_malformed_header(self):
        with self.assertRaises(ValueError):
            self.check(b"unexpected file")

    def test_dynamic_imports_and_paths_use_file_backed_virtual_addresses(self):
        report = self.check(dynamic_fixture(), include_dependencies=True)
        self.assertEqual(report["dynamic"], {
            "needed": ["libtest.so.1", "/proc/boot/libdemo.so.2"],
            "rpath": ["/lib"], "runpath": ["$ORIGIN/lib"],
        })

    def test_dynamic_string_table_cannot_use_memory_only_bytes(self):
        with self.assertRaisesRegex(ValueError, "file-backed"):
            self.check(dynamic_fixture(invalid_table=True), include_dependencies=True)

    def test_dynamic_entries_require_terminator(self):
        with self.assertRaisesRegex(ValueError, "DT_NULL"):
            self.check(dynamic_fixture(terminate=False), include_dependencies=True)

    def test_dynamic_strings_require_terminator_inside_the_table(self):
        table = b"\x00libtest.so.1\x00/proc/boot/libdemo.so.2\x00/lib\x00$ORIGIN/lib"
        with self.assertRaisesRegex(ValueError, "terminator in dynamic string"):
            self.check(dynamic_fixture(table=table), include_dependencies=True)

    def test_stage_checks_direct_filenames_and_elf_architecture(self):
        report = self.check(dynamic_fixture(), include_dependencies=True)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "system/lib").mkdir(parents=True)
            (root / "proc/boot").mkdir(parents=True)
            # The stage gate only checks ELF object type and architecture.
            (root / "system/lib/libtest.so.1").write_bytes(fixture(62, INTERPRETER))
            (root / "proc/boot/libdemo.so.2").write_bytes(fixture(183, INTERPRETER))
            check_stage(report, root, ["/system/lib"])
            states = [item["status"] for item in report["stage"]["direct_dependencies"]]
            self.assertEqual(states, ["wrong_elf_type_or_machine", "present"])
            self.assertFalse(report["ok"])

    def test_stage_reports_missing_file_and_does_not_follow_symlink_out(self):
        report = self.check(dynamic_fixture(), include_dependencies=True)
        with tempfile.TemporaryDirectory() as folder:
            parent = Path(folder)
            root = parent / "stage"
            (root / "lib").mkdir(parents=True)
            outside = parent / "outside.so"
            outside.write_bytes(fixture(183, INTERPRETER))
            try:
                (root / "lib/libtest.so.1").symlink_to(outside)
            except (NotImplementedError, OSError) as error:
                self.skipTest(f"cannot create symlink: {error}")
            check_stage(report, root, ["/lib"])
            states = [item["status"] for item in report["stage"]["direct_dependencies"]]
            self.assertEqual(states, ["outside_stage", "missing"])
            self.assertFalse(report["ok"])

    def test_transitive_stage_checks_cycle_and_reports_unavailable_child(self):
        report = self.check(dynamic_fixture(), include_dependencies=True)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "lib").mkdir()
            (root / "proc/boot").mkdir(parents=True)
            (root / "lib/libtest.so.1").write_bytes(dynamic_fixture(imports=("libcycle.so", "libleaf.so")))
            (root / "proc/boot/libdemo.so.2").write_bytes(dynamic_fixture(imports=("libleaf.so",)))
            (root / "lib/libcycle.so").write_bytes(dynamic_fixture(imports=("libtest.so.1",)))
            leaf = root / "lib/libleaf.so"
            leaf.write_bytes(dynamic_fixture(imports=()))
            check_stage(report, root, ["/lib"], transitive=True)
            self.assertTrue(report["ok"])
            self.assertEqual([obj["path"] for obj in report["stage"]["shared_objects"]], [
                "/lib/libtest.so.1", "/proc/boot/libdemo.so.2", "/lib/libcycle.so", "/lib/libleaf.so",
            ])

            leaf.unlink()
            report = self.check(dynamic_fixture(), include_dependencies=True)
            check_stage(report, root, ["/lib"])
            self.assertTrue(report["ok"])
            check_stage(report, root, ["/lib"], transitive=True)
            self.assertFalse(report["ok"])
            failures = [obj["dependencies"][-1] for obj in report["stage"]["shared_objects"] if not obj["ok"]]
            self.assertEqual(failures, [{"name": "libleaf.so", "status": "missing"}] * 2)

    def test_transitive_stage_reports_bad_dynamic_section_on_shared_object(self):
        report = self.check(dynamic_fixture(), include_dependencies=True)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "libtest.so.1").write_bytes(dynamic_fixture(imports=(), terminate=False))
            (root / "proc/boot").mkdir(parents=True)
            (root / "proc/boot/libdemo.so.2").write_bytes(dynamic_fixture(imports=()))
            check_stage(report, root, ["/"])
            self.assertTrue(report["ok"])
            check_stage(report, root, ["/"], transitive=True)
            self.assertFalse(report["ok"])
            shared, healthy = report["stage"]["shared_objects"]
            self.assertFalse(shared["ok"])
            self.assertIn("DT_NULL", shared["error"])
            self.assertTrue(healthy["ok"])


if __name__ == "__main__":
    unittest.main()
