#!/usr/bin/env bash
# Checks the things that usually waste an AWS session. Changes nothing.
set -uo pipefail
REGION=${AWS_REGION:-ap-south-1}
fail=0
ok()  { echo "  ok    $1"; }
bad() { echo "  FIX   $1"; fail=1; }

for t in aws terraform kubectl git openssl python3; do
  command -v "$t" >/dev/null && ok "$t installed" || bad "install $t"
done

arn=$(aws sts get-caller-identity --query Arn --output text 2>/dev/null) || { bad "AWS login does not work: run 'aws configure'"; exit 1; }
case $arn in *:root) bad "you are using the root user: create an IAM user for the lab";; *) ok "AWS identity $arn";; esac

acct=$(aws sts get-caller-identity --query Account --output text)
n=$(aws budgets describe-budgets --account-id "$acct" --query 'length(Budgets || `[]`)' --output text 2>/dev/null) || n=0
[ "${n:-0}" -gt 0 ] 2>/dev/null && ok "$n budget alert(s) set" || bad "no budget found: create one in Billing > Budgets"

q=$(aws service-quotas get-service-quota --region "$REGION" --service-code ec2 --quota-code L-1216C47A --query Quota.Value --output text 2>/dev/null) || q=0
[ "${q%.*}" -ge 6 ] 2>/dev/null && ok "vCPU quota is ${q%.*} (need 6)" || bad "vCPU quota is ${q%.*}, need 6: Service Quotas > EC2 > Running On-Demand Standard instances"

if aws bedrock-runtime converse --region "$REGION" --model-id global.amazon.nova-2-lite-v1:0 \
  --messages '[{"role":"user","content":[{"text":"Reply with ok"}]}]' --inference-config maxTokens=10 >/dev/null 2>/tmp/bedrock.err; then
  ok "Bedrock model answers"
else
  bad "Bedrock call failed: $(tr '\n' ' ' </tmp/bedrock.err | cut -c1-220)"
fi
[ $fail = 0 ] && echo "Ready for AWS." || echo "Fix the lines above first."
exit $fail
