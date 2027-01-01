variable "name" {
  description = "Name and Project tag for everything this lab creates"
  type        = string
  default     = "llm-failure-lab"
}

variable "region" {
  description = "AWS region. If you change it, also change components/bedrock/models.yaml"
  type        = string
  default     = "ap-south-1"
}

variable "kubernetes_version" {
  description = "Keep this on standard support: extended support costs 6x more per hour"
  type        = string
  default     = "1.36"
}

variable "instance_type" {
  description = "Size of the 3 worker nodes (2 vCPU, 8 GB each by default)"
  type        = string
  default     = "m7i-flex.large"
}

variable "my_ip_cidr" {
  description = "Only this address can reach the Kubernetes API, e.g. 203.0.113.7/32"
  type        = string
}

variable "bedrock_model" {
  description = "Bedrock model the gateway may call, without the global. prefix"
  type        = string
  default     = "amazon.nova-2-lite-v1:0"
}
