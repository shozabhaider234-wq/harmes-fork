# Mnemos release readiness

## Packaging

The [Mnemos release workflow](../../.github/workflows/mnemos-release.yml) builds review artifacts from the selected commit and has read-only repository permissions. A stable build requires an annotated `mnemos-vMAJOR.MINOR.PATCH` tag in the Mnemos repository. A manual dispatch makes a development candidate. The workflow tests the locked Rust workspace, builds memd with the local embedding feature, verifies the platform ONNX Runtime and all model checksums, tests installation from the ZIP, and uploads the ZIP and SHA-256 as Actions artifacts. Publication is a separate reviewed operation.

The bootstrap installer verifies the archive, builds Python through the inherited package manager and binds a small launcher to the resulting environment. The archive contains the tracked source layout the existing agent expects, its own release metadata, and the exact-source native daemon. Python distributions install from the lock into each candidate's environment. Each candidate owns its base interpreter, which avoids replacing a runtime held open by Windows. The repository's inherited wheel build restriction remains in place. No PyPI release name or account is configured.

`mnemos` sets the separate Mnemos root before the inherited CLI reads its profile. The interactive Python terminal retains its layout, stream handling and commands. Product labels change in the compact and full banners, welcome message, setup header, help and version. Existing named profiles stay within the Mnemos root. Existing Hermes credentials and session databases are separate.

When a chat starts, Mnemos validates the native runtime and stages the provider and its optimized defaults. Existing explicit settings and an existing embedding pointer are preserved. The inherited provider handles named pipes or Unix sockets and compatible-daemon attachment. Startup errors surface before interactive chat, with the path to the daemon log. The inherited updater and uninstaller are blocked from the Mnemos entry point.

## Native and model assets

| Target | Bundle input | Candidate status |
|---|---|---|
| Windows x64 | Native memd and Microsoft ONNX Runtime 1.31.1 | Local Windows 11 candidate installed and exercised. The local daemon was built with the GNU toolchain. The CI MSVC build needs its own receipt. |
| Linux x64 and ARM64 | Native memd and matching ONNX Runtime CPU archive | Workflow configured, clean runner validation pending |
| macOS Apple Silicon | Native memd and matching ONNX Runtime CPU archive | Workflow configured, clean runner validation pending |
| macOS Intel | No pinned Intel asset in the selected ONNX Runtime release | Source compatibility unverified |
| Other targets | Source only where the toolchain and runtime work | Unsupported by candidate installer |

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

1. Run the candidate workflow from the exact commit for review. Review the install-test logs and native notice inventory on each target.
2. Validate the interactive console, persistent memory across sessions and an authenticated provider on every platform advertised as supported.
3. After maintainer approval, create an annotated `mnemos-v1.0.0` tag at the approved commit and run the release candidate workflow on that tag. The tag and release are separate from `team-a-v1.0`.
4. Review the resulting SHA-256 files, platform matrix and release notes. Publish only approved assets under the Mnemos release, then replace candidate documentation links with confirmed download URLs.

No public assets are available at the time of this report. The binary candidates are separate from the inherited Hermes release jobs.
