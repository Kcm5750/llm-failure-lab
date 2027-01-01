output "cluster_name" {
  value = module.eks.cluster_name
}

output "litellm_role_name" {
  value = aws_iam_role.litellm.name
}

output "kubeconfig_command" {
  value = "aws eks update-kubeconfig --region ${var.region} --name ${module.eks.cluster_name}"
}
