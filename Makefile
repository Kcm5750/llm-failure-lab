.DEFAULT_GOAL := help
DRILL ?= pod-kill
REPEAT ?= 3
MY_IP = $(shell curl -fsS https://checkip.amazonaws.com)
TF = terraform -chdir=terraform

help: ## Show this list
	@grep -E '^[a-z-]+:.*##' Makefile | awk -F':.*## ' '{printf "  make %-14s %s\n", $$1, $$2}'

# --- local, free ---
local-up: ## Create the local cluster and install everything
	kind get clusters 2>/dev/null | grep -qx llm-lab || kind create cluster --config kind/cluster.yaml
	kubectl config use-context kind-llm-lab
	bash scripts/bootstrap.sh local
local-down: ## Delete the local cluster
	kind delete cluster --name llm-lab

# --- drills, same commands for local and AWS ---
status: ## Show apps, pods and the last probe results
	@kubectl config current-context
	@kubectl -n argocd get applications
	@kubectl -n llm get pods -o wide
	@kubectl -n llm logs deploy/probe --tail=3
drill: ## Run one drill: make drill DRILL=pod-kill REPEAT=3
	python3 scripts/drill.py run $(DRILL) --repeat $(REPEAT)
harden: ## Switch to the fixed version (the "after")
	@$(MAKE) --no-print-directory switch SUFFIX=-hardened
baseline: ## Switch back to the first version (the "before")
	@$(MAKE) --no-print-directory switch SUFFIX=
switch:
	@p=$$(kubectl -n argocd get application llm-gateway -o jsonpath='{.spec.source.path}'); p=$${p%-hardened}$(SUFFIX); \
	kubectl -n argocd patch application llm-gateway --type=merge -p "{\"spec\":{\"source\":{\"path\":\"$$p\"}}}"; \
	echo "Argo CD is now applying $$p. Wait for 'make status' to show Synced and Healthy."
report: ## Build results/SUMMARY.md from all runs
	python3 scripts/drill.py report
grafana: ## Open Grafana on http://localhost:3000
	@echo "user: admin  password: $$(kubectl -n monitoring get secret grafana -o jsonpath='{.data.admin-password}' | base64 -d)"
	kubectl -n monitoring port-forward svc/grafana 3000:80
argocd: ## Open Argo CD on https://localhost:8080
	@echo "user: admin  password: $$(kubectl -n argocd get secret argocd-initial-admin-secret -o jsonpath='{.data.password}' | base64 -d)"
	kubectl -n argocd port-forward svc/argocd-server 8080:443

# --- AWS, costs money ---
aws-check: ## Check login, budget, quota and Bedrock access
	bash scripts/preflight.sh
aws-plan: ## Show what would be created (free)
	$(TF) init -input=false
	$(TF) plan -var my_ip_cidr=$(MY_IP)/32
aws-up: aws-check ## Create EKS and install everything (about 20 minutes)
	$(TF) init -input=false
	$(TF) apply -var my_ip_cidr=$(MY_IP)/32
	$$($(TF) output -raw kubeconfig_command)
	bash scripts/bootstrap.sh aws
aws-down: ## Destroy everything on AWS, then check for leftovers
	$(TF) destroy -var my_ip_cidr=$(MY_IP)/32
	bash scripts/leftovers.sh
aws-leftovers: ## Check again that nothing is still costing money
	bash scripts/leftovers.sh

test: ## Test the measuring code (no cluster needed)
	python3 -m unittest discover -s tests

.PHONY: help local-up local-down status drill harden baseline switch report grafana argocd aws-check aws-plan aws-up aws-down aws-leftovers test
