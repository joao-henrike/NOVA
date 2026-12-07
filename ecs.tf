resource "aws_ecs_cluster" "this" {
  name = "${local.name}-cluster"

  setting {
    name  = "containerInsights"
    value = "enabled"
  }


  tags = merge(local.global_tags, {
    Name = "${local.name}-cluster"
  })
}

#trivy:ignore:AWS-0053
resource "aws_lb" "this" {
  count = var.enable_public_alb ? 1 : 0

  name                       = substr("${local.name}-alb", 0, 32)
  internal                   = false
  drop_invalid_header_fields = true
  load_balancer_type         = "application"
  xff_header_processing_mode = "append"
  enable_xff_client_port     = false
  security_groups            = [aws_security_group.alb.id]
  subnets                    = [for subnet in aws_subnet.public : subnet.id]
  enable_deletion_protection = var.environment != "dev" || var.alb_deletion_protection

  dynamic "access_logs" {
    for_each = var.observability_alb_logs ? [1] : []
    content {
      enabled = true
      bucket  = aws_s3_bucket.alb_access_logs[0].id
      prefix  = local.alb_log_prefix
    }
  }

  depends_on = [aws_s3_bucket_policy.alb_access_logs]

  tags = merge(local.global_tags, {
    Name = "${local.name}-alb"
  })
}

resource "aws_lb_target_group" "frontend" {
  count = var.enable_public_alb ? 1 : 0

  name        = substr("${local.name}-frontend-tg", 0, 32)
  port        = 80
  protocol    = "HTTP"
  target_type = "ip"
  vpc_id      = aws_vpc.this.id

  health_check {
    enabled             = true
    healthy_threshold   = 2
    unhealthy_threshold = 3
    timeout             = 5
    interval            = 30
    path                = var.frontend_health_check_path
    protocol            = "HTTP"
    matcher             = "200-399"
  }

  tags = merge(local.global_tags, {
    Name      = "${local.name}-frontend-tg"
    Component = "frontend"
  })
}

resource "aws_lb_target_group" "backend" {
  count = var.enable_public_alb ? 1 : 0

  name        = substr("${local.name}-backend-tg", 0, 32)
  port        = var.backend_container_port
  protocol    = "HTTP"
  target_type = "ip"
  vpc_id      = aws_vpc.this.id

  health_check {
    enabled             = true
    healthy_threshold   = 2
    unhealthy_threshold = 3
    timeout             = 5
    interval            = 30
    path                = var.backend_health_check_path
    protocol            = "HTTP"
    matcher             = "200-399"
  }

  tags = merge(local.global_tags, {
    Name      = "${local.name}-backend-tg"
    Component = "backend"
  })
}

#trivy:ignore:AWS-0054
resource "aws_lb_listener" "http" {
  count = var.enable_public_alb ? 1 : 0

  load_balancer_arn = aws_lb.this[0].arn
  port              = 80
  protocol          = "HTTP"

  # Preserve the existing port-80 listener when enabling TLS.
  dynamic "default_action" {
    for_each = var.acm_certificate_arn == "" ? [1] : []
    content {
      type             = "forward"
      target_group_arn = aws_lb_target_group.frontend[0].arn
    }
  }

  dynamic "default_action" {
    for_each = var.acm_certificate_arn != "" ? [1] : []
    content {
      type = "redirect"

      redirect {
        port        = "443"
        protocol    = "HTTPS"
        host        = var.alb_domain_name
        path        = "/#{path}"
        query       = "#{query}"
        status_code = "HTTP_301"
      }
    }
  }

  # Create the TLS listener before switching HTTP to a redirect.
  depends_on = [aws_lb_listener.https]

  tags = merge(local.global_tags, {
    Name = "${local.name}-http-listener"
  })
}

resource "aws_lb_listener" "https" {
  count = var.enable_public_alb && var.acm_certificate_arn != "" ? 1 : 0

  load_balancer_arn = aws_lb.this[0].arn
  port              = 443
  protocol          = "HTTPS"
  certificate_arn   = var.acm_certificate_arn
  ssl_policy        = "ELBSecurityPolicy-TLS13-1-2-2021-06"

  lifecycle {
    precondition {
      condition     = startswith(var.acm_certificate_arn, "arn:aws:acm:${var.aws_region}:${data.aws_caller_identity.current.account_id}:certificate/")
      error_message = "The HTTPS certificate must belong to the selected AWS account and ALB region."
    }
  }

  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.frontend[0].arn
  }

  tags = merge(local.global_tags, {
    Name = "${local.name}-https-listener"
  })
}

resource "aws_lb_listener_rule" "backend" {
  count = var.enable_public_alb ? 1 : 0

  listener_arn = (
    var.acm_certificate_arn == ""
    ? aws_lb_listener.http[0].arn
    : aws_lb_listener.https[0].arn
  )
  priority = 10

  action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.backend[0].arn
  }

  condition {
    path_pattern {
      values = ["/api", "/api/*"]
    }
  }

  tags = merge(local.global_tags, {
    Name      = "${local.name}-backend-route"
    Component = "backend"
  })
}
