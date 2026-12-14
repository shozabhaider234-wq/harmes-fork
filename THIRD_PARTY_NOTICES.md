# Third-party notices and research credits

Mnemos Agent inherits the Hermes Agent codebase. The root [MIT license](LICENSE), including Copyright (c) 2025 Nous Research, applies as stated there. Separately licensed files, libraries and model artifacts keep their own terms. This source inventory covers the principal components. A binary or installer needs a manifest and notices for the exact contents it ships.

## Inherited and adapted source

| Project and maintainers | License and use |
|---|---|
| [Hermes Agent](https://github.com/NousResearch/hermes-agent) · Nous Research and contributors | MIT. Directly inherited agent execution, terminal interface, providers, tool and skill framework, profiles and session storage. Include the complete root license and copyright notice in copies or substantial portions. [Upstream license](https://github.com/NousResearch/hermes-agent/blob/main/LICENSE) |
| [Claude Plugins Official](https://github.com/anthropics/claude-plugins-official) · Anthropic, PBC | Apache-2.0. The inherited security-guidance plugin includes upstream patterns. Preserve its [NOTICE](plugins/security-guidance/NOTICE) and [LICENSE](plugins/security-guidance/LICENSE) with the component. |
| Hermes Achievements contributors | Separately attributed inherited plugin. Preserve its [MIT license and copyright notice](plugins/hermes-achievements/LICENSE). |
| [Prime Agent](https://github.com/PrimeIntellect-ai/prime-agent) · Prime Intellect and contributors | MIT. The inherited Hermes tree identifies ports for [reasoning capability detection](https://github.com/PrimeIntellect-ai/prime-agent/pull/1258), [update reporting](https://github.com/PrimeIntellect-ai/prime-agent/pull/630) and [ACP path handling](https://github.com/PrimeIntellect-ai/prime-agent/pull/628) and [message IDs](https://github.com/PrimeIntellect-ai/prime-agent/pull/1781). The procedural learning implementation separately uses Prime's continual harness as a design reference. The MIT license at all four merge commits credits Copyright (c) 2025 Mario Zechner and Copyright (c) 2026 Prime Intellect. Mnemos includes the [exact historical license](notices/prime-agent/LICENSE). |

The Prime Agent references and corresponding inherited Hermes commits are recorded here.

| Prime PR | Prime merge commit | Inherited Hermes commit |
|---|---|---|
| #628 | `2afb8855311924825a7921216902a65cce039b8e` | `1995207470` |
| #630 | `01a58cb6d8bcd65a230359f3e6af9468c1887368` | `64cfa38fa6` |
| #1258 | `91977ebf065d74ea0defbbba3bf5638a130d7983` | `314968f5fb` |
| #1781 | `b5ee2f81a59510e7225a0db10d65102e91e98803` | `4a1e44dd2f` |

## Architecture and research

- [jcode](https://github.com/1jehuang/jcode) by 1jehuang and contributors (MIT) is a reference for record design and embeddings. The [memory core design](memd/crates/memcore/DESIGN.md) records specific design departures. The inspected evidence supports design credit. Exact source provenance for early similarities remains unverified.
- [Recursive Language Models](https://arxiv.org/abs/2512.24601) by Alex L. Zhang, Tim Kraska and Omar Khattab informed the use of selective access to external context. Mnemos uses retrieval, bounded context packages and progressive access. The citation credits research ideas.
- MemoryAgentBench, LongMemEval and MemoryArena informed the evaluation methodology. The project uses its own synthetic fixtures and reports its results in the [benchmark report](docs/research/memory-architecture-benchmark.md).

## Embeddings and storage

| Component | License and role |
|---|---|
| [MiniLM](https://github.com/microsoft/unilm/tree/master/minilm) · Microsoft Research and collaborators | Model architecture reference. Runtime weights come from the distributions below. |
| [all-MiniLM-L6-v2](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2) · Sentence Transformers contributors | Apache-2.0 model card. Base model for the 384-dimensional embeddings. |
| [Qdrant ONNX export](https://huggingface.co/Qdrant/all-MiniLM-L6-v2-onnx) · Qdrant | Apache-2.0 model card. The installed FP32 model was matched by checksum in the [model comparison](benchmarks/remaining_experiments/REPORT.md). The [fetch script](memd/scripts/fetch_models.sh) defaults to the archive in the [sematic-search model-v1 release](https://github.com/hammaddaftab/sematic-search/releases/tag/model-v1). |
| [Xenova ONNX export](https://huggingface.co/Xenova/all-MiniLM-L6-v2) · Xenova | Apache-2.0 model card. The optimized manual setup and final benchmark use the INT8 variant. The [technical guide](TEAM_A_README.md#6-running-the-optimized-architecture) records the model checksum. |
| [ONNX Runtime](https://github.com/microsoft/onnxruntime) · Microsoft and contributors | MIT. Dynamic inference library loaded via the Rust bindings. A distributed library needs its matching copyright, [license](https://github.com/microsoft/onnxruntime/blob/main/LICENSE) and [third-party notices](https://github.com/microsoft/onnxruntime/blob/main/ThirdPartyNotices.txt) from the shipped release. |
| [SQLite and FTS5](https://github.com/sqlite/sqlite) · SQLite authors | SQLite engine source is [public domain](https://www.sqlite.org/copyright.html). Bundled SQLite stores records and supports [FTS5](https://www.sqlite.org/fts5.html) keyword indexes and transcript search. SQLite's repository also identifies separately licensed build tooling. |
| [sqlite-vec](https://github.com/asg017/sqlite-vec) · Alex Garcia and contributors | MIT OR Apache-2.0. The pinned Rust dependency compiles the vector extension used by the store. The crate archive omits the license files, so Mnemos includes the [MIT](notices/sqlite-vec-0.1.6/LICENSE-MIT) and [Apache-2.0](notices/sqlite-vec-0.1.6/LICENSE-APACHE) texts from upstream v0.1.6. |

## Principal runtime dependencies

The exact Rust resolution is in [Cargo.lock](memd/Cargo.lock), with direct dependencies in the [core](memd/crates/memcore/Cargo.toml) and [daemon](memd/crates/memd/Cargo.toml) manifests.

| Dependency and maintainers | License and role |
|---|---|
| [rusqlite and libsqlite3-sys](https://github.com/rusqlite/rusqlite) · rusqlite contributors | MIT. SQLite bindings and bundled SQLite build. |
| [fastembed](https://github.com/Anush008/fastembed-rs) · FastEmbed contributors | Apache-2.0. Tokenization, pooling and inference integration. |
| [ort](https://github.com/pykeio/ort) · pyke.io and contributors | MIT OR Apache-2.0. Rust bindings for the dynamic ONNX Runtime library. |
| [Serde](https://github.com/serde-rs/serde) and [serde_json](https://github.com/serde-rs/json) · Serde contributors | MIT OR Apache-2.0. Record serialization and JSON IPC. |
| [Chrono](https://github.com/chronotope/chrono) · Chronotope contributors | MIT OR Apache-2.0. Timestamps. |
| [Rand](https://github.com/rust-random/rand) · Rust Random contributors | MIT OR Apache-2.0. Randomness utilities. |
| [windows-sys](https://github.com/microsoft/windows-rs) · Microsoft and contributors | MIT OR Apache-2.0. Windows APIs for named pipes and access control. |

The Python memory client uses the standard library for IPC, SQLite and background coordination, and the inherited Hermes provider APIs for model calls. Principal inherited Python dependencies include [OpenAI's SDK](https://github.com/openai/openai-python) (Apache-2.0), the optional [Anthropic SDK](https://github.com/anthropics/anthropic-sdk-python) (MIT), [HTTPX](https://github.com/encode/httpx) (BSD-3-Clause), [Pydantic](https://github.com/pydantic/pydantic) (MIT), [Rich](https://github.com/Textualize/rich) (MIT) and [PyYAML](https://github.com/yaml/pyyaml) (MIT). Their maintainers are credited in their repositories. The dependency groups, environment markers and optional integrations are in [pyproject.toml](pyproject.toml), with Python resolution in [uv.lock](uv.lock).

## Redistribution follow-up

The identified MIT, BSD and Apache components can be distributed alongside the MIT project when the applicable component terms are satisfied. Preserve copyright and license text from the versions shipped. For Apache-2.0 components, carry required notices and mark modified files as applicable. For BSD components, retain the required notices in source and accompanying binary materials. Upstream license links identify the authoritative texts and supplement the notices included with a distribution.

The Mnemos bundle sources all five embedding files from the pinned [Xenova revision](https://huggingface.co/Xenova/all-MiniLM-L6-v2/tree/751bff37182d3f1213fa05d7196b954e230abad9). The [file manifest](scripts/mnemos_assets.py) pins individual SHA-256 values for the INT8 ONNX graph, tokenizer, tokenizer configuration, special-token map and model config. The graph matches the benchmark checksum. The bundle includes the [Apache-2.0 text](notices/minilm/LICENSE) and [model notice](notices/minilm/NOTICE).

Each candidate carries the platform ONNX Runtime distribution notices and a Cargo dependency inventory with the notices present in the resolved crates. Python dependencies are installed into an isolated environment from the source lock, retaining the distributions' installed metadata and license files. Review individual candidate outputs before publication. [Task 2 requirements](docs/mnemos-distribution.md)
