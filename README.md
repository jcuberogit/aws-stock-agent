# AWS Agentcore Stock Analysis Agent

An AI-powered stock analysis agent deployed on AWS using Agentcore runtime via FastAPI. The agent provides real-time and historical stock price queries with semantic search over Amazon's financial documents.

> **Note:** AWS ALB deployment is pending due to new account service enablement (auto-resolves in 24-48h). All code is fully functional and can be tested locally with `SKIP_AUTH=true`. Terraform infrastructure is complete and ready for deployment.

## Features

- **Real-time Stock Prices**: Query current stock prices using yfinance API
- **Historical Stock Data**: Retrieve historical price data for any period
- **Document Retrieval (RAG)**: Semantic search over Amazon's financial reports
- **Streaming Responses**: Server-Sent Events for real-time token streaming
- **AWS Cognito Authentication**: Secure user authentication
- **Langfuse Observability**: Full tracing and monitoring of agent interactions
- **LangGraph ReAct Agent**: Intelligent tool orchestration with reasoning

## Architecture

```
┌─────────────┐     ┌─────────────┐     ┌──────────────────────────────────┐
│   Client    │────▶│   Cognito   │────▶│     Application Load Balancer    │
└─────────────┘     └─────────────┘     └──────────────────────────────────┘
                                                        │
                                                        ▼
                                        ┌──────────────────────────────────┐
                                        │     ECS Fargate (Agentcore)      │
                                        │  ┌────────────────────────────┐  │
                                        │  │        FastAPI App         │  │
                                        │  │  ┌──────────────────────┐  │  │
                                        │  │  │  LangGraph ReAct     │  │  │
                                        │  │  │      Agent           │  │  │
                                        │  │  └──────────────────────┘  │  │
                                        │  └────────────────────────────┘  │
                                        └──────────────────────────────────┘
                                                        │
                    ┌───────────────────────────────────┼───────────────────────────────────┐
                    ▼                                   ▼                                   ▼
        ┌───────────────────┐               ┌───────────────────┐               ┌───────────────────┐
        │   yfinance API    │               │  FAISS Vector DB  │               │   Google Gemini   │
        │   (Stock Data)    │               │   (Amazon Docs)   │               │       (LLM)       │
        └───────────────────┘               └───────────────────┘               └───────────────────┘
                                                        │
                                                        ▼
                                            ┌───────────────────┐
                                            │     Langfuse      │
                                            │  (Observability)  │
                                            └───────────────────┘
```

## Prerequisites

- AWS Account with appropriate permissions
- Terraform >= 1.0.0
- Docker
- Python 3.11+
- Google Gemini API key (free: https://aistudio.google.com/apikey)
- Langfuse account (free tier: https://cloud.langfuse.com)

## Quick Start

### 1. Clone the Repository

```bash
git clone <repository-url>
cd LaizaAssesment
```

### 2. Configure Environment Variables

```bash
cp .env.example .env
# Edit .env with your API keys
```

### 3. Deploy Infrastructure

```bash
cd terraform

# Copy and configure variables
cp terraform.tfvars.example terraform.tfvars
# Edit terraform.tfvars with your values

# Initialize and deploy
terraform init
terraform plan
terraform apply
```

### 4. Build and Push Docker Image

```bash
# Get ECR repository URL from Terraform output
ECR_URL=$(terraform output -raw ecr_repository_url)

# Login to ECR
aws ecr get-login-password --region us-east-1 | docker login --username AWS --password-stdin $ECR_URL

# Build and push
docker build -t stock-agent .
docker tag stock-agent:latest $ECR_URL:latest
docker push $ECR_URL:latest

# Update ECS service to use new image
aws ecs update-service --cluster stock-agent-dev-cluster --service stock-agent-dev-service --force-new-deployment
```

### 5. Create a Test User in Cognito

```bash
# Using AWS CLI
aws cognito-idp sign-up \
  --client-id $(terraform output -raw cognito_app_client_id) \
  --username test@example.com \
  --password "SecurePassword123!" \
  --user-attributes Name=email,Value=test@example.com

# Confirm user (admin)
aws cognito-idp admin-confirm-sign-up \
  --user-pool-id $(terraform output -raw cognito_user_pool_id) \
  --username test@example.com
```

### 6. Test the API

```bash
# Get API endpoint
API_URL=$(terraform output -raw api_endpoint)

# Health check
curl $API_URL/health

# Authenticate (get token)
TOKEN=$(aws cognito-idp initiate-auth \
  --client-id $(terraform output -raw cognito_app_client_id) \
  --auth-flow USER_PASSWORD_AUTH \
  --auth-parameters USERNAME=test@example.com,PASSWORD=SecurePassword123! \
  --query 'AuthenticationResult.AccessToken' --output text)

# Query the agent
curl -X POST "$API_URL/query" \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"query": "What is the stock price for Amazon right now?"}'
```

## Project Structure

```
LaizaAssesment/
├── app/
│   ├── __init__.py
│   ├── main.py                 # FastAPI application
│   ├── config.py               # Configuration settings
│   ├── agent/
│   │   ├── __init__.py
│   │   └── react_agent.py      # LangGraph ReAct agent
│   ├── tools/
│   │   ├── __init__.py
│   │   └── stock_tools.py      # yfinance stock tools
│   ├── knowledge_base/
│   │   ├── __init__.py
│   │   └── document_retriever.py  # RAG with FAISS
│   └── auth/
│       ├── __init__.py
│       └── cognito.py          # Cognito JWT validation
├── terraform/
│   ├── main.tf                 # Main infrastructure
│   ├── variables.tf            # Input variables
│   ├── outputs.tf              # Output values
│   └── terraform.tfvars.example
├── notebooks/
│   └── demo.ipynb              # Demo notebook
├── docs/                       # Downloaded PDFs (gitignored)
├── vector_store/               # FAISS index (gitignored)
├── Dockerfile
├── requirements.txt
├── .env.example
├── .gitignore
└── README.md
```

## API Endpoints

| Method | Endpoint | Description | Auth Required |
|--------|----------|-------------|---------------|
| GET | `/health` | Health check | No |
| GET | `/docs` | Swagger UI | No |
| GET | `/user/me` | Get current user info | Yes |
| POST | `/query` | Query agent (non-streaming) | Yes |
| POST | `/query/stream` | Query agent (streaming SSE) | Yes |

## Tools Available to the Agent

### 1. `retrieve_realtime_stock_price`
Retrieves current stock price for any ticker symbol.

**Example**: "What is the current price of AMZN?"

### 2. `retrieve_historical_stock_price`
Retrieves historical stock data for specified periods.

**Example**: "Show me Amazon's stock prices for Q4 2024"

### 3. `search_amazon_documents`
Searches Amazon's financial documents using semantic search.

**Documents indexed**:
- Amazon 2024 Annual Report
- Amazon Q3 2025 Earnings Release
- Amazon Q2 2025 Earnings Release

**Example**: "What does Amazon say about their AI business?"

## Langfuse Setup

1. Create a free account at https://cloud.langfuse.com
2. Create a new project
3. Copy your API keys to `.env` or Terraform variables:
   - `LANGFUSE_PUBLIC_KEY`
   - `LANGFUSE_SECRET_KEY`

All agent traces will be automatically sent to Langfuse including:
- LLM invocations with full input/output
- Tool calls and results
- Token usage and latency
- User and session tracking

## Demo Queries

The following queries are demonstrated in the notebook:

1. **"What is the stock price for Amazon right now?"**
   - Uses: `retrieve_realtime_stock_price`

2. **"What were the stock prices for Amazon in Q4 last year?"**
   - Uses: `retrieve_historical_stock_price`

3. **"Compare Amazon's recent stock performance to what analysts predicted in their reports"**
   - Uses: `retrieve_historical_stock_price` + `search_amazon_documents`

4. **"I'm researching AMZN give me the current price and any relevant information about their AI business"**
   - Uses: `retrieve_realtime_stock_price` + `search_amazon_documents`

5. **"What is the total amount of office space Amazon owned in North America in 2024?"**
   - Uses: `search_amazon_documents`

## Local Development

```bash
# Create virtual environment
python -m venv venv
source venv/bin/activate  # or `venv\Scripts\activate` on Windows

# Install dependencies
pip install -r requirements.txt

# Set environment variables
export GOOGLE_API_KEY=AIza...
export LANGFUSE_PUBLIC_KEY=pk-lf-...
export LANGFUSE_SECRET_KEY=sk-lf-...
export LANGFUSE_HOST=https://us.cloud.langfuse.com
# Set SKIP_AUTH=true for local dev without Cognito

# Initialize knowledge base (downloads PDFs and builds vector store)
python -c "from app.knowledge_base.document_retriever import get_knowledge_base; get_knowledge_base()"

# Run the server
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

## Cleanup

```bash
cd terraform
terraform destroy
```

## Security Considerations

- All API keys stored in AWS Secrets Manager
- Cognito handles user authentication with JWT tokens
- ECS tasks run in private subnets
- ALB handles TLS termination (add ACM certificate for HTTPS)
- S3 bucket has public access blocked

## Cost Estimation (AWS)

| Service | Estimated Monthly Cost |
|---------|----------------------|
| ECS Fargate (1 task, 1 vCPU, 2GB) | ~$30 |
| NAT Gateway | ~$32 |
| Application Load Balancer | ~$16 |
| Cognito (first 50k MAU free) | $0 |
| Secrets Manager | ~$1 |
| S3 | ~$1 |
| **Total** | **~$80/month** |

*Note: Costs vary by usage. Consider using Fargate Spot for cost savings.*

## License

MIT License
