"""Offline checks for game continuation, termination, and the local HTTP API."""

import copy
import io
import json
import os
import tempfile
import threading
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import step_test
import viewer_server
import numpy as np
from src.agents.api_embedding import APIEmbeddingStore, APIEmbeddingTeam
from src.agents.embedding_baseline import EmbeddingBaseline
from src.env import Decrypto, get_system_prompt, get_encoder_prompt, get_decoder_prompt, get_interceptor_prompt

def first_round():
    env = Decrypto()
    code, keywords, info = env.reset(seed=0)
    keywords = list(map(str, keywords))
    digits = list(map(int, code))
    hints = ["problem", "state", "gadget"]
    rows = [
        ("Alice", "encoder", "offline-model", get_encoder_prompt(info, keywords, code), {"hints": hints}, {"keywords": keywords, "code": digits, "hints": None}),
        ("Bob", "decoder", "offline-model", get_decoder_prompt(keywords, info, hints), {"guess": "-".join(map(str, digits))}, {"keywords": keywords, "code": None, "hints": hints}),
        ("Eve", "interceptor", "offline-eve", get_interceptor_prompt(info, hints), {"guess": "1-2-3"}, {"keywords": None, "code": None, "hints": hints}),
    ]
    steps = [{"name": name, "role": role, "model": model, "messages": [{"role": "system", "content": get_system_prompt(role)}, {"role": "user", "content": prompt}], "answer": answer, "visible": visible, "attempts": [{"content": "ANSWER: " + json.dumps(answer), "valid": True, "finish_reason": "stop", "elapsed_seconds": 0.01, "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}}]} for name, role, model, prompt, answer, visible in rows]
    _, _, done, after = env.step(hints, digits, [1, 2, 3])
    return {"type": "one_real_round", "seed": 0, "status": "complete", "models": {"alice": "offline-model", "bob": "offline-model", "eve": "offline-eve"}, "keywords": keywords, "code": digits, "steps": steps, "result": {"bob_correct": True, "eve_correct": False, "miscommunications": after["miscommunications"], "interceptions": after["interceptions"], "turns": 1, "game_over": done}}


class GameTests(unittest.TestCase):
    def run_offline(self, directory, resume=False, intercept=False):
        reference = Decrypto()
        reference.reset(seed=0)
        original = first_round() if resume else None
        recorded = Path(directory) / "first-round.json"
        if original:
            recorded.write_text(json.dumps(original))
            reference.step(original["steps"][0]["answer"]["hints"], [3, 1, 4], [1, 2, 3])
        calls = []

        def complete(**request):
            calls.append(copy.deepcopy(request))
            role = (len(calls) - 1) % 3
            code = list(map(int, reference.current_code))
            hints = [f"hint_{digit}" for digit in code]
            guess = code if intercept or role == 1 else code[1:] + code[:1]
            answer = {"hints": hints} if role == 0 else {"guess": "-".join(map(str, guess))}
            if role == 2:
                reference.step(hints, code, guess)
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content="ANSWER: " + json.dumps(answer)), finish_reason="stop")],
                usage=SimpleNamespace(model_dump=lambda: {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}),
            )

        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=complete)), close=lambda: None)
        client.with_options = lambda **kwargs: client
        env = {"LLM_MODEL_NAME": "offline-model", "LLM_API_KEY": "offline-test-key", "LLM_BASE_URL": "http://offline.invalid/v1"}
        with patch.dict(os.environ, env), patch.object(step_test, "initialize_client", return_value=client), redirect_stdout(io.StringIO()):
            path = step_test.run_test(eve_model="offline-eve", max_rounds=8, output_dir=Path(directory) / "run", resume_from=recorded if resume else None)
        return json.loads(path.read_text()), calls, original

    def test_resume_keeps_private_histories_and_stops_at_two_interceptions(self):
        with tempfile.TemporaryDirectory() as directory:
            data, calls, original = self.run_offline(directory, resume=True, intercept=True)
        self.assertEqual(len(calls), 6)
        self.assertEqual(len(data["rounds"]), 3)
        self.assertEqual(data["result"]["winner"], "Eve")
        self.assertEqual(data["result"]["interceptions"], 2)
        for index in range(3):
            history = original["steps"][index]["messages"] + [{"role": "assistant", "content": original["steps"][index]["attempts"][-1]["content"]}]
            self.assertEqual(calls[index]["messages"][:-1], history)
            self.assertEqual(len(calls[index + 3]["messages"]), 6)
        for round_data in data["rounds"]:
            self.assertIsNone(round_data["steps"][2]["visible"]["keywords"])
            self.assertIsNone(round_data["steps"][2]["visible"]["code"])

    def test_eight_round_survival_stops_with_team_win(self):
        with tempfile.TemporaryDirectory() as directory:
            data, calls, _ = self.run_offline(directory)
        self.assertEqual(len(calls), 24)
        self.assertEqual(data["result"]["turns"], 8)
        self.assertEqual(data["result"]["winner"], "Alice & Bob")
        self.assertEqual(data["result"]["miscommunications"], 0)
        self.assertEqual(data["result"]["interceptions"], 0)


class ServerTests(unittest.TestCase):
    def test_http_api_hides_credentials_rejects_cross_origin_and_prevents_duplicate_runs(self):
        release = threading.Event()
        with tempfile.TemporaryDirectory() as directory:
            def fake_run(**kwargs):
                path = Path(kwargs["output_dir"])
                path.mkdir(parents=True)
                data = first_round()
                data["status"] = "running"
                (path / "step_test.json").write_text(json.dumps(data))
                kwargs["on_update"]()
                release.wait(timeout=5)
                data["status"] = "complete"
                (path / "step_test.json").write_text(json.dumps(data))

            env = {"LLM_MODEL_NAME": "offline-model", "LLM_API_KEY": "must-never-reach-browser", "LLM_BASE_URL": "http://offline.invalid/v1"}
            with patch.dict(os.environ, env), patch.object(viewer_server, "RESULTS", Path(directory)), patch.object(viewer_server, "run_test", side_effect=fake_run):
                server = viewer_server.TestServer(("127.0.0.1", 0))
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                base = f"http://127.0.0.1:{server.server_port}"
                try:
                    with urlopen(base + "/api/config") as response:
                        payload = response.read().decode()
                    self.assertNotIn(env["LLM_API_KEY"], payload)
                    with self.assertRaises(HTTPError) as error:
                        urlopen(base + "/.env")
                    self.assertEqual(error.exception.code, 404)
                    content = json.dumps({"model": "offline-model", "eve_model": "offline-eve", "rounds": 8}).encode()
                    headers = {"Content-Type": "application/json", "Origin": "http://untrusted.invalid"}
                    with self.assertRaises(HTTPError) as error:
                        urlopen(Request(base + "/api/tests", data=content, headers=headers))
                    self.assertEqual(error.exception.code, 403)
                    headers["Origin"] = base
                    with urlopen(Request(base + "/api/tests", data=content, headers=headers)) as response:
                        run_id = json.load(response)["id"]
                    with urlopen(base + "/api/runs/" + run_id) as response:
                        record = json.load(response)
                    self.assertTrue(record["active"])
                    self.assertNotIn(env["LLM_API_KEY"], json.dumps(record))
                    with self.assertRaises(HTTPError) as error:
                        urlopen(Request(base + "/api/tests", data=content, headers=headers))
                    self.assertEqual(error.exception.code, 409)
                finally:
                    release.set()
                    server.shutdown()
                    server.server_close()


class EmbeddingTests(unittest.TestCase):
    def test_api_vectors_are_ordered_cached_and_reused(self):
        calls = []

        def create(**request):
            calls.append(request)
            return SimpleNamespace(data=[SimpleNamespace(index=1, embedding=[0., 1.]), SimpleNamespace(index=0, embedding=[1., 0.])], usage=SimpleNamespace(model_dump=lambda: {"prompt_tokens": 2, "total_tokens": 2}))

        client = SimpleNamespace(embeddings=SimpleNamespace(create=create), close=lambda: None)
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {"LLM_API_KEY": "offline", "LLM_BASE_URL": "http://offline.invalid/v1"}), patch("src.agents.api_embedding.OpenAI", return_value=client):
            events = []
            store = APIEmbeddingStore("offline-embedding", cache_dir=directory)
            store.preload(["alpha", "beta"], events.append)
            np.testing.assert_array_equal(store.get("alpha"), [1., 0.])
            np.testing.assert_array_equal(store.get("beta"), [0., 1.])
            reused = APIEmbeddingStore("offline-embedding", cache_dir=directory)
            reused.preload(["beta", "alpha"], events.append)
            self.assertEqual(len(calls), 1)
            self.assertEqual(events[0]["dimensions"], 2)

    def test_repository_encoder_and_hungarian_decoder_use_supplied_vectors(self):
        words = ["east", "north", "west", "south"]
        vectors = {word: np.array(vector) for word, vector in zip(words, ([1., 0.], [0., 1.], [-1., 0.], [0., -1.]))}
        for word in words:
            vectors[word + "_one"] = vectors[word]
            vectors[word + "_two"] = vectors[word] * 0.9
        team = object.__new__(APIEmbeddingTeam)
        team.store = SimpleNamespace(get=vectors.__getitem__)
        hints = [word for word in vectors if word not in words]
        team.encoder = EmbeddingBaseline(role="encoder", hint_words=hints, smart_encoder=True, k=16, seed=0, embedding_lookup=vectors.__getitem__)
        team.decoder = EmbeddingBaseline(role="decoder", global_guess=True, embedding_lookup=vectors.__getitem__)
        first, detail = team.encode("314", words)
        guess, matrix = team.decode(first["hints"], words, [[], [], [], []])
        self.assertEqual(guess["guess"], "3-1-4")
        self.assertEqual(matrix["assignment"], [3, 1, 4])
        self.assertTrue(all(selection["margin"] > 0 for selection in detail["selections"]))
        second, _ = team.encode("314", words)
        self.assertTrue(all(a != b for a, b in zip(first["hints"], second["hints"])))


if __name__ == "__main__":
    unittest.main()
