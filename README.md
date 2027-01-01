# LLM failure lab

**When parts of an LLM platform fail, how long do users feel it, and which fixes help?**

An LLM gateway (LiteLLM) runs on Kubernetes and is deployed by Argo CD. A probe acts as a user
and calls it on a fixed beat. I break one thing at a time, measure the errors users see,
apply fixes, and measure again. It runs free on a laptop (kind) or for a few hours on AWS (EKS + Bedrock).

Results: [results/SUMMARY.md](results/SUMMARY.md) (created by `make report`) · Write-up: [CASE-STUDY.md](CASE-STUDY.md)

```
GitHub ──> Argo CD ──> LiteLLM ──> mock model (laptop) or Amazon Bedrock (AWS, no stored keys)
                          │  └───> Postgres (API keys)
            probe ────────┘
              └──> Prometheus ──> alert + Grafana dashboard
```

## The drills

| Drill | What breaks | Baseline weakness it targets |
|---|---|---|
| `pod-kill` | The gateway pod dies | Only one replica |
| `node-drain` | A node is emptied, as in an upgrade | No disruption budget |
| `bad-release` | A release passes health checks but fails every request | Health checks don't test real requests |
| `db-down` | Postgres stops for 90 seconds | Readiness depends on the database |
| `iam-deny` (AWS only) | The Bedrock permission is denied | No fallback model |

The **hardened** version adds a second replica, a disruption budget, graceful shutdown, a readiness
check that doesn't depend on the database, and longer key caching.
It does **not** fix `bad-release` or `iam-deny`. Those two are still open.

## Run it locally

Needs Docker, kind, kubectl, git, make and Python 3. This repo must be **public** on GitHub, because Argo CD reads from it.

```bash
make local-up                     # 10-20 minutes the first time
make status                       # both apps Synced and Healthy, probe lines show "ok": true
make drill DRILL=pod-kill REPEAT=3
make harden                       # wait for Synced and Healthy in make status
make drill DRILL=pod-kill REPEAT=3
make report
make grafana                      # dashboard: "LLM failure lab"
```

## Run it on AWS

```bash
make aws-check                    # login, budget, quota, Bedrock access
make aws-plan                     # free: read what it will create
make aws-up                       # billing starts here
make drill DRILL=iam-deny REPEAT=3
make report
make aws-down                     # destroys everything, then lists leftovers
```

If `aws-down` stops with an error, run it again. Don't log off until it prints "All clear".
Terraform state is a local file: don't delete this folder while AWS is running.

## How it is measured

- **Error window:** from the first failed request to the next success after the last failure.
- **Resolution:** the probe sends 2 requests a second locally and 1 on AWS, so shorter outages can be missed.
- **The probe runs inside the cluster.** `kubectl port-forward` sticks to one pod and would report a fake outage.
- **Argo CD auto-sync is paused during each drill.** Otherwise it repairs the damage in seconds.
- Each drill runs 3 times; the table shows the median and range. Raw events are in `results/`.

## A fix I rejected

LiteLLM has a setting, `allow_requests_on_db_unavailable`, that keeps it serving when the database is down.
In a test of v1.108.11 running with no database, a request with a **wrong API key got HTTP 200** with it on
and was rejected with it off. That trades an outage for open access, so this lab caches known keys longer instead.
The cost of that choice: a revoked key can keep working for up to 10 minutes.

## Limits

This is an experiment, not production. Postgres has one copy on a node's own disk, AWS uses one NAT gateway,
and a probe is not real user traffic.

## Built with

[terraform-aws-modules](https://github.com/terraform-aws-modules), [LiteLLM](https://github.com/BerriAI/litellm),
[Argo CD](https://github.com/argoproj/argo-cd), [kube-prometheus-stack](https://github.com/prometheus-community/helm-charts)
and [kind](https://github.com/kubernetes-sigs/kind). Starter code was written with AI help.
My work: running the drills, the measurements, the analysis and the fixes described in the case study.

## If something goes wrong

| You see | Do this |
|---|---|
| Pods crash with "too many open files" | `sudo sysctl fs.inotify.max_user_watches=524288 fs.inotify.max_user_instances=512`, then `make local-down local-up` |
| Pods stuck in Pending, or Docker is slow | Give WSL about 8 GB memory in `.wslconfig`, then `wsl --shutdown` |
| `llm-gateway` is not Synced | `kubectl -n argocd describe application llm-gateway` |
| Gateway not ready | `kubectl -n llm logs deploy/litellm` |
| Probe keeps "waiting" | `kubectl -n llm logs deploy/probe`, then check that Postgres is running |
