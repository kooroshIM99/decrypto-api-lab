"""Local commands for an OpenAI-compatible LLM and the transcript viewer."""

import argparse
import html
import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TRANSCRIPTS = ROOT / "game_transcripts"


def check_api():
    from dotenv import load_dotenv
    from openai import APIConnectionError, APIStatusError, APITimeoutError

    from src.agents.role_client import initialize_client
    from src.types import OpenAIModel

    load_dotenv(ROOT / ".env")
    model_name = os.getenv("LLM_MODEL_NAME", "").strip()
    if not all(os.getenv(name) for name in ("LLM_API_KEY", "LLM_BASE_URL")) or not model_name:
        print("Set LLM_API_KEY, LLM_BASE_URL and LLM_MODEL_NAME in .env.", file=sys.stderr)
        return False
    model = OpenAIModel(
        model_key=model_name,
        model_id=model_name,
        api_key_name="LLM_API_KEY",
        api_host_name="LLM_BASE_URL",
    )
    client = initialize_client(model).with_options(max_retries=0, timeout=30.0)
    try:
        response = client.chat.completions.create(
            model=model_name,
            messages=[{"role": "user", "content": "Reply with only OK."}],
            max_tokens=16,
            stream=False,
        )
    except APIStatusError as error:
        print(f"API check failed: HTTP {error.status_code}.", file=sys.stderr)
        if error.status_code == 401:
            blocked = "blocked" in str(error.body).lower()
            print(
                "The server reports that the key is blocked. Ask the service administrator to unblock it, or replace LLM_API_KEY in .env."
                if blocked
                else "The server rejected the credentials. Replace LLM_API_KEY in .env.",
                file=sys.stderr,
            )
        return False
    except (APITimeoutError, APIConnectionError):
        print("API check failed: the endpoint is unreachable or timed out.", file=sys.stderr)
        return False
    finally:
        client.close()
    if not response.choices or not response.choices[0].message.content:
        print("API check failed: empty model response.", file=sys.stderr)
        return False
    print(f"API check passed: {model_name} returned: {response.choices[0].message.content!r}")
    if response.usage:
        print(f"Tokens: input={response.usage.prompt_tokens}, output={response.usage.completion_tokens}")
    return True


def write_transcript(conversation, filename, notice):
    from analysis.chat_visualizer import generate_html

    TRANSCRIPTS.mkdir(exist_ok=True)
    path = TRANSCRIPTS / filename
    generate_html(conversation, str(path))
    content = path.read_text(encoding="utf-8")
    banner = (
        '<aside style="background:#fff3cd;padding:16px;border-radius:8px;margin-bottom:20px">'
        f"<strong>{html.escape(notice)}</strong><br>"
        "Decrypto: Encoder + Decoder versus Interceptor.</aside>"
    )
    path.write_text(content.replace("<body>", "<body>" + banner, 1), encoding="utf-8")
    print(f"Transcript: {path}")
    return path


def sample():
    data = json.loads(
        (ROOT / "results/human_data/decrypto_human_data.json").read_text(encoding="utf-8")
    )
    return write_transcript(
        data[0]["combined_history"],
        "recorded-example.html",
        "RECORDED EXAMPLE from the repository: human Encoder with Llama 3.1-70B. This is not a new model run.",
    )


def report(experiment):
    experiment_path = (ROOT / "results" / experiment).resolve()
    if not experiment_path.is_relative_to(ROOT / "results"):
        raise SystemExit("Experiment must be inside results/.")
    histories = sorted(experiment_path.rglob("combined_history.json"))
    if not histories:
        raise SystemExit("No completed game found. Run ./decrypto.sh demo after the API check passes.")
    conversation = json.loads(histories[0].read_text(encoding="utf-8"))
    return write_transcript(conversation, "latest-game.html", f"Decrypto game: {experiment}")


def run_game(human=False):
    if not check_api():
        return 1
    if human:
        return subprocess.call(
            [sys.executable, "human_play.py", "--config-path=config/human_play", "--config-name=play_with_llm"],
            cwd=ROOT,
        )
    experiment = "api_llm_" + datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    status = subprocess.call(
        [sys.executable, "run.py", "--config-path=config/examples", "--config-name=api_llm", f"exp_name={experiment}"],
        cwd=ROOT,
    )
    if status:
        return status
    report(experiment)
    print("View the result with ./decrypto.sh serve at http://127.0.0.1:8765/latest-game.html")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["check", "demo", "play", "sample", "report", "serve"])
    parser.add_argument("--experiment", default="api_llm_example", help="Experiment folder for report")
    parser.add_argument("--port", type=int, default=8765, help="Local transcript viewer port")
    args = parser.parse_args()
    if args.command == "check":
        return 0 if check_api() else 1
    if args.command == "demo":
        return run_game()
    if args.command == "play":
        return run_game(human=True)
    if args.command == "sample":
        sample()
    elif args.command == "report":
        report(args.experiment)
    elif args.command == "serve":
        from viewer_server import serve

        serve(args.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
