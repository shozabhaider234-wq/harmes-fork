# Mnemos release readiness

## Packaging

The [Mnemos release workflow](../../.github/workflows/mnemos-release.yml) builds review artifacts from the selected commit and has read-only repository permissions. The release branch builds the version in `mnemos-version` without a tag. The tag-triggered workflow verifies that an annotated release tag matches that version. A manual dispatch makes a development candidate. The workflow tests the locked Rust workspace, builds memd with the local embedding feature, verifies the platform ONNX Runtime and all model checksums, tests installation from the ZIP, and uploads the ZIP and SHA-256 as Actions artifacts. Publication is a separate reviewed operation.

The bootstrap installer verifies the archive, builds Python through the inherited package manager and binds a small launcher to the resulting environment. The archive contains the tracked source layout the existing agent expects, its own release metadata, and the exact-source native daemon. Python distributions install from the lock into each candidate's environment. Each candidate owns its base interpreter, which avoids replacing a runtime held open by Windows. The repository's inherited wheel build restriction remains in place. No PyPI release name or account is configured.

`mnemos` sets the separate Mnemos root before the inherited CLI reads its profile. The interactive Python terminal retains its layout, stream handling and commands. Product labels change in the compact and full banners, welcome message, setup header, help and version. Existing named profiles stay within the Mnemos root. Existing Hermes credentials and session databases are separate.

When a chat starts, Mnemos validates the native runtime and stages the provider and its optimized defaults. Existing explicit settings and an existing embedding pointer are preserved. The inherited provider handles named pipes or Unix sockets and compatible-daemon attachment. Startup errors surface before interactive chat, with the path to the daemon log. The inherited updater and uninstaller are blocked from the Mnemos entry point.

## Native and model assets

[Third-party notices](../../THIRD_PARTY_NOTICES.md) covers the exact Prime Agent port notices and model attribution. The [asset manifest](../../scripts/mnemos_assets.py) pins the INT8 graph and its four companion files to the same Xenova revision. The model's bytes match the benchmark. The release packager carries the matching ONNX Runtime license and third-party notices, a Cargo inventory and the license files in its resolved platform crates. Python packages keep notices installed from their original distributions. Verify this inventory against the actual artifacts under review, including applicable system runtime prerequisites.

## Build from source

Run these from the desired clean source revision with Git, Python, Rust/Cargo and a platform C toolchain. The archive builder accepts `--ort-archive` for a local copy of the pinned Microsoft archive. It still verifies the SHA-256.

```bash
cargo test --manifest-path memd/Cargo.toml --workspace --no-default-features --locked
cargo build --manifest-path memd/Cargo.toml -p memd --release --locked
python scripts/build_mnemos_release.py --target "$(rustc -vV | sed -n 's/^host: //p')" \
  --daemon memd/target/release/memd --out dist --version 1.0.0.dev0
```

For Windows use the selected native toolchain's target triple and `memd/target/release/memd.exe`. The native Microsoft build requires the Visual Studio C++ tools. Run `python scripts/smoke_mnemos_install.py dist` against the new bundle. Follow the [README installation commands](../../README.md#installation) for interactive use.

## Installation and upgrade

The same Python installer supports a local path and an HTTPS asset URL, plus the matching SHA-256. It can retain multiple installations for activation by archive hash. Run it from a directory outside the source checkout for validation. PowerShell users can run the companion script with `-AddToUserPath` if they want the PATH change to persist. On Unix, put the reported launcher directory on PATH in the current shell or your normal shell login configuration.

Profiles use a separate data directory. Upgrading or removing the application does not remove that directory. For upgrades that change SQLite or embedding formats, back up the profile first. If Windows reports that a daemon executable is in use during an upgrade, exit agent sessions and stop the Mnemos process for that profile before retrying. A local ZIP contains all model and ONNX files, but initial Python dependency provisioning still requires network access or the corresponding populated package cache.

## Verification and publication

### Platform validation

The [1.0.0 candidate run](https://github.com/shozabhaider234-wq/mnemos-agent/actions/runs/49360518007) built source `43abf55fa38ebedf200d3d29f4ce822441a5e93b`. Windows x64, Linux x64 and Linux ARM64 passed on clean hosted runners. Each passing lane tested the Rust workspace, installed its platform ZIP outside the checkout, launched the branded terminal through a native pseudo-terminal, and started the native INT8 daemon. A deterministic local provider drove separate memory write and recall sessions with an upgrade between them. Uninstall preserved the profile. The procedure evaluation and retrieval fixture ran separately.

| Platform | Build | Installation | CLI | Interactive terminal | Rust daemon | INT8 embeddings | Memory persistence | Procedural learning | Upgrade | Uninstall |
|---|---|---|---|---|---|---|---|---|---|---|
| Windows x64 | Pass (MSVC) | Pass | Pass | Pass | Pass | Pass | Pass (fixture; earlier local live Codex) | Pass (live evaluator and policy fixture) | Pass | Pass |
| Linux x64 | Pass | Pass | Pass | Pass | Pass | Pass | Pass (fixture) | Untested on target | Pass | Pass |
| Linux ARM64 | Pass | Pass | Pass | Pass | Pass | Pass | Pass (fixture) | Untested on target | Pass | Pass |
| macOS Apple Silicon | Queued before runner assignment | Untested | Untested | Untested | Untested | Untested | Untested | Untested | Untested | Untested |
| macOS Intel | Skipped (no pinned runtime) | Skipped | Skipped | Skipped | Skipped | Skipped | Skipped | Skipped | Skipped | Skipped |

The earlier Linux x64 failure came from an ONNX Runtime `.pc` file being mistaken for a native library during packaging. The packager now selects native files from the proper archive directory. The [regression run](https://github.com/shozabhaider234-wq/mnemos-agent/actions/runs/49358254979) and the 1.0.0 candidate both passed the installation test. Apple Silicon is excluded pending a completed native installation. Microsoft's pinned ONNX Runtime 1.31.1 release has no Intel macOS asset.

### Review assets

Download the matching Actions artifact and extract its platform ZIP and companion `.zip.sha256` before following the [installation commands](../../README.md#installation). The checksums here apply to the platform ZIP inside the Actions download.

| Platform ZIP | Bytes | SHA-256 |
|---|---:|---|
| `mnemos-1.0.0-windows-x64.zip` | 97,809,087 | `d2c120214515b2e500a1144560934e09a81a93238be8ba6b7db70102b10fb5e3` |
| `mnemos-1.0.0-linux-x64.zip` | 106,027,203 | `ed53feffbd19b95f565c8cf5925315ba1e7f51f7769dbcab1c79555fe3fb8142` |
| `mnemos-1.0.0-linux-arm64.zip` | 104,706,864 | `440ab6eb2f673ad7225a37969fdd68e13b1b491b612032863e386f394a80160f` |

### Procedural learning and branch audit

- The two focused trajectory tests passed on Windows. A simulated schema-migration correction and a successful verification tool result entered the existing trajectory evaluator. The evaluator response was deterministic. The existing policy verified the references, promoted the procedure and retrieved it for a later relevant query. An unrelated query returned no guidance. After reporting both tests passed, the runner hit a permissions error saving its timing cache.
- A targeted live test used the isolated OpenAI Codex profile and `gpt-6-luna`. The synthetic trajectory used actual SQLite tool evidence: renaming a column broke the old reader, then preserving the legacy column, adding and backfilling the new one, and verifying both readers corrected the failure. The registered evaluator completed one operation and the existing policy activated a procedure. A fresh session query retrieved the guidance; an unrelated query returned none. This was a focused harness test of evaluation, activation and retrieval, separate from the installed terminal smoke.
- The branch audit found no new credential files, temporary profiles, binary artifacts or machine-specific development paths in changes relative to the sanitized main. The published baseline already contains the branch authorship identity. The candidate workflow only uploads Actions artifacts and uses read-only repository permissions.

### Local validation

- The Windows candidate installed from a ZIP into a fresh application prefix and lock-resolved Python environment outside the checkout. The PowerShell installer exposed the CLI on the current process PATH. Help, version, daemon startup, repeat installation, repeat memory setup and uninstall were exercised. Four simultaneous first launches all reported healthy and shared one daemon.
- A Windows ConPTY session opened the branded terminal with `mnemos`, accepted keyboard input and streamed a response from a local protocol fixture. A separate empty profile offered the built-in provider setup. The existing terminal and execution loop were used.
- The upgrade from `1.0.0.dev2` to `1.0.0.dev3` retained custom storage settings and the INT8 embedding pointer. Reactivating either version launched its own previously installed interpreter.
- The installer rejected a deliberately incorrect ZIP checksum. The launch check rejected a changed bundled tokenizer configuration even with a compatible daemon already running. A damaged profile copy was restored from the verified bundle at launch.
- A real OpenAI Codex login was created in an isolated profile. The installed CLI used `gpt-6-luna` to write one synthetic release canary through `memd_memory`, then retrieved the exact value through the same tool in another process and a different session. The retrieval prompt did not contain the value. The session database contained two sessions and indexed the canary in FTS5.
- Installed memory checks verified hybrid search, FTS5 transcript search and a 225-token live startup snapshot within the 1,500-token limit. A separate disposable profile verified standing user memory, retrievable semantic memory and episodic storage. Its startup snapshot included the standing preference.
- The live learning database recorded both trajectories and two jobs. The gate finished both with an empty outcome. Procedure promotion was outside the scope of that smoke. The focused configuration tests exercised lean review and the previous setup's key-preservation regression.
- The Windows Rust suite passed all 41 tests, including both model-dependent tests with the pinned INT8 model. The Python test runner reported 13 passed tests and zero failures, followed by a sandbox denial when saving its worktree timing cache.
- The PyPI JSON endpoint returned HTTP 404 for `mnemos-agent` during review. This establishes no package ownership. Candidate publishing uses GitHub assets.

The local Windows x64 review archive is `mnemos-1.0.0.dev3-windows-x64.zip` from source `7d9c42df09`. Its SHA-256 is `34598310e05027a5e3e7448149d4c34f337ad8147efa49e43688fb43872b87cf`. The local build reused the native daemon from the identical Rust inputs and includes the MinGW runtime notices. A check of the archive file list found no credential files or user session and memory databases.

### Publication procedure

1. Review the three passing lanes and their notice inventories. Confirm the archive and companion checksum for each approved platform against the table.
2. After maintainer approval, create the annotated tag `mnemos-v1.0.0` at `43abf55fa38ebedf200d3d29f4ce822441a5e93b`. Push only that tag and inspect the read-only tagged build. The tag and release are separate from `team-a-v1.0`.
3. Prepare the GitHub Release from the approved tag. Upload only the reviewed platform ZIPs and checksums. Confirm asset filenames and hashes before publishing. If using rebuilt ZIPs, review and record their own hashes.
4. After publication, verify anonymous downloads and HTTPS installation, then update README with the verified release links.

Windows x64, Linux x64 and Linux ARM64 are candidates for the initial release. There is no public release or release tag at this checkpoint.
