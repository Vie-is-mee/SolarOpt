"""Run the two-call 'Nếu mà' flow on the sample houses and score it.

From backend/:  python -m scripts.neu_ma.run_sol 0        (draft house)
                python -m scripts.neu_ma.run_sol 1 2 3    (scored houses)
Needs WHATIF_BASE_URL, WHATIF_API_KEY and WHATIF_MODEL. Every reply is stored as soon as it
arrives, so a rerun with the same prompt costs no call.

Fixed before the first call: keep the feature only if, over the six scored houses,
  1. the mean share of the best possible value beats the keyword rules by at least 15 points, and
  2. at most 2 picks in total are not doable on site.
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from time import perf_counter

from app.services.whatif.brain import what_if
from app.services.whatif.sol import sol_client

from .cases import CASES
from .score import RESULTS, score

SOL = RESULTS / "sol"


class Recorded:
    """Chat client that replays a stored reply when the exact same messages were already sent."""

    def __init__(self, client):
        self.client = client
        self.model = client.model
        self.log: list[dict] = []

    def chat(self, messages, tools=None, json_mode=False):
        key = hashlib.sha256(json.dumps([self.model, messages], ensure_ascii=False).encode()).hexdigest()[:24]
        file = SOL / "raw" / f"{key}.json"
        if file.exists():
            entry = json.loads(file.read_text(encoding="utf-8"))
        else:
            started = perf_counter()
            reply = self.client.chat(messages, tools=tools, json_mode=json_mode)
            entry = {"content": reply.get("content", ""), "usage": reply.get("usage"),
                     "seconds": round(perf_counter() - started, 1)}
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(json.dumps(entry, ensure_ascii=False, indent=1), encoding="utf-8")
        self.log.append({"key": key, "usage": entry["usage"], "seconds": entry["seconds"]})
        return {"content": entry["content"], "tool_calls": []}


def main() -> None:
    client = sol_client()
    if client is None:
        raise SystemExit("Thiếu WHATIF_BASE_URL, WHATIF_API_KEY hoặc WHATIF_MODEL.")
    for index in map(int, sys.argv[1:]):
        case = CASES[index]
        recorder = Recorded(client)
        # The proposer only ever receives the dossier, never case.truth.
        report = what_if(case.dossier, recorder, time_budget_s=600)
        if report.mode != "llm" or report.notice:
            # A rule fallback must never be stored as a model result.
            raise SystemExit(f"{case.name}: {report.notice}")
        result = score(case, report.ideas, report.picks)
        row = {"case": case.name, "score": result, "calls": recorder.log,
               "report": report.model_dump(mode="json")}
        SOL.mkdir(parents=True, exist_ok=True)
        (SOL / f"{index}.json").write_text(json.dumps(row, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"\n## {case.name} [{report.mode}] {report.notice}\n{json.dumps(result)}")
        ideas = {i.id: i for i in report.ideas}
        chosen = {p.idea_id for p in report.picks}
        for t in sorted(report.tested, key=lambda t: -t.net_low_vnd):
            changes = "; ".join(" ".join(f"{v}" for v in c.model_dump(exclude_none=True).values())
                                for c in ideas[t.idea_id].changes)
            print(f"{'*' if t.idea_id in chosen else ' '} {t.idea_id} {t.status} {t.net_low_vnd / 1e6:.1f}tr | "
                  f"{ideas[t.idea_id].title} | {changes}")
        for p in report.picks:
            print("  →", p.pitch)
        print("  hỏi:", report.questions, "\n ", recorder.log, flush=True)


if __name__ == "__main__":
    main()
