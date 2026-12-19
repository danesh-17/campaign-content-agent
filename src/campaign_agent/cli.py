import argparse
import json
import sys
from pathlib import Path

from campaign_agent._kit.llm import ClaudeLLM, load_env
from campaign_agent.agent import CampaignAgent, render_markdown
from campaign_agent.models import CampaignRequest


def _agent(mode: str, rt: str) -> CampaignAgent:
    from campaign_agent.reference import ReferenceLLM

    load_env()
    return CampaignAgent(ClaudeLLM() if mode == "claude" else ReferenceLLM(flaw=True), Path(rt))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="campaign-content-agent")
    ap.add_argument("--runtime", default="runtime")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="generate a campaign package from a request JSON file")
    r.add_argument("request")
    r.add_argument("--mode", choices=["reference", "claude"], default="reference")
    sub.add_parser("list", help="list packages")
    s = sub.add_parser("show", help="print a package")
    s.add_argument("id")
    for n in ("approve", "reject"):
        a = sub.add_parser(n)
        a.add_argument("id")
        a.add_argument("--as", dest="who", required=True)
        a.add_argument("--note", default="")
    e = sub.add_parser("eval", help="guardrail and pipeline evals")
    e.add_argument("--mode", choices=["reference", "claude"], default="reference")
    args = ap.parse_args(argv)
    if args.cmd == "eval":
        from campaign_agent.evals import run_evals

        res = run_evals(args.mode)
        print(json.dumps(res["summary"], indent=1))
        return 0 if res["passed"] else 1
    agent = _agent(getattr(args, "mode", "reference"), args.runtime)
    if args.cmd == "run":
        pkg = agent.run(CampaignRequest.model_validate_json(Path(args.request).read_text()))
        print(render_markdown(pkg))
        print(f"\nsaved: {pkg.id}  repairs: {pkg.repairs}  cost: {pkg.cost}")
    elif args.cmd == "list":
        for p in agent.list():
            print(p.id, p.status, p.request.goal)
    elif args.cmd == "show":
        print(render_markdown(agent.load(args.id)))
    else:
        try:
            p = (agent.approve if args.cmd == "approve" else agent.reject)(args.id, args.who, args.note)
        except (PermissionError, ValueError, FileNotFoundError) as ex:
            print(f"refused: {ex}", file=sys.stderr)
            return 2
        print(p.id, p.status)
    return 0


if __name__ == "__main__":
    sys.exit(main())
