"""Cached API embeddings for the repository's existing EmbeddingBaseline algorithms."""

import hashlib
import json
import os
import time
from pathlib import Path

import numpy as np
from openai import APIConnectionError, APITimeoutError, OpenAI

from src.agents.embedding_baseline import EmbeddingBaseline, cosine_similarity
from src.env.decrypto import WORDLIST

ROOT = Path(__file__).resolve().parents[2]


class APIEmbeddingStore:
    def __init__(self, model, cache_dir=None):
        self.model = model
        self.base_url = os.environ["LLM_BASE_URL"]
        cache = Path(cache_dir) if cache_dir else ROOT / "results/embedding_cache"
        cache.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256(f"{self.base_url}|{model}".encode()).hexdigest()[:20]
        self.path = cache / f"{digest}.npz"
        self.vectors = {}
        if self.path.is_file():
            with np.load(self.path, allow_pickle=False) as saved:
                self.vectors = dict(zip(saved["words"].tolist(), saved["vectors"]))

    def get(self, word):
        return self.vectors[str(word)]

    def preload(self, words, on_batch=None):
        missing = sorted(set(map(str, words)) - self.vectors.keys())
        if not missing:
            return
        client = OpenAI(api_key=os.environ["LLM_API_KEY"], base_url=self.base_url, max_retries=0, timeout=45, default_headers={"Connection": "close"})
        try:
            for offset in range(0, len(missing), 32):
                batch = missing[offset:offset + 32]
                start = time.monotonic()
                for attempt in range(2):
                    try:
                        response = client.embeddings.create(model=self.model, input=batch, encoding_format="float")
                        break
                    except (APIConnectionError, APITimeoutError) as error:
                        if on_batch:
                            on_batch({"kind": "embedding_request", "model": self.model, "method": "embeddings.create", "input": batch, "input_count": len(batch), "encoding_format": "float", "dimensions": None, "usage": None, "elapsed_seconds": round(time.monotonic() - start, 3), "finish_reason": type(error).__name__, "valid": False})
                        if attempt:
                            raise
                        start = time.monotonic()
                rows = sorted(response.data, key=lambda row: row.index)
                if len(rows) != len(batch):
                    raise ValueError("Embedding service returned an unexpected number of vectors.")
                dimensions = {len(row.embedding) for row in rows}
                if len(dimensions) != 1 or not next(iter(dimensions)):
                    raise ValueError("Embedding vectors have inconsistent dimensions.")
                for word, row in zip(batch, rows):
                    vector = np.asarray(row.embedding, dtype=np.float32)
                    if not np.isfinite(vector).all() or np.linalg.norm(vector) == 0:
                        raise ValueError("Embedding service returned a zero or non-finite vector.")
                    self.vectors[word] = vector
                names = sorted(self.vectors)
                pending = self.path.with_suffix(f".{os.getpid()}.tmp")
                with pending.open("wb") as stream:
                    np.savez_compressed(stream, words=np.asarray(names), vectors=np.stack([self.vectors[word] for word in names]))
                pending.replace(self.path)
                event = {
                    "kind": "embedding_request", "model": self.model, "method": "embeddings.create",
                    "input": batch, "input_count": len(batch), "dimensions": next(iter(dimensions)),
                    "encoding_format": "float", "valid": True,
                    "usage": response.usage.model_dump() if response.usage else None,
                    "elapsed_seconds": round(time.monotonic() - start, 3), "finish_reason": "embedded",
                }
                if on_batch:
                    on_batch(event)
        finally:
            client.close()


class APIEmbeddingTeam:
    def __init__(self, model, keywords, seed=0, on_batch=None):
        candidate_file = Path(__file__).with_name("baseline_word_list.txt")
        if candidate_file.is_file():
            words = candidate_file.read_text().splitlines()
            source = "src/agents/baseline_word_list.txt"
        else:
            words = WORDLIST
            source = "src/env/decrypto_words.txt (fallback; baseline_word_list.txt is absent)"
        secret = {word.lower() for word in keywords}
        hints = sorted({str(word).strip() for word in words if str(word).strip() and str(word).lower() not in secret})
        self.store = APIEmbeddingStore(model)
        cached = len(self.store.vectors)
        self.store.preload(hints + keywords, on_batch)
        common = dict(model_name=model, embedding_lookup=self.store.get, seed=seed, k=16, no_repeat_hints=True, allow_target_keyword=False)
        self.encoder = EmbeddingBaseline(role="encoder", hint_words=hints, smart_encoder=True, **common)
        self.decoder = EmbeddingBaseline(role="decoder", global_guess=True, **common)
        self.metadata = {
            "model": model, "algorithm": "Repository EmbeddingBaseline: smart encoder + global Hungarian decoder",
            "source": "src/agents/embedding_baseline.py", "candidate_source": source, "candidate_count": len(hints),
            "dimensions": len(self.store.get(keywords[0])), "initial_k": 16, "seed": seed,
            "no_repeat_hints": True, "secret_keywords_excluded": True, "previously_cached_vectors": cached,
        }

    def encode(self, code, keywords):
        k_before = dict(self.encoder.k_counter)
        fallback_digits = set()
        original_fallback = self.encoder._fallback_hint

        def record_fallback(digit, keyword):
            fallback_digits.add(int(digit))
            return original_fallback(digit, keyword)

        self.encoder._fallback_hint = record_fallback
        try:
            hints = list(map(str, self.encoder.encoder_hint(code, keywords)))
        finally:
            self.encoder._fallback_hint = original_fallback
        selections = []
        for digit, hint in zip(code, hints):
            target = int(digit) - 1
            similarities = [float(cosine_similarity(self.store.get(hint), self.store.get(word))) for word in keywords]
            nearest = sorted(((word, float(cosine_similarity(self.store.get(word), self.store.get(keywords[target])))) for word in self.encoder.hint_embeddings), key=lambda row: row[1], reverse=True)[:k_before[target]]
            selections.append({"digit": int(digit), "keyword": keywords[target], "hint": hint, "selection_mode": "fallback" if int(digit) in fallback_digits else "smart", "similarities": similarities, "margin": similarities[target] - max(value for i, value in enumerate(similarities) if i != target), "top_k": k_before[target], "nearest_candidates": [{"word": word, "similarity": similarity} for word, similarity in nearest]})
        return {"hints": hints}, {"method": "EmbeddingBaseline.encoder_hint / _smart_encoder_hint", "selections": selections}

    def decode(self, hints, keywords, hint_history):
        matrix = [[float(cosine_similarity(self.store.get(hint), self.store.get(word))) for word in keywords] for hint in hints]
        guess = list(map(int, self.decoder.decoder_guess(hints, keywords, hint_history)))
        return {"guess": "-".join(map(str, guess))}, {"method": "EmbeddingBaseline.decoder_global_guess / scipy.optimize.linear_sum_assignment", "hints": hints, "keywords": keywords, "similarity_matrix": matrix, "assignment": guess, "objective": "Maximize total cosine similarity with distinct keyword assignments"}


def decision_text(answer, detail):
    return "Computed by the repository's embedding algorithm; no chat prompt was sent.\n\n" + json.dumps({"answer": answer, "algorithm": detail}, indent=2)
