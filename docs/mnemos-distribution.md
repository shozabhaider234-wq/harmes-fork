# Mnemos Agent distribution requirements

This document records the distribution acceptance requirements for Task 2. The candidate exposes `mnemos` alongside the inherited entry points in [pyproject.toml](../pyproject.toml). Use the [Mnemos installer](../scripts/install_mnemos.py) and see the [readiness report](research/mnemos-release-readiness.md) for current verification. The inherited shell and PowerShell installers still target the upstream Hermes repository.

| Area | Required before updating the public README |
|---|---|
| CLI and onboarding | Package `mnemos` and verify it resolves from PATH and starts interactive chat. Verify help, provider setup, first-run behavior and existing-profile compatibility. Document only tested options. |
| Linux and macOS | Publish the real installation command and tested OS, architecture and prerequisite matrix. Test as a fresh user and verify artifact integrity. |
| Windows PowerShell | Publish the tested native PowerShell command. Confirm PATH, named-pipe operation, runtime and C toolchain requirements or bundled alternatives. Document Windows version and architecture coverage. |
| Source | Verify a clean checkout, development setup, Rust build, local embeddings and provider setup on each documented platform. |
| Memory defaults | Decide whether fresh installs enable the optimized profile automatically. Verify memory and learning defaults and that repeat setup and upgrades preserve custom limits, the embedding model pointer and explicit consent settings. |
| Upgrade | Document the command, supported predecessor versions, data/backups, rollback and compatibility with existing Hermes profiles. |
| Uninstall | Document how to remove program files and PATH entries, with separate explicit choices for profile data, memory, transcripts, procedure stores and credentials. |
| Redistribution | Pin asset revisions and hashes. Review model provenance, inherited source ports and the actual contents of each bundle. Ship matching licenses and notices. [Third-party notices](../THIRD_PARTY_NOTICES.md) |
| Publication | Add real links and status badges once public assets and CI run history exist. Verify an install-to-chat round trip and memory recall after relaunch on each advertised platform. |

Keep `team-a-v1.0` and historical research labels tied to the published research baseline. Use **Mnemos Agent** as the public title, **Mnemos** as the short name and **`mnemos`** for the new command once it ships.
