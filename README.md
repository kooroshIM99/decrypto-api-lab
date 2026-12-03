![DECRYPTO API Lab: architecture overview](docs/assets/overview.svg)

# DECRYPTO API Lab

**Inspect how encoders, decoders, and interceptors cooperate and compete across a game.**

Python · API Model Adapters · Embeddings · Hungarian Matching · Trace Viewer

A local extension of [facebookresearch/decrypto](https://github.com/facebookresearch/decrypto) with API model configuration, resumable step-by-step games, an embedding baseline adapter, and a browser trace viewer.

**The Decrypto game, benchmark, and original agent implementations are upstream work.** This project focuses on the local API and inspection layer described below.

## Local additions

| Addition | Purpose |
| --- | --- |
| API role configuration | Run encoder, decoder, and interceptor through configured endpoints. |
| Step execution and resume | Preserve private role histories and continue a saved game. |
| Embedding adapter and cache | Supply remote embeddings to the original baseline logic. |
| Browser viewer | Inspect requests, role-visible information, decisions, and round outcomes. |
| Local HTTP controls | Reject cross-origin mutations and prevent duplicate active runs. |

## Interaction model

```mermaid
flowchart TD
  Secret[Shared secret words] --> Encoder[Encoder]
  Encoder --> Hints[Public hints]
  Hints --> Decoder[Decoder with secret words]
  Hints --> Eve[Interceptor without secret words]
  Decoder --> Judge[Game rules and round outcome]
  Eve --> Judge
  Judge --> History[Separate private role histories]
  History --> Encoder
  History --> Viewer[Trace viewer]
```

Separate histories matter: using the same model for multiple roles must not accidentally reveal information a role should not see.

## Setup and local viewer

Use Python 3.11 for the local API extension. The API requirements avoid requiring CUDA, vLLM, or local model weights.

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-api.lock
cp .env.example .env
python local.py serve --port 8765
```

Open `http://127.0.0.1:8765`. Configure `LLM_API_KEY`, `LLM_BASE_URL`, and `LLM_MODEL_NAME` before starting a live game. Recorded examples can be inspected separately from new paid model runs.

Use `python local.py --help` and `python step_test.py --help` for the command surface. The original [upstream README](https://github.com/facebookresearch/decrypto/blob/main/README.md) documents the benchmark itself; [LOCAL_SETUP.md](LOCAL_SETUP.md) records the local extension and its experiment notes.

## Verification

```bash
python -m unittest discover -s tests -q
```

**Recorded local audit — 2026-12-03:** 5 extension tests passed. They exercise game continuation, role history separation, stopping conditions, HTTP mutation controls, ordered embedding caching, and integration with the original encoder/decoder behavior. API responses are simulated in these tests.

Historical example games are demonstrations, not a benchmark leaderboard result. The embedding demonstration used a documented candidate vocabulary because the upstream baseline word-list file was unavailable; it is not an exact reproduction of that unpublished vocabulary setting.

## Attribution and license

Upstream: [facebookresearch/decrypto](https://github.com/facebookresearch/decrypto). Preserve its attribution and the existing [CC BY-NC 4.0 license](LICENSE) when distributing the derived checkout. The adapter, local runner, viewer, and tests are the specific additions to highlight in a portfolio.
