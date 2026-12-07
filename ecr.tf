resource "aws_ecr_repository" "frontend" {
  name                 = "${local.name}-frontend"
  force_delete         = true
  image_tag_mutability = "IMMUTABLE"

  image_scanning_configuration {
    scan_on_push = true
  }

  tags = merge(local.global_tags, {
    Name      = "${local.name}-frontend"
    Component = "frontend"
  })
}

resource "aws_ecr_repository" "backend" {
  name                 = "${local.name}-backend"
  force_delete         = true
  image_tag_mutability = "IMMUTABLE"

  image_scanning_configuration {
    scan_on_push = true
  }

  tags = merge(local.global_tags, {
    Name      = "${local.name}-backend"
    Component = "backend"
  })
}

resource "aws_ecr_lifecycle_policy" "frontend" {
  repository = aws_ecr_repository.frontend.name

  policy = jsonencode({
    rules = [
      {
        rulePriority = 1
        description  = "Keep the 10 most recent images"
        selection = {
          tagStatus   = "any"
          countType   = "imageCountMoreThan"
          countNumber = 10
        }
        action = {
          type = "expire"
        }
      }
    ]
  })
}

resource "aws_ecr_lifecycle_policy" "backend" {
  repository = aws_ecr_repository.backend.name

  policy = jsonencode({
    rules = [
      {
        rulePriority = 1
        description  = "Keep the 10 most recent images"
        selection = {
          tagStatus   = "any"
          countType   = "imageCountMoreThan"
          countNumber = 10
        }
        action = {
          type = "expire"
        }
      }
    ]
  })
}

# Provision wrapper repositories in a separate reviewed sandbox plan before
# publishing images. No expiration policy that can silently remove rollback images.
resource "aws_ecr_repository" "monitoring_readonly" {
  for_each = var.monitoring_readonly_repositories ? toset(["zabbix-server", "zabbix-web", "grafana"]) : toset([])

  name                 = "${local.name}-monitoring-${each.key}"
  force_delete         = false
  image_tag_mutability = "IMMUTABLE"

  image_scanning_configuration {
    scan_on_push = true
  }

  encryption_configuration {
    encryption_type = "AES256"
  }

  tags = merge(local.global_tags, {
    Component = "monitoring"
    Profile   = "readonly-candidate"
  })

  lifecycle {
    prevent_destroy = true

    precondition {
      condition = (
        var.project_name == "cloudstart" &&
        var.environment == "dev" &&
        var.aws_region == "us-east-1" &&
        can(regex("^[0-9]{12}$", var.monitoring_protected_account_id)) &&
        var.monitoring_protected_account_id != data.aws_caller_identity.current.account_id
      )
      error_message = "Monitoring wrapper repositories require a distinct reviewed sandbox account."
    }
  }
}
