# Records the submission video: real commands, real QNX SDP 8.0 binaries.
# Run from the repo root: vhs demo/demo.tape
Output demo/qnx-target-check-demo.mp4
Require python3
Require jq
Set Shell "bash"
Set FontSize 22
Set Width 1600
Set Height 900
Set Padding 30
Set TypingSpeed 35ms
Set Theme "Catppuccin Mocha"

Hide
Type "export PS1='$ ' && rm -rf samples report.json && clear" Enter
Show

Type "# QNX Target Check: is this binary really ready for a QNX 8.0 target?" Enter
Sleep 2s
Type "# Same CPU is not enough. A Linux AArch64 build has the wrong loader and fails on the target." Enter
Sleep 3s
Type "# Step 1: fetch curl as published for QNX SDP 8.0 (and Debian's arm64 curl), SHA-256 pinned." Enter
Type "python3 verify_public_samples.py --keep samples" Enter
Sleep 12s
Type "clear" Enter
Type "# Step 2: inspect the real QNX 8.0 AArch64 curl binary." Enter
Type "python3 target_check.py inspect samples/curl-aarch64 --target aarch64 --dependencies | jq '{machine_matches, interpreter, ok, needed: .dynamic.needed}'" Enter
Sleep 6s
Type "# QNX loader /usr/lib/ldqnx-64.so.2, ELF machine 183 (AArch64): ready." Enter
Sleep 3s
Type "clear" Enter
Type "# Step 3: the Debian arm64 curl. Same CPU, wrong OS." Enter
Type "python3 target_check.py inspect samples/curl-debian --target aarch64; echo exit=$?" Enter
Sleep 6s
Type "# Caught before it is copied to the target: Linux loader, exit 1." Enter
Sleep 3s
Type "clear" Enter
Type "# Step 4: a target filesystem stage that only contains libcurl. Trace the whole dependency graph." Enter
Type "python3 target_check.py inspect samples/curl-aarch64 --target aarch64 --stage samples/stage-aarch64 --library-dir /usr/lib/wolfssl --transitive > report.json; echo exit=$?" Enter
Sleep 2s
Type `jq -c '.stage.shared_objects[] | {path, missing: [.dependencies[] | select(.status=="missing") | .name]}' report.json` Enter
Sleep 8s
Type "# libcurl is staged, but it needs five libraries the stage is missing. Found on the host, no target needed." Enter
Sleep 4s
Type "clear" Enter
Type "python3 -m unittest -q 2>&1 | tail -1" Enter
Sleep 3s
Type "# 14 tests pass. Pure Python, standard library only, MIT licence." Enter
Sleep 4s
