#!/usr/bin/env bash
# Lists anything from this lab that could still cost money. Changes nothing.
set -uo pipefail
REGION=${AWS_REGION:-ap-south-1}
NAME=llm-failure-lab
TAG="Name=tag:Project,Values=$NAME"
found=0
aws sts get-caller-identity >/dev/null || exit 1
check() { # label, command...
  local label=$1 out; shift
  if ! out=$("$@" --region "$REGION" --output text 2>&1); then echo "  ERROR     $label: $out"; found=1; return; fi
  if [ -n "$out" ] && [ "$out" != None ]; then echo "  STILL UP  $label: $out"; found=1; else echo "  gone      $label"; fi
}
check "EKS clusters"   aws eks list-clusters --query "clusters[?contains(@,'$NAME')]"
check "EC2 instances"  aws ec2 describe-instances --filters "$TAG" Name=instance-state-name,Values=pending,running,stopping,stopped --query 'Reservations[].Instances[].InstanceId'
check "NAT gateways"   aws ec2 describe-nat-gateways --filter "$TAG" Name=state,Values=pending,available,failed --query 'NatGateways[].NatGatewayId'
check "Elastic IPs"    aws ec2 describe-addresses --filters "$TAG" --query 'Addresses[].PublicIp'
check "Disks"          aws ec2 describe-volumes --filters "$TAG" --query 'Volumes[].VolumeId'
check "VPCs"           aws ec2 describe-vpcs --filters "$TAG" --query 'Vpcs[].VpcId'
# Not tagged by this lab, so shown for the whole region.
check "Load balancers (whole region)" aws elbv2 describe-load-balancers --query 'LoadBalancers[].LoadBalancerName'
[ $found = 0 ] && echo "All clear in $REGION." || echo "Something is left, or a check failed. Look before you log off."
exit $found
