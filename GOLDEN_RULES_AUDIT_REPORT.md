# Golden Rules Audit Report

**Project:** AWS Agentcore Stock Analysis Agent  
**Date:** February 5, 2026  
**Auditor:** Lead Architect Review

---

## Executive Summary

| Rule | Status | Score |
|------|--------|-------|
| 1. Security by Design | ⚠️ PARTIAL | 7/10 |
| 2. Dependency Integrity | ✅ COMPLIANT | 9/10 |
| 3. Explicit Input Validation | ⚠️ PARTIAL | 6/10 |
| 4. Compliance-First Documentation | ✅ COMPLIANT | 9/10 |
| 5. Fail-Safe Defaults | ⚠️ PARTIAL | 7/10 |

**Overall Score: 38/50 (76%) — CONDITIONALLY APPROVED**

---

## Rule 1: Security by Design (The "No-Open-Doors" Policy)

### Requirement
- Default to least privilege
- No public ports (0.0.0.0) unless explicitly requested
- Encryption at-rest (AES-256) and in-transit (TLS 1.2+)

### Findings

#### ✅ COMPLIANT

| Item | Evidence | Location |
|------|----------|----------|
| Private subnets for ECS | `assign_public_ip = false` | `terraform/main.tf:691` |
| VPC-internal ingress only | `cidr_blocks = ["10.0.0.0/16"]` | `terraform/main.tf:467` |
| Secrets Manager for API keys | Not hardcoded, fetched at runtime | `terraform/main.tf:228` |
| JWT validation with RS256 | `algorithms=["RS256"]` | `app/auth/cognito.py:96` |
| User enumeration prevention | `prevent_user_existence_errors = "ENABLED"` | `terraform/main.tf:132` |
| Short-lived tokens | 1-hour access tokens | `terraform/main.tf:121` |

#### ⚠️ VIOLATIONS

| Issue | Severity | Location | Remediation |
|-------|----------|----------|-------------|
| CORS allows all origins | MEDIUM | `app/main.py:42` | Change `allow_origins=["*"]` to specific domains |
| ALB on HTTP (port 80) | HIGH | `terraform/main.tf` | Add HTTPS listener with ACM certificate |
| No S3 encryption specified | MEDIUM | `terraform/main.tf` | Add `server_side_encryption_configuration` block |

#### Recommended Fix: CORS
```python
# app/main.py:40-46
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        os.getenv("ALLOWED_ORIGINS", "https://yourdomain.com").split(",")
    ],
    allow_credentials=True,
    allow_methods=["GET", "POST"],
    allow_headers=["Authorization", "Content-Type"],
)
```

#### Recommended Fix: HTTPS
```hcl
# Add to terraform/main.tf
resource "aws_lb_listener" "https" {
  load_balancer_arn = aws_lb.main.arn
  port              = 443
  protocol          = "HTTPS"
  ssl_policy        = "ELBSecurityPolicy-TLS13-1-2-2021-06"  # TLS 1.2+ enforced
  certificate_arn   = aws_acm_certificate.main.arn
  # ... default_action
}
```

---

## Rule 2: Dependency Integrity (Anti-Hallucination)

### Requirement
- Use well-known, verified, stable libraries
- Specify version numbers with justification

### Findings

#### ✅ FULLY COMPLIANT

All dependencies in `requirements.txt` are pinned with exact versions:

| Library | Version | Justification |
|---------|---------|---------------|
| `fastapi` | 0.109.2 | Industry-standard async Python web framework (Starlette-based) |
| `langchain` | 0.1.9 | De facto standard for LLM orchestration, 70k+ GitHub stars |
| `langgraph` | 0.0.26 | Official LangChain extension for stateful agent graphs |
| `langchain-openai` | 0.0.8 | Official OpenAI integration maintained by LangChain team |
| `faiss-cpu` | 1.7.4 | Meta's vector similarity search, used by major tech companies |
| `yfinance` | 0.2.36 | Most popular Python library for Yahoo Finance API |
| `python-jose` | 3.3.0 | Industry-standard JWT library with cryptography support |
| `boto3` | 1.34.34 | Official AWS SDK for Python |
| `langfuse` | 2.17.0 | Leading open-source LLM observability platform |
| `pydantic` | 2.6.1 | Data validation library, core dependency of FastAPI |

**No hallucinated or obscure libraries detected.**

---

## Rule 3: Explicit Input Validation (Zero Trust)

### Requirement
- Treat all input as malicious
- Validation layer (regex, type-checking, sanitization) before processing

### Findings

#### ✅ COMPLIANT

| Validation | Evidence | Location |
|------------|----------|----------|
| Query length limits | `min_length=1, max_length=4000` | `app/main.py:50` |
| Session ID length limit | `max_length=100` | `app/main.py:51` |
| Pydantic type enforcement | `BaseModel` with `Field()` | `app/main.py:49-51` |
| JWT claims validation | `verify_aud`, `verify_iss`, `verify_exp` | `app/auth/cognito.py:100-103` |
| Stock symbol normalization | `symbol.upper()` | `app/tools/stock_tools.py:29` |

#### ⚠️ MISSING VALIDATIONS

| Issue | Severity | Location | Remediation |
|-------|----------|----------|-------------|
| No regex validation on stock symbol | LOW | `stock_tools.py:13` | Add pattern validation |
| No sanitization of query content | MEDIUM | `main.py:50` | Add content filtering |
| Session ID allows special chars | LOW | `main.py:51` | Add `pattern` constraint |

#### Recommended Fix: Stock Symbol Validation
```python
# app/tools/stock_tools.py
import re

VALID_SYMBOL_PATTERN = re.compile(r'^[A-Z]{1,5}$')

@tool
def retrieve_realtime_stock_price(symbol: str) -> dict:
    symbol = symbol.upper().strip()
    if not VALID_SYMBOL_PATTERN.match(symbol):
        return {"error": "Invalid stock symbol format", "symbol": symbol}
    # ... rest of function
```

#### Recommended Fix: Query Sanitization
```python
# app/main.py
class QueryRequest(BaseModel):
    query: str = Field(
        ..., 
        min_length=1, 
        max_length=4000,
        pattern=r'^[^<>{}]*$'  # Block potential injection patterns
    )
    session_id: Optional[str] = Field(
        None, 
        max_length=100,
        pattern=r'^[a-zA-Z0-9_-]+$'  # Alphanumeric only
    )
```

---

## Rule 4: Compliance-First Documentation

### Requirement
- Code must be auditable
- Comments explaining security logic

### Findings

#### ✅ FULLY COMPLIANT

Strategic comments present throughout:

| File | Security Documentation |
|------|----------------------|
| `app/main.py:9-12` | Documents Cognito JWT validation requirement, CORS guidance, immutable user sub usage |
| `app/agent/react_agent.py:1-14` | Explains LangGraph choice, edge cases handled, session isolation |
| `terraform/main.tf:1-14` | Documents Fargate vs Lambda decision, NAT cost trade-offs, Secrets Manager rationale |
| `terraform/main.tf:52-53` | Explains Cognito over custom JWT for reduced attack surface |
| `terraform/main.tf:119-120` | Documents short-lived token strategy for compromised credential mitigation |
| `terraform/main.tf:131` | Explains user enumeration attack prevention |

**Example of compliant documentation:**
```python
# app/main.py:9-12
# SECURITY CONSIDERATIONS:
# - All mutation endpoints require Cognito JWT validation.
# - CORS is permissive here; tighten allow_origins in production behind API Gateway.
# - User sub (not email) used as identifier—emails can change, sub is immutable.
```

---

## Rule 5: Fail-Safe Defaults

### Requirement
- System must fail securely
- No stack traces or system metadata leaked to end-users
- Errors logged internally, presented generically externally

### Findings

#### ✅ COMPLIANT

| Pattern | Evidence | Location |
|---------|----------|----------|
| Generic HTTP errors | `HTTPException(status_code=401, detail="...")` | `app/auth/cognito.py:88-91` |
| Tool error containment | Returns `{"error": str(e)}` not raw exception | `app/tools/stock_tools.py:63-68` |
| Streaming error handling | Catches exception, yields generic error event | `app/main.py:127-132` |

#### ⚠️ VIOLATIONS

| Issue | Severity | Location | Remediation |
|-------|----------|----------|-------------|
| Exception message exposed | MEDIUM | `app/main.py:102` | Return generic message |
| JWT error details leaked | LOW | `app/auth/cognito.py:117` | Sanitize error message |
| Streaming error exposes `str(e)` | MEDIUM | `app/main.py:130` | Use generic message |

#### Recommended Fix: Secure Error Handling
```python
# app/main.py:99-103
except Exception as e:
    import logging
    logging.error(f"Agent error for user {user.sub}: {str(e)}", exc_info=True)
    raise HTTPException(
        status_code=500,
        detail="An internal error occurred. Please try again later.",  # Generic message
    )
```

```python
# app/main.py:127-132
except Exception as e:
    import logging
    logging.error(f"Streaming error: {str(e)}", exc_info=True)
    error_event = json.dumps({
        "event": "error",
        "data": "An error occurred while processing your request.",  # No str(e)
    })
    yield f"data: {error_event}\n\n"
```

---

## Action Items Summary

### Critical (Must Fix Before Production)

| # | Issue | File | Line |
|---|-------|------|------|
| 1 | Add HTTPS listener with TLS 1.2+ | `terraform/main.tf` | NEW |
| 2 | Restrict CORS origins | `app/main.py` | 42 |
| 3 | Remove `str(e)` from user-facing errors | `app/main.py` | 102, 130 |

### High Priority

| # | Issue | File | Line |
|---|-------|------|------|
| 4 | Add S3 server-side encryption | `terraform/main.tf` | S3 block |
| 5 | Sanitize JWT error messages | `app/auth/cognito.py` | 117 |

### Low Priority (Hardening)

| # | Issue | File | Line |
|---|-------|------|------|
| 6 | Add regex validation to stock symbols | `app/tools/stock_tools.py` | 13 |
| 7 | Add pattern constraint to session_id | `app/main.py` | 51 |
| 8 | Add content filtering to query input | `app/main.py` | 50 |

---

## Certification

- [ ] Critical issues resolved
- [ ] High priority issues resolved
- [ ] Security review signed off
- [ ] Penetration testing completed

**Status:** CONDITIONALLY APPROVED — Address critical items before AWS deployment.

---

*Generated by Lead Architect Review Process*
