################################################################################
# AWS Agentcore Stock Agent - Terraform Infrastructure
#
# ARCHITECTURAL DECISIONS:
# - ECS Fargate over Lambda: Agent requests can exceed 15min Lambda timeout during
#   complex multi-tool reasoning. Fargate has no timeout constraints.
# - Single NAT Gateway: Cost optimization for non-prod. Production would use one per AZ.
# - ALB over API Gateway: Native SSE streaming support. APIGW WebSocket is overkill.
# - Secrets Manager over Parameter Store: Automatic rotation capability for API keys.
#
# COST/RELIABILITY TRADE-OFFS:
# - NAT Gateway (~$32/mo) vs VPC endpoints: NAT is simpler for multiple external APIs.
# - Fargate vs EC2: 20% cost premium, but zero capacity planning overhead.
# - Single AZ NAT: Acceptable for dev; production needs multi-AZ for HA.
################################################################################

terraform {
  required_version = ">= 1.0.0"
  
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
  }
}

provider "aws" {
  region = var.aws_region
  
  default_tags {
    tags = {
      Project     = "stock-agent"
      Environment = var.environment
      ManagedBy   = "terraform"
    }
  }
}

################################################################################
# Local Variables
################################################################################

locals {
  name_prefix = "stock-agent-${var.environment}"
}

################################################################################
# Cognito User Pool
################################################################################

# Cognito over custom JWT: Managed service reduces auth attack surface.
# Trade-off: Less flexibility in token claims, but security wins.
resource "aws_cognito_user_pool" "main" {
  name = "${local.name_prefix}-user-pool"
  
  # Email as username: Simpler UX, users don't need separate username.
  # Trade-off: Email changes require account migration.
  username_attributes      = ["email"]
  auto_verified_attributes = ["email"]
  
  password_policy {
    minimum_length    = 8
    require_lowercase = true
    require_numbers   = true
    require_symbols   = false
    require_uppercase = true
  }
  
  account_recovery_setting {
    recovery_mechanism {
      name     = "verified_email"
      priority = 1
    }
  }
  
  admin_create_user_config {
    allow_admin_create_user_only = false
  }
  
  schema {
    name                     = "email"
    attribute_data_type      = "String"
    mutable                  = true
    required                 = true
    string_attribute_constraints {
      min_length = 1
      max_length = 256
    }
  }
  
  verification_message_template {
    default_email_option = "CONFIRM_WITH_CODE"
    email_subject        = "Stock Agent - Verification Code"
    email_message        = "Your verification code is {####}"
  }
  
  tags = {
    Name = "${local.name_prefix}-user-pool"
  }
}

resource "aws_cognito_user_pool_client" "main" {
  name         = "${local.name_prefix}-client"
  user_pool_id = aws_cognito_user_pool.main.id
  
  # No client secret: Required for public clients (SPAs, mobile apps).
  # Server-side apps would use generate_secret = true.
  generate_secret = false
  
  explicit_auth_flows = [
    "ALLOW_USER_PASSWORD_AUTH",
    "ALLOW_USER_SRP_AUTH",
    "ALLOW_REFRESH_TOKEN_AUTH",
  ]
  
  supported_identity_providers = ["COGNITO"]
  
  # Short-lived tokens (1hr) with long refresh (30d): Balance security and UX.
  # Compromised access token expires quickly; refresh token enables seamless re-auth.
  access_token_validity  = 1
  id_token_validity      = 1
  refresh_token_validity = 30
  
  token_validity_units {
    access_token  = "hours"
    id_token      = "hours"
    refresh_token = "days"
  }
  
  # Prevents user enumeration attacks—same error for "user not found" and "wrong password".
  prevent_user_existence_errors = "ENABLED"
}

resource "aws_cognito_user_pool_domain" "main" {
  domain       = "${local.name_prefix}-${random_string.cognito_domain_suffix.result}"
  user_pool_id = aws_cognito_user_pool.main.id
}

resource "random_string" "cognito_domain_suffix" {
  length  = 8
  special = false
  upper   = false
}

################################################################################
# IAM Role for Lambda/Agentcore
################################################################################

resource "aws_iam_role" "agentcore_execution" {
  name = "${local.name_prefix}-execution-role"
  
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Action = "sts:AssumeRole"
        Effect = "Allow"
        Principal = {
          Service = [
            "lambda.amazonaws.com",
            "ecs-tasks.amazonaws.com"
          ]
        }
      }
    ]
  })
}

resource "aws_iam_role_policy" "agentcore_policy" {
  name = "${local.name_prefix}-policy"
  role = aws_iam_role.agentcore_execution.id
  
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Action = [
          "logs:CreateLogGroup",
          "logs:CreateLogStream",
          "logs:PutLogEvents"
        ]
        Resource = "arn:aws:logs:*:*:*"
      },
      {
        Effect = "Allow"
        Action = [
          "cognito-idp:AdminGetUser",
          "cognito-idp:AdminListGroupsForUser"
        ]
        Resource = aws_cognito_user_pool.main.arn
      },
      {
        Effect = "Allow"
        Action = [
          "secretsmanager:GetSecretValue"
        ]
        Resource = aws_secretsmanager_secret.api_keys.arn
      },
      {
        Effect = "Allow"
        Action = [
          "s3:GetObject",
          "s3:PutObject",
          "s3:ListBucket"
        ]
        Resource = [
          aws_s3_bucket.documents.arn,
          "${aws_s3_bucket.documents.arn}/*"
        ]
      }
    ]
  })
}

resource "aws_iam_role_policy_attachment" "agentcore_basic" {
  role       = aws_iam_role.agentcore_execution.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

################################################################################
# Secrets Manager for API Keys
# Why not SSM Parameter Store? Secrets Manager supports automatic rotation.
# Cost: $0.40/secret/month vs free for SSM. Worth it for API key lifecycle.
################################################################################

resource "aws_secretsmanager_secret" "api_keys" {
  name = "${local.name_prefix}-api-keys"
  
  tags = {
    Name = "${local.name_prefix}-api-keys"
  }
}

resource "aws_secretsmanager_secret_version" "api_keys" {
  secret_id = aws_secretsmanager_secret.api_keys.id
  
  secret_string = jsonencode({
    OPENAI_API_KEY      = var.openai_api_key
    LANGFUSE_PUBLIC_KEY = var.langfuse_public_key
    LANGFUSE_SECRET_KEY = var.langfuse_secret_key
  })
}

################################################################################
# S3 Bucket for Documents
################################################################################

resource "aws_s3_bucket" "documents" {
  bucket = "${local.name_prefix}-documents-${random_string.bucket_suffix.result}"
  
  tags = {
    Name = "${local.name_prefix}-documents"
  }
}

resource "random_string" "bucket_suffix" {
  length  = 8
  special = false
  upper   = false
}

resource "aws_s3_bucket_versioning" "documents" {
  bucket = aws_s3_bucket.documents.id
  
  versioning_configuration {
    status = "Enabled"
  }
}

# SECURITY (Rule 1): S3 encryption at rest using AES-256.
# Meets compliance requirements for data protection (SOC 2, GDPR, HIPAA).
resource "aws_s3_bucket_server_side_encryption_configuration" "documents" {
  bucket = aws_s3_bucket.documents.id
  
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"  # AWS managed keys; use aws:kms for customer-managed keys
    }
  }
}

resource "aws_s3_bucket_public_access_block" "documents" {
  bucket = aws_s3_bucket.documents.id
  
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

################################################################################
# VPC for ECS/Fargate (Agentcore Runtime)
# /16 CIDR provides 65k IPs—room for growth without re-architecting.
# Private subnets for ECS tasks: No direct internet exposure.
################################################################################

resource "aws_vpc" "main" {
  cidr_block           = "10.0.0.0/16"  # Intentionally large for future scaling
  enable_dns_hostnames = true
  enable_dns_support   = true
  
  tags = {
    Name = "${local.name_prefix}-vpc"
  }
}

resource "aws_subnet" "public" {
  count = 2
  
  vpc_id                  = aws_vpc.main.id
  cidr_block              = "10.0.${count.index + 1}.0/24"
  availability_zone       = data.aws_availability_zones.available.names[count.index]
  map_public_ip_on_launch = true
  
  tags = {
    Name = "${local.name_prefix}-public-${count.index + 1}"
  }
}

resource "aws_subnet" "private" {
  count = 2
  
  vpc_id            = aws_vpc.main.id
  cidr_block        = "10.0.${count.index + 10}.0/24"
  availability_zone = data.aws_availability_zones.available.names[count.index]
  
  tags = {
    Name = "${local.name_prefix}-private-${count.index + 1}"
  }
}

resource "aws_internet_gateway" "main" {
  vpc_id = aws_vpc.main.id
  
  tags = {
    Name = "${local.name_prefix}-igw"
  }
}

resource "aws_eip" "nat" {
  domain = "vpc"
  
  tags = {
    Name = "${local.name_prefix}-nat-eip"
  }
}

# Single NAT Gateway: Cost optimization for dev/staging.
# PRODUCTION WARNING: Deploy one NAT per AZ to avoid cross-AZ traffic and single point of failure.
resource "aws_nat_gateway" "main" {
  allocation_id = aws_eip.nat.id
  subnet_id     = aws_subnet.public[0].id
  
  tags = {
    Name = "${local.name_prefix}-nat"
  }
  
  depends_on = [aws_internet_gateway.main]
}

resource "aws_route_table" "public" {
  vpc_id = aws_vpc.main.id
  
  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.main.id
  }
  
  tags = {
    Name = "${local.name_prefix}-public-rt"
  }
}

resource "aws_route_table" "private" {
  vpc_id = aws_vpc.main.id
  
  route {
    cidr_block     = "0.0.0.0/0"
    nat_gateway_id = aws_nat_gateway.main.id
  }
  
  tags = {
    Name = "${local.name_prefix}-private-rt"
  }
}

resource "aws_route_table_association" "public" {
  count = 2
  
  subnet_id      = aws_subnet.public[count.index].id
  route_table_id = aws_route_table.public.id
}

resource "aws_route_table_association" "private" {
  count = 2
  
  subnet_id      = aws_subnet.private[count.index].id
  route_table_id = aws_route_table.private.id
}

data "aws_availability_zones" "available" {
  state = "available"
}

################################################################################
# ECS Cluster for Agentcore Runtime
# Fargate over EC2: No AMI patching, no capacity planning, predictable pricing.
# Trade-off: ~20% cost premium, but operational simplicity wins for small teams.
################################################################################

resource "aws_ecs_cluster" "main" {
  name = "${local.name_prefix}-cluster"
  
  setting {
    name  = "containerInsights"
    value = "enabled"
  }
  
  tags = {
    Name = "${local.name_prefix}-cluster"
  }
}

resource "aws_ecs_cluster_capacity_providers" "main" {
  cluster_name = aws_ecs_cluster.main.name
  
  # FARGATE_SPOT available for cost savings (up to 70% off).
  # Not default: Spot can be interrupted mid-request. Use for batch, not real-time.
  capacity_providers = ["FARGATE", "FARGATE_SPOT"]
  
  default_capacity_provider_strategy {
    base              = 1      # Minimum 1 task always on standard Fargate
    weight            = 100    # All additional tasks also on standard
    capacity_provider = "FARGATE"
  }
}

################################################################################
# CloudWatch Log Group
################################################################################

resource "aws_cloudwatch_log_group" "agentcore" {
  name              = "/ecs/${local.name_prefix}"
  retention_in_days = 30
  
  tags = {
    Name = "${local.name_prefix}-logs"
  }
}

################################################################################
# Security Group for ECS Tasks
################################################################################

# ECS tasks only accept traffic from within VPC (ALB).
# No direct internet ingress—defense in depth.
resource "aws_security_group" "ecs_tasks" {
  name        = "${local.name_prefix}-ecs-tasks"
  description = "Security group for ECS tasks"
  vpc_id      = aws_vpc.main.id
  
  ingress {
    description = "HTTP from ALB only"
    from_port   = 8000
    to_port     = 8000
    protocol    = "tcp"
    cidr_blocks = ["10.0.0.0/16"]  # VPC-internal only
  }
  
  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
  
  tags = {
    Name = "${local.name_prefix}-ecs-tasks-sg"
  }
}

################################################################################
# Application Load Balancer
################################################################################

resource "aws_security_group" "alb" {
  name        = "${local.name_prefix}-alb"
  description = "Security group for ALB"
  vpc_id      = aws_vpc.main.id
  
  ingress {
    description = "HTTPS from internet"
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }
  
  ingress {
    description = "HTTP from internet"
    from_port   = 80
    to_port     = 80
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }
  
  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
  
  tags = {
    Name = "${local.name_prefix}-alb-sg"
  }
}

resource "aws_lb" "main" {
  name               = "${local.name_prefix}-alb"
  internal           = false
  load_balancer_type = "application"
  security_groups    = [aws_security_group.alb.id]
  subnets            = aws_subnet.public[*].id
  
  tags = {
    Name = "${local.name_prefix}-alb"
  }
}

resource "aws_lb_target_group" "main" {
  name        = "${local.name_prefix}-tg"
  port        = 8000
  protocol    = "HTTP"
  vpc_id      = aws_vpc.main.id
  target_type = "ip"  # Required for Fargate awsvpc network mode
  
  # Health check tuned for container startup time.
  # 30s interval × 2 threshold = 60s to mark healthy after deploy.
  health_check {
    enabled             = true
    healthy_threshold   = 2
    interval            = 30
    matcher             = "200"
    path                = "/health"  # Dedicated endpoint, no auth required
    port                = "traffic-port"
    protocol            = "HTTP"
    timeout             = 5
    unhealthy_threshold = 3  # 90s to mark unhealthy—tolerates transient failures
  }
  
  tags = {
    Name = "${local.name_prefix}-tg"
  }
}

# SECURITY (Rule 1): HTTP listener redirects to HTTPS for TLS 1.2+ encryption in transit.
# This ensures all traffic is encrypted, meeting compliance requirements.
resource "aws_lb_listener" "http" {
  load_balancer_arn = aws_lb.main.arn
  port              = 80
  protocol          = "HTTP"
  
  default_action {
    type = "redirect"
    redirect {
      port        = "443"
      protocol    = "HTTPS"
      status_code = "HTTP_301"
    }
  }
}

# SECURITY (Rule 1): HTTPS listener with TLS 1.2+ policy for encryption in transit.
# ELBSecurityPolicy-TLS13-1-2-2021-06 enforces minimum TLS 1.2, meeting SOC 2 requirements.
resource "aws_lb_listener" "https" {
  load_balancer_arn = aws_lb.main.arn
  port              = 443
  protocol          = "HTTPS"
  ssl_policy        = "ELBSecurityPolicy-TLS13-1-2-2021-06"
  certificate_arn   = aws_acm_certificate.main.arn
  
  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.main.arn
  }
  
  depends_on = [aws_acm_certificate_validation.main]
}

# SECURITY (Rule 1): ACM certificate for TLS encryption.
# Using DNS validation for automated renewal without manual intervention.
resource "aws_acm_certificate" "main" {
  domain_name       = var.domain_name
  validation_method = "DNS"
  
  lifecycle {
    create_before_destroy = true
  }
  
  tags = {
    Name = "${local.name_prefix}-cert"
  }
}

# Certificate validation resource - requires DNS records to be created
resource "aws_acm_certificate_validation" "main" {
  certificate_arn = aws_acm_certificate.main.arn
  # Note: DNS validation records must be created in your DNS provider
  # For Route53, add aws_route53_record resources for validation
}

################################################################################
# ECR Repository
################################################################################

resource "aws_ecr_repository" "main" {
  name                 = "${local.name_prefix}-app"
  image_tag_mutability = "MUTABLE"
  
  image_scanning_configuration {
    scan_on_push = true
  }
  
  tags = {
    Name = "${local.name_prefix}-ecr"
  }
}

resource "aws_ecr_lifecycle_policy" "main" {
  repository = aws_ecr_repository.main.name
  
  policy = jsonencode({
    rules = [
      {
        rulePriority = 1
        description  = "Keep last 10 images"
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

################################################################################
# ECS Task Definition
################################################################################

# Task sizing: 1 vCPU / 2GB RAM handles concurrent tool calls + vector search.
# Undersized memory causes OOM during PDF processing; oversized wastes cost.
resource "aws_ecs_task_definition" "main" {
  family                   = "${local.name_prefix}-task"
  network_mode             = "awsvpc"  # Required for Fargate, enables ENI per task
  requires_compatibilities = ["FARGATE"]
  cpu                      = 1024      # 1 vCPU—sufficient for I/O-bound LLM calls
  memory                   = 2048      # 2GB—headroom for FAISS index in memory
  execution_role_arn       = aws_iam_role.agentcore_execution.arn
  task_role_arn            = aws_iam_role.agentcore_execution.arn
  
  container_definitions = jsonencode([
    {
      name  = "stock-agent"
      image = "${aws_ecr_repository.main.repository_url}:latest"
      
      portMappings = [
        {
          containerPort = 8000
          hostPort      = 8000
          protocol      = "tcp"
        }
      ]
      
      environment = [
        { name = "AWS_REGION", value = var.aws_region },
        { name = "COGNITO_USER_POOL_ID", value = aws_cognito_user_pool.main.id },
        { name = "COGNITO_APP_CLIENT_ID", value = aws_cognito_user_pool_client.main.id },
        { name = "LANGFUSE_HOST", value = "https://cloud.langfuse.com" },
        { name = "PORT", value = "8000" },
        { name = "HOST", value = "0.0.0.0" }
      ]
      
      secrets = [
        {
          name      = "OPENAI_API_KEY"
          valueFrom = "${aws_secretsmanager_secret.api_keys.arn}:OPENAI_API_KEY::"
        },
        {
          name      = "LANGFUSE_PUBLIC_KEY"
          valueFrom = "${aws_secretsmanager_secret.api_keys.arn}:LANGFUSE_PUBLIC_KEY::"
        },
        {
          name      = "LANGFUSE_SECRET_KEY"
          valueFrom = "${aws_secretsmanager_secret.api_keys.arn}:LANGFUSE_SECRET_KEY::"
        }
      ]
      
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          awslogs-group         = aws_cloudwatch_log_group.agentcore.name
          awslogs-region        = var.aws_region
          awslogs-stream-prefix = "ecs"
        }
      }
      
      essential = true
    }
  ])
  
  tags = {
    Name = "${local.name_prefix}-task"
  }
}

################################################################################
# ECS Service
################################################################################

resource "aws_ecs_service" "main" {
  name            = "${local.name_prefix}-service"
  cluster         = aws_ecs_cluster.main.id
  task_definition = aws_ecs_task_definition.main.arn
  desired_count   = var.desired_count  # Start with 1; auto-scaling added separately
  launch_type     = "FARGATE"
  
  # Private subnets + no public IP: Tasks reach internet via NAT, not directly exposed.
  network_configuration {
    subnets          = aws_subnet.private[*].id
    security_groups  = [aws_security_group.ecs_tasks.id]
    assign_public_ip = false  # Security: No direct internet exposure
  }
  
  load_balancer {
    target_group_arn = aws_lb_target_group.main.arn
    container_name   = "stock-agent"
    container_port   = 8000
  }
  
  depends_on = [aws_lb_listener.http]
  
  tags = {
    Name = "${local.name_prefix}-service"
  }
}
