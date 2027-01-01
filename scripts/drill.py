#!/usr/bin/env python3
"""Break one thing on purpose and measure what users felt.

  scripts/drill.py run pod-kill --repeat 3
  scripts/drill.py report

Every drill follows the same steps: wait until healthy, break, wait, repair,
wait until stable, then read the probe's log. Repairs always run, even after
Ctrl+C. Standard library only.
"""
import argparse
import json
import os
import statistics
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

NS = "llm"
RESULTS = Path(__file__).resolve().parent.parent / "results"
STABLE = 45     # seconds without a failure that count as "recovered"
MAX_WAIT = 600  # give up after this long
MAX_GAP = 10    # the probe never pauses this long unless the machine froze
POLICY = "llm-lab-drill-deny"


def sh(*cmd, check=True, timeout=300):
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if check and r.returncode:
        raise RuntimeError(f"{' '.join(cmd)}\n{r.stderr.strip()}")
    return r.stdout.strip()


def kc(*args, **kw):
    return sh("kubectl", *args, **kw)


def probe_py(code):
    """Run Python inside the probe pod."""
    return kc("-n", NS, "exec", "deploy/probe", "--", "python", "-c", code)


# ---------- measuring ----------

def clock_offset():
    """Cluster clock minus this machine's clock, in seconds."""
    a = time.time()
    remote = float(probe_py("import time;print(time.time())"))
    return remote - (a + time.time()) / 2


def parse_log(text):
    out = []
    for line in text.splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if isinstance(e, dict) and "t" in e and "ok" in e:
            out.append(e)
    return sorted(out, key=lambda e: e["t"])


def events(seconds):
    return parse_log(kc("-n", NS, "logs", "deploy/probe", f"--since={int(seconds) + 5}s"))


def is_stable(ev, now):
    """True when the last STABLE seconds have requests and none failed."""
    recent = [e for e in ev if e["t"] >= now - STABLE]
    return bool(recent) and recent[0]["t"] <= now - STABLE + 5 and all(e["ok"] for e in recent)


def wait_stable(offset, since=None):
    end = time.time() + MAX_WAIT
    while time.time() < end:
        now = time.time() + offset
        if (since is None or now - since >= STABLE) and is_stable(events(STABLE + 10), now):
            return True
        time.sleep(3)
    return False


def longest_gap(ev):
    """Longest silence in the probe log. A long one means the run is invalid."""
    return max((b["t"] - a["t"] for a, b in zip(ev, ev[1:])), default=0)


def analyse(ev, t_break, t_repair, alert_at=None):
    """Turn probe events into the numbers that go in the case study."""
    ev = [e for e in ev if e["t"] >= t_break]
    bad = [e for e in ev if not e["ok"]]
    good_ms = sorted(e["ms"] for e in ev if e["ok"])
    r = {
        "requests": len(ev),
        "failed": len(bad),
        "impact_s": 0.0,
        "first_failure_after_s": None,
        "recovered_after_repair_s": None,
        "alert_after_s": None,
        "p95_ms": good_ms[int(0.95 * (len(good_ms) - 1))] if good_ms else None,
        "error_codes": {},
    }
    for e in bad:
        r["error_codes"][str(e["code"])] = r["error_codes"].get(str(e["code"]), 0) + 1
    if bad:
        first, last = bad[0]["t"], max(e["t"] + e["ms"] / 1000 for e in bad)
        nxt = next((e["t"] for e in ev if e["ok"] and e["t"] > bad[-1]["t"]), last)
        end = max(last, nxt)
        r["impact_s"] = round(end - first, 1)
        r["first_failure_after_s"] = round(first - t_break, 1)
        r["recovered_after_repair_s"] = round(max(0.0, end - t_repair), 1)
        if alert_at:
            r["alert_after_s"] = round(alert_at - first, 1)
    return r


def alert_time(start, end):
    """First moment the alert was firing, according to Prometheus."""
    url = ("http://kps-prometheus.monitoring:9090/api/v1/query_range?step=1&query="
           "ALERTS%7Balertname%3D%22LLMGatewayFailing%22%2Calertstate%3D%22firing%22%7D"
           f"&start={start:.0f}&end={end:.0f}")
    try:
        data = json.loads(probe_py(
            f"import urllib.request as u;print(u.urlopen({url!r},timeout=10).read().decode())"))
        times = [float(v[0]) for s in data["data"]["result"] for v in s["values"]]
        return min(times) if times else None
    except Exception as e:
        print("  could not read the alert from Prometheus:", str(e).splitlines()[-1][:150])
        return None


# ---------- Argo CD ----------

def argo_sync(on):
    """Argo CD would undo our breakage in seconds, so pause it during a drill."""
    auto = {"prune": True, "selfHeal": True} if on else None
    kc("-n", "argocd", "patch", "application", "llm-gateway", "--type=merge",
       "-p", json.dumps({"spec": {"syncPolicy": {"automated": auto}}}))


def rollout(timeout="10m"):
    kc("-n", NS, "rollout", "status", "deploy/litellm", f"--timeout={timeout}", timeout=700)


def gateway_pod():
    pods = json.loads(kc("-n", NS, "get", "pods", "-l", "app=litellm", "-o", "json"))["items"]
    return next(p for p in pods if "deletionTimestamp" not in p["metadata"])


# ---------- the drills: break() returns state, repair(state) undoes it ----------

def pod_kill():
    name = gateway_pod()["metadata"]["name"]
    kc("-n", NS, "delete", "pod", name, "--grace-period=0", "--force", "--wait=false")
    return name


def node_drain():
    node = gateway_pod()["spec"]["nodeName"]
    kc("cordon", node)
    subprocess.Popen(["kubectl", "drain", node, "--ignore-daemonsets",
                      "--delete-emptydir-data", "--timeout=240s"],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return node


def uncordon(_):
    for n in json.loads(kc("get", "nodes", "-o", "json"))["items"]:
        if n["spec"].get("unschedulable"):
            kc("uncordon", n["metadata"]["name"])


def bad_release():
    kc("-n", NS, "patch", "deploy", "litellm", "--type=json", "-p", json.dumps(
        [{"op": "replace", "path": "/spec/template/spec/containers/0/args/1",
          "value": "/etc/litellm/bad.yaml"}]))
    rollout()  # it "succeeds", which is the whole point


def good_release(_):
    kc("-n", NS, "patch", "deploy", "litellm", "--type=json", "-p", json.dumps(
        [{"op": "replace", "path": "/spec/template/spec/containers/0/args/1",
          "value": "/etc/litellm/config.yaml"}]))


def db_down():
    kc("-n", NS, "scale", "statefulset/postgres", "--replicas=0")


def db_up(_):
    kc("-n", NS, "scale", "statefulset/postgres", "--replicas=1")


def iam_role():
    return sh("terraform", "-chdir=terraform", "output", "-raw", "litellm_role_name")


def iam_deny():
    role = iam_role()
    sh("aws", "iam", "put-role-policy", "--role-name", role, "--policy-name", POLICY,
       "--policy-document", json.dumps({"Version": "2012-10-17", "Statement": [
           {"Effect": "Deny", "Action": "bedrock:*", "Resource": "*"}]}))
    return role


def iam_allow(_):
    sh("aws", "iam", "delete-role-policy", "--role-name", iam_role(),
       "--policy-name", POLICY, check=False)


# name: (break, repair, seconds to leave it broken)
DRILLS = {
    "pod-kill": (pod_kill, None, 5),
    "node-drain": (node_drain, uncordon, 90),
    "bad-release": (bad_release, good_release, 60),
    "db-down": (db_down, db_up, 90),
    "iam-deny": (iam_deny, iam_allow, 90),
}


def context():
    app = json.loads(kc("-n", "argocd", "get", "application", "llm-gateway", "-o", "json"))
    overlay = app["spec"]["source"]["path"].rsplit("/", 1)[-1]
    return {"overlay": overlay, "env": overlay.split("-")[0],
            "variant": "hardened" if overlay.endswith("-hardened") else "baseline",
            "commit": app.get("status", {}).get("sync", {}).get("revision", "")[:7]}


def run_once(name, ctx):
    brk, repair, hold = DRILLS[name]
    rollout()
    offset = clock_offset()
    print("  waiting for 45 seconds without errors...")
    if not wait_stable(offset):
        sys.exit("The gateway is not healthy, so a drill would measure nothing. Try: make status")
    state, t_break, t_repair = None, None, None
    argo_sync(False)
    try:
        t_break = time.time() + offset
        print(f"  BREAK   {datetime.now():%H:%M:%S}")
        state = brk()
        time.sleep(hold)
    finally:
        t_repair = time.time() + offset
        try:
            if repair:
                print(f"  REPAIR  {datetime.now():%H:%M:%S}")
                repair(state)
        finally:
            argo_sync(True)
    rollout()
    recovered = wait_stable(offset, since=t_repair)
    t_end = time.time() + offset
    ev = events(t_end - t_break)
    r = analyse(ev, t_break, t_repair, alert_time(t_break, t_end))
    if not repair:
        r["recovered_after_repair_s"] = None  # Kubernetes did the repair
    r.update(ctx, drill=name, recovered=recovered, held_s=round(t_repair - t_break, 1),
             time=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    RESULTS.mkdir(exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    out = RESULTS / f"{ctx['overlay']}_{name}_{stamp}.json"
    out.write_text(json.dumps({"summary": r, "events": ev}, indent=1))
    gap = longest_gap(ev)
    if gap > MAX_GAP:
        print(f"  INVALID RUN: the probe was silent for {gap:.0f}s. Did the computer sleep? "
              "It won't be counted in the report. Run it again.")
        return
    print(f"  users saw errors for {r['impact_s']}s, {r['failed']}/{r['requests']} requests failed"
          f"{'' if recovered else ' (NOT RECOVERED)'}  ->  results/{out.name}")


def report():
    rows, skipped = {}, []
    for f in sorted(RESULTS.glob("*.json")):
        d = json.loads(f.read_text())
        s, gap = d["summary"], longest_gap(d["events"])
        if gap > MAX_GAP:
            skipped.append(f"- `{f.name}`: the probe was silent for {gap:.0f}s, so the machine was frozen")
            continue
        rows.setdefault((s["env"], s["drill"], s["variant"]), []).append(s)
    if not rows:
        sys.exit("No results yet. Run a drill first.")

    def mid(runs, key):
        v = [r[key] for r in runs if r[key] is not None]
        return f"{statistics.median(v):g}" if v else "-"
    lines = ["| Env | Drill | Variant | Runs | Error window, median s (min-max) | Failed requests | Alert fired after, s |",
             "|---|---|---|---|---|---|---|"]
    for (env, drill, variant), runs in sorted(rows.items()):
        w = [r["impact_s"] for r in runs]
        pct = 100 * sum(r["failed"] for r in runs) / max(1, sum(r["requests"] for r in runs))
        note = "" if all(r["recovered"] for r in runs) else " (not recovered)"
        lines.append(f"| {env} | {drill} | {variant} | {len(runs)} | {mid(runs, 'impact_s')} "
                     f"({min(w):g}-{max(w):g}){note} | {pct:.1f}% | {mid(runs, 'alert_after_s')} |")
    text = "\n".join(lines) + "\n"
    if skipped:
        text += "\nExcluded runs (raw data kept):\n\n" + "\n".join(skipped) + "\n"
    (RESULTS / "SUMMARY.md").write_text(text)
    print(text)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("drill", choices=DRILLS)
    r.add_argument("--repeat", type=int, default=1)
    sub.add_parser("report")
    a = p.parse_args()
    if a.cmd == "report":
        return report()
    os.chdir(RESULTS.parent)
    ctx = context()
    if a.drill == "iam-deny" and ctx["env"] != "aws":
        sys.exit("iam-deny needs the AWS environment: locally there is no IAM to break.")
    for i in range(a.repeat):
        print(f"{a.drill} on {ctx['overlay']}, run {i + 1} of {a.repeat}")
        run_once(a.drill, ctx)


if __name__ == "__main__":
    main()
