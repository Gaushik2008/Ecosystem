"""Runs a question set against one model and appends one JSON line per question (resumable).

  python3 benchmarks/intelligence/run.py --model qwen3.5:4b                    # local Ollama
  python3 benchmarks/intelligence/run.py --provider nvidia --model <id> --allow-cloud

Cloud providers need their key in the environment AND --allow-cloud: nothing is sent to a paid or
rate-limited service by default. The questions are original and public; no user data is involved.
Each local question takes the shared JARVIS inference slot, so it never runs beside a conversation.
"""
import argparse, json, os, re, sys, time, urllib.error, urllib.request
from pathlib import Path

HERE = Path(__file__).parent
CLOUD = {"nvidia": ("https://integrate.api.nvidia.com/v1/chat/completions", "NVIDIA_API_KEY"),
         "groq": ("https://api.groq.com/openai/v1/chat/completions", "GROQ_API_KEY")}
CONFIGS = {  # how the model is asked
    "fast": ("Answer with the single letter of the correct option and nothing else.", 8),
    "reason": ("Think briefly, in at most three short sentences, then end with a line of the form 'Answer: X' where X is the letter.", 260),
}


def prompt(q, config):
    return f"{q['question']}\n\n" + "\n".join(f"{k}. {v}" for k, v in q["options"].items()) + f"\n\n{CONFIGS[config][0]}"


def pick(text, config):
    if config == "fast":
        m = re.match(r"\W*([ABCD])\b", text.strip())
    else:
        found = re.findall(r"Answer\s*[:\-]?\s*\**\(?([ABCD])\b", text, re.I)
        return found[-1].upper() if found else None
    return m.group(1) if m else None


def ask_ollama(model, text, max_tokens, timeout):
    body = {"model": model, "stream": True, "think": False, "messages": [{"role": "user", "content": text}],
            "options": {"num_predict": max_tokens, "temperature": 0, "num_ctx": 4096}}
    req = urllib.request.Request("http://127.0.0.1:11434/api/chat", json.dumps(body).encode(), {"Content-Type": "application/json"})
    start, first, out, usage = time.monotonic(), None, [], {}
    with urllib.request.urlopen(req, timeout=timeout) as res:
        for line in res:
            row = json.loads(line)
            piece = row.get("message", {}).get("content", "")
            if piece and first is None:
                first = time.monotonic() - start
            out.append(piece)
            if row.get("done"):
                usage = {"prompt_tokens": row.get("prompt_eval_count"), "completion_tokens": row.get("eval_count")}
    return "".join(out), first, time.monotonic() - start, usage


def ask_cloud(provider, model, text, max_tokens, timeout):
    url, env = CLOUD[provider]
    body = {"model": model, "messages": [{"role": "user", "content": text}], "max_tokens": max_tokens, "temperature": 0, "stream": False}
    req = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json", "Authorization": "Bearer " + os.environ[env]})
    start = time.monotonic()
    with urllib.request.urlopen(req, timeout=timeout) as res:
        data = json.load(res)
    took = time.monotonic() - start
    return data["choices"][0]["message"].get("content") or "", None, took, {k: data.get("usage", {}).get(k) for k in ("prompt_tokens", "completion_tokens")}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", default=str(HERE / "screening_v1.json"))
    ap.add_argument("--provider", default="ollama", choices=["ollama", *CLOUD])
    ap.add_argument("--model", required=True)
    ap.add_argument("--config", default="fast", choices=list(CONFIGS))
    ap.add_argument("--allow-cloud", action="store_true")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--timeout", type=int, default=120)
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    if args.provider != "ollama":
        if not args.allow_cloud:
            sys.exit("Refusing to call a cloud provider without --allow-cloud.")
        if not os.environ.get(CLOUD[args.provider][1]):
            sys.exit(f"{CLOUD[args.provider][1]} is not set.")
    questions = json.loads(Path(args.set).read_text())["questions"]
    out = Path(args.out or HERE / "results" / f"{args.provider}__{re.sub(r'[^A-Za-z0-9.]+', '-', args.model)}__{args.config}.jsonl")
    out.parent.mkdir(parents=True, exist_ok=True)
    done = {json.loads(line)["id"] for line in out.read_text().splitlines()} if out.exists() else set()
    try:
        from jarvis_hub import inference
        slot = lambda: inference.slot("agent", "benchmark", timeout=600)
    except ImportError:
        import contextlib
        slot = contextlib.nullcontext
    todo = [q for q in questions if q["id"] not in done]
    if args.limit:
        todo = todo[:args.limit]
    limited = 0
    with out.open("a") as handle:
        for q in todo:
            row = {"id": q["id"], "subject": q["subject"], "difficulty": q["difficulty"], "type": q["type"], "provider": args.provider,
                   "model": args.model, "config": args.config, "key": q["answer"]}
            try:
                if args.provider == "ollama":
                    with slot():
                        text, first, total, usage = ask_ollama(args.model, prompt(q, args.config), CONFIGS[args.config][1], args.timeout)
                else:
                    text, first, total, usage = ask_cloud(args.provider, args.model, prompt(q, args.config), CONFIGS[args.config][1], args.timeout)
                row.update(raw=text[-400:], picked=pick(text, args.config), first_s=first and round(first, 2), total_s=round(total, 2), **usage)
                row["correct"] = row["picked"] == q["answer"]
            except urllib.error.HTTPError as exc:
                row.update(error=f"http_{exc.code}", correct=False)
                if exc.code == 429:
                    limited += 1
                    if limited >= 3:  # stop cleanly at a rate limit; rerun later to resume
                        print("Rate limited three times: stopping. Run the same command again later to resume.")
                        break
                    time.sleep(20)
                    continue  # not recorded, so it is retried on resume
            except Exception as exc:  # timeout, connection reset, bad JSON
                row.update(error=type(exc).__name__, correct=False)
            handle.write(json.dumps(row) + "\n")
            handle.flush()
            print(row["id"], "ok" if row.get("correct") else "--", row.get("picked"), row.get("total_s"), row.get("error", ""), flush=True)


if __name__ == "__main__":
    main()
