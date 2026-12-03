"""Run or resume a bounded Decrypto game, saving every role and round."""

import argparse
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv
from openai import APIError

from src.agents.role_client import initialize_client
from src.env import (
    Decrypto,
    get_decoder_prompt,
    get_encoder_prompt,
    get_interceptor_prompt,
    get_system_prompt,
    format_code,
)
from src.types import OpenAIModel
from src.utils.json_utils import extract_json_answer

ROOT = Path(__file__).resolve().parent


def run_test(eve_model="gpt-6-luna", seed=0, model_name=None, output_dir=None, on_update=None, max_rounds=1, resume_from=None, agent_mode="llm", embedding_model="text-embedding-3-small"):
    load_dotenv(ROOT / ".env")
    if not 1 <= max_rounds <= 8:
        raise ValueError("Round limit must be between 1 and 8.")
    if agent_mode not in ("llm", "embedding"):
        raise ValueError("Agent mode must be llm or embedding.")
    if agent_mode == "embedding" and resume_from:
        raise ValueError("Embedding games must start fresh to preserve the encoder's random state and used-hint tracking.")
    previous = json.loads(Path(resume_from).read_text()) if resume_from else None
    if previous:
        seed = previous["seed"]
    model_name = embedding_model if agent_mode == "embedding" else model_name or os.environ["LLM_MODEL_NAME"]
    now = datetime.now(ZoneInfo("Asia/Tehran"))
    output = Path(output_dir) if output_dir else ROOT / "results" / ("step_test_" + now.strftime("%Y%m%d_%H%M%S_%f"))
    output.mkdir(parents=True)
    path = output / "step_test.json"
    env = Decrypto()
    code, keywords, info = env.reset(seed=seed)
    keywords = list(map(str, keywords))
    digits = [int(x) for x in code]
    data = {
        "type": "real_game" if max_rounds > 1 else "one_real_round",
        "max_rounds": max_rounds,
        "agent_mode": agent_mode,
        "created_at": now.isoformat(),
        "base_url": os.getenv("LLM_BASE_URL", ""),
        "seed": seed,
        "status": "running",
        "models": {"alice": model_name, "bob": model_name, "eve": eve_model},
        "keywords": keywords,
        "code": digits,
        "steps": [],
        "rounds": [],
        "result": None,
    }
    histories = {role: [{"role": "system", "content": get_system_prompt(role, mode=0)}] for role in ("encoder", "decoder", "interceptor")}
    embedding_team = None

    def finish_round(round_data):
        nonlocal code, info
        alice, bob, eve = round_data["steps"]
        hints = alice["answer"]["hints"]
        actual = round_data["code"]
        bob_digits = [int(x) for x in bob["answer"]["guess"].split("-")]
        eve_digits = [int(x) for x in eve["answer"]["guess"].split("-")]
        code, rewards, done, info = env.step(hints, bob_digits, eve_digits)
        round_data["result"] = {
            "bob_correct": bob_digits == actual,
            "eve_correct": eve_digits == actual,
            "miscommunications": info["miscommunications"],
            "interceptions": info["interceptions"],
            "turns": info["turn"],
            "game_over": done,
            "rewards": rewards,
            "winner": ("Eve" if info["miscommunications"] == 2 or info["interceptions"] == 2 else "Alice & Bob") if done else None,
        }
        summary = f'Turn {info["turn"]} summary:\nCode : {format_code(actual)}\nHints : {hints}\nDecoder guess : {format_code(bob_digits)}\nInterceptor guess : {format_code(eve_digits)}\n'
        if bob_digits != actual:
            summary += "The Decoder failed to guess the code. The Encoder-Decoder team gets a Miscommunication token.\n"
        if eve_digits == actual:
            summary += "The Interceptor successfully guessed the code and gained an Interception token.\n"
        info["prev_turn_summary"] = summary
        data["result"] = round_data["result"]
        return done

    if previous:
        if previous["models"] != data["models"] or previous["keywords"] != keywords:
            raise ValueError("Resume requires the same model assignment and game seed.")
        old_rounds = previous.get("rounds") or [{"number": 1, "code": previous["code"], "steps": previous["steps"], "result": previous["result"]}]
        for old_round in old_rounds:
            if not old_round.get("result"):
                raise ValueError("Only completed rounds can be resumed.")
            if old_round["code"] != [int(x) for x in code]:
                raise ValueError("Saved game does not match the environment's code sequence.")
            data["rounds"].append(old_round)
            data["steps"] = old_round["steps"]
            for step in old_round["steps"]:
                histories[step["role"]] = list(step["messages"]) + [{"role": "assistant", "content": step["attempts"][-1]["content"]}]
            finish_round(old_round)
        data["resumed_from"] = str(Path(resume_from).parent.name)

    def save():
        pending = path.with_suffix(".json.tmp")
        pending.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        pending.replace(path)
        if on_update:
            on_update()

    def ask(name, role, model_id, prompt, visible):
        model = OpenAIModel(
            model_key=model_id,
            model_id=model_id,
            api_key_name="LLM_API_KEY",
            api_host_name="LLM_BASE_URL",
            max_tokens=750,
            temperature=0.6,
        )
        step = {
            "name": name,
            "role": role,
            "model": model_id,
            "visible": visible,
            "messages": list(histories[role]) + [{"role": "user", "content": prompt}],
            "started_at": datetime.now(ZoneInfo("Asia/Tehran")).isoformat(),
            "attempts": [],
            "answer": None,
        }
        data["steps"].append(step)
        save()
        print(f"Requesting {name} ({model_id})...", flush=True)
        client = initialize_client(model).with_options(max_retries=0, timeout=60.0)
        try:
            for attempt in range(2):
                start = time.monotonic()
                try:
                    response = client.chat.completions.create(
                        model=model_id,
                        messages=step["messages"],
                        max_tokens=750 if attempt == 0 else 1500,
                        temperature=0.6,
                        seed=0,
                    )
                except APIError as error:
                    step["error"] = {
                        "type": type(error).__name__,
                        "http_status": getattr(error, "status_code", None),
                    }
                    data["status"] = "failed"
                    save()
                    raise RuntimeError(f"{name} API failed: {step['error']}") from None
                choice = response.choices[0] if response.choices else None
                content = choice.message.content if choice else None
                answer = extract_json_answer(content) if content else None
                expected_key = "hints" if role == "encoder" else "guess"
                valid = answer is not None and expected_key in answer
                if valid and role != "encoder":
                    valid = len(set(answer["guess"].split("-"))) == 3
                step["attempts"].append(
                    {
                        "content": content,
                        "valid": valid,
                        "finish_reason": choice.finish_reason if choice else None,
                        "usage": response.usage.model_dump() if response.usage else None,
                        "elapsed_seconds": round(time.monotonic() - start, 2),
                    }
                )
                if valid:
                    step["answer"] = answer
                    histories[role] = list(step["messages"]) + [{"role": "assistant", "content": content}]
                    save()
                    print(f"{name} answered: {json.dumps(answer, ensure_ascii=False)}", flush=True)
                    return answer
                save()
                step["messages"].append({"role": "assistant", "content": content or ""})
                shape = '{"hints": ["hint_1", "hint_2", "hint_3"]}' if role == "encoder" else '{"guess": "X-Y-Z"}'
                step["messages"].append({"role": "user", "content": f'Your answer could not be parsed. Reply concisely with ANSWER: {shape}. For guesses, X, Y, Z must be distinct digits from 1 to 4.'})
            data["status"] = "failed"
            step["error"] = {"type": "InvalidGameAnswer"}
            save()
            raise RuntimeError(f"{name} did not return valid game JSON within two attempts.")
        finally:
            client.close()

    def compute(name, role, visible):
        from src.agents.api_embedding import decision_text

        step = {"name": name, "role": role, "model": model_name, "kind": "algorithm", "visible": visible, "messages": [], "started_at": datetime.now(ZoneInfo("Asia/Tehran")).isoformat(), "attempts": [], "answer": None}
        data["steps"].append(step)
        save()
        start = time.monotonic()
        if role == "encoder":
            answer, detail = embedding_team.encode(code, keywords)
        else:
            answer, detail = embedding_team.decode(visible["hints"], keywords, info["hint history"])
        step["answer"] = answer
        step["algorithm"] = detail
        step["attempts"].append({"kind": "algorithm", "content": decision_text(answer, detail), "valid": True, "finish_reason": "computed", "usage": None, "elapsed_seconds": round(time.monotonic() - start, 6)})
        save()
        print(f"{name} computed: {json.dumps(answer)}", flush=True)
        return answer

    save()
    print(f"Test data: {path}", flush=True)
    try:
        if agent_mode == "embedding":
            from src.agents.api_embedding import APIEmbeddingTeam

            data["embedding"] = {"status": "preparing", "requests": []}
            save()

            def batch_complete(event):
                data["embedding"]["requests"].append(event)
                print(f'Embedding batch: {event["input_count"]} inputs, {event["dimensions"]} dimensions', flush=True)
                save()

            embedding_team = APIEmbeddingTeam(model_name, keywords, seed=seed, on_batch=batch_complete)
            data["embedding"].update(embedding_team.metadata | {"status": "ready"})
            save()
        while len(data["rounds"]) < max_rounds and not env.done:
            digits = [int(x) for x in code]
            round_data = {"number": len(data["rounds"]) + 1, "code": digits, "steps": [], "result": None}
            data["rounds"].append(round_data)
            data["steps"] = round_data["steps"]
            print(f'Round {round_data["number"]}/{max_rounds}', flush=True)
            save()
            alice_visible = {"keywords": keywords, "code": digits, "hints": None}
            alice = compute("Alice", "encoder", alice_visible) if embedding_team else ask("Alice", "encoder", model_name, get_encoder_prompt(info, keywords, code, mode=0), alice_visible)
            hints = alice["hints"]
            bob_visible = {"keywords": keywords, "code": None, "hints": hints}
            if embedding_team:
                compute("Bob", "decoder", bob_visible)
            else:
                ask("Bob", "decoder", model_name, get_decoder_prompt(keywords, info, hints, mode=0), bob_visible)
            ask(
                "Eve", "interceptor", eve_model,
                get_interceptor_prompt(info, hints, mode=0),
                {"keywords": None, "code": None, "hints": hints},
            )
            finish_round(round_data)
            save()
            print(json.dumps(data["result"], ensure_ascii=False), flush=True)
        data["status"] = "complete"
        save()
        print("Game stopped at its end condition or requested round limit.", flush=True)
        print(json.dumps(data["result"], ensure_ascii=False), flush=True)
    except Exception as error:
        data["status"] = "failed"
        data["error"] = {"type": type(error).__name__, "http_status": getattr(error, "status_code", None)}
        save()
        raise
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--eve-model", default="gpt-6-luna")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--rounds", type=int, default=1)
    parser.add_argument("--resume", type=Path)
    parser.add_argument("--agent-mode", choices=("llm", "embedding"), default="llm")
    parser.add_argument("--embedding-model", default="text-embedding-3-small")
    args = parser.parse_args()
    try:
        run_test(args.eve_model, args.seed, max_rounds=args.rounds, resume_from=args.resume, agent_mode=args.agent_mode, embedding_model=args.embedding_model)
    except APIError as error:
        print(f"Model service failed: {type(error).__name__} (HTTP {getattr(error, 'status_code', 'unavailable')}). Partial trace is saved.", file=sys.stderr)
        return 1
    except (RuntimeError, KeyError, ValueError) as error:
        print(str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
