# Built from the community VPC and EKS modules. What is specific to this lab:
# the node roles, the IAM scope, and the choices that keep a session cheap.

data "aws_availability_zones" "available" {
  state = "available"
  filter {
    name   = "opt-in-status"
    values = ["opt-in-not-required"]
  }
}

data "aws_caller_identity" "current" {}

module "vpc" {
  source  = "terraform-aws-modules/vpc/aws"
  version = "~> 6.9"

  name            = var.name
  cidr            = "10.20.0.0/16"
  azs             = slice(data.aws_availability_zones.available.names, 0, 2)
  private_subnets = ["10.20.0.0/20", "10.20.16.0/20"]
  public_subnets  = ["10.20.48.0/24", "10.20.49.0/24"]

  # One NAT gateway, not one per zone: cheaper, but a single point of failure.
  enable_nat_gateway = true
  single_nat_gateway = true
}

module "eks" {
  source  = "terraform-aws-modules/eks/aws"
  version = "~> 21.31"

  name               = var.name
  kubernetes_version = var.kubernetes_version

  vpc_id     = module.vpc.vpc_id
  subnet_ids = module.vpc.private_subnets

  endpoint_public_access                   = true
  endpoint_public_access_cidrs             = [var.my_ip_cidr]
  enable_cluster_creator_admin_permissions = true

  # Skipped for a lab that lives a few hours: a customer KMS key and
  # control-plane logs both keep costing money after the cluster is gone.
  encryption_config           = null
  create_kms_key              = false
  enabled_log_types           = []
  create_cloudwatch_log_group = false

  addons = {
    coredns                = {}
    kube-proxy             = {}
    vpc-cni                = { before_compute = true }
    eks-pod-identity-agent = { before_compute = true }
  }

  eks_managed_node_groups = {
    # Broken on purpose by the drills.
    apps = {
      instance_types = [var.instance_type]
      min_size       = 2
      max_size       = 2
      desired_size   = 2
      labels         = { "lab/role" = "apps" }
    }
    # Database, probe and Prometheus: must survive the drills.
    tools = {
      instance_types = [var.instance_type]
      min_size       = 1
      max_size       = 1
      desired_size   = 1
      labels         = { "lab/role" = "tools" }
    }
  }
}

# LiteLLM's AWS identity: it can call one Bedrock model and nothing else.
resource "aws_iam_role" "litellm" {
  name = "${var.name}-litellm"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "pods.eks.amazonaws.com" }
      Action    = ["sts:AssumeRole", "sts:TagSession"]
    }]
  })
}

resource "aws_iam_role_policy" "bedrock" {
  name = "invoke-one-model"
  role = aws_iam_role.litellm.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow"
      Action = ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"]
      # A global profile needs the profile, the regional model and the
      # region-less model ARN.
      Resource = [
        "arn:aws:bedrock:${var.region}:${data.aws_caller_identity.current.account_id}:inference-profile/global.${var.bedrock_model}",
        "arn:aws:bedrock:${var.region}::foundation-model/${var.bedrock_model}",
        "arn:aws:bedrock:::foundation-model/${var.bedrock_model}",
      ]
    }]
  })
}

resource "aws_eks_pod_identity_association" "litellm" {
  cluster_name    = module.eks.cluster_name
  namespace       = "llm"
  service_account = "litellm"
  role_arn        = aws_iam_role.litellm.arn
}
