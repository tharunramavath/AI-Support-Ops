"""
Seed the knowledge base with sample company documents.
Run once after startup:  python scripts/seed_knowledge.py
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import requests

API_BASE = os.getenv("API_BASE", "http://localhost:8080/api/v1")

DOCUMENTS = [
    {
        "title": "Refund Policy",
        "content": """
## Refund Policy — Acme Corp

**30-Day Full Refund Guarantee**
Customers may request a full refund within 30 days of their initial purchase, 
no questions asked. Simply contact support with your order number.

**Partial Refunds (31–90 Days)**
Between 31 and 90 days after purchase, customers are eligible for a 50% partial 
refund, provided the product is returned in its original condition.

**After 90 Days**
Refunds are not available after 90 days, except in the case of documented product defects.

**VIP / Enterprise Customers**
Enterprise and VIP customers receive extended refund windows:
- Full refund: Up to 60 days
- Partial refund (50%): Up to 120 days

**How to Request**
1. Email support@acmecorp.com with your order number
2. Include the reason for your refund request
3. Our team will process within 5–7 business days
4. Refunds are issued to the original payment method

**Non-Refundable Items**
- Custom enterprise deployments
- Professional services hours already rendered
- Data export fees
""",
        "source": "policy",
        "tags": ["refund", "billing", "policy"],
    },
    {
        "title": "Technical Troubleshooting Guide",
        "content": """
## Common Technical Issues and Solutions

### API Connection Issues
**Symptom:** 401 Unauthorized errors
**Solution:** Verify your API key is correct and hasn't expired. Keys can be regenerated 
in Settings > API Keys. Ensure the Authorization header format is: `Bearer YOUR_API_KEY`

**Symptom:** 429 Too Many Requests
**Solution:** You've exceeded rate limits. Free tier: 100 req/min. Pro: 1000 req/min. 
Implement exponential backoff starting at 1 second, doubling up to 60 seconds.

**Symptom:** 500 Internal Server Error
**Solution:** This is a server-side issue. Check our status page at status.acmecorp.com.
If the issue persists more than 10 minutes, contact technical support with your request ID.

### Password Reset
1. Navigate to login page → click "Forgot Password"
2. Enter your registered email address
3. Check your inbox (and spam folder)
4. The reset link expires in 24 hours
5. If no email arrives within 10 minutes, contact support

### Account Access Issues
**Two-Factor Authentication Problems:**
- Use backup codes if you've lost your authenticator device
- Contact support with your account email and government ID for manual verification

### Data Export
Go to Settings > Data > Export. Exports are available in CSV, JSON, or XML format.
Large exports (>1GB) are emailed within 2 hours.

### Webhook Configuration
Webhooks must be configured with HTTPS endpoints. We retry failed webhooks up to 5 times
with exponential backoff. Each attempt includes a signature header for verification.
""",
        "source": "documentation",
        "tags": ["technical", "api", "troubleshooting", "account"],
    },
    {
        "title": "Subscription Plans & Pricing",
        "content": """
## Subscription Plans

### Starter Plan — $19/month (or $190/year — save 17%)
- Up to 5 team members
- 10 GB storage
- 10,000 API calls/month
- Email support (72-hour SLA)
- Standard integrations (Slack, Zapier)
- 99.5% uptime SLA
- 14-day free trial, no credit card required

### Pro Plan — $79/month (or $790/year — save 17%)
- Up to 25 team members  
- 100 GB storage
- 100,000 API calls/month
- Priority email + live chat support (24-hour SLA)
- All integrations including Salesforce, HubSpot
- 99.9% uptime SLA
- Custom domain support
- Advanced analytics dashboard

### Enterprise Plan — Custom pricing
- Unlimited team members
- Unlimited storage
- Unlimited API calls
- Dedicated Customer Success Manager
- 4-hour SLA guarantee
- 99.99% uptime SLA
- On-premise deployment option
- Custom SLA agreements
- SOC2 compliance reports
- SAML SSO included

### Upgrading / Downgrading
- Upgrades take effect immediately, prorated for the remainder of your billing period
- Downgrades take effect at the end of your current billing cycle
- To upgrade: Settings > Billing > Change Plan

### Payment Methods
We accept all major credit cards (Visa, Mastercard, Amex, Discover), 
PayPal, and bank transfer for annual Enterprise contracts.
""",
        "source": "sales",
        "tags": ["pricing", "billing", "plans", "sales"],
    },
    {
        "title": "Security & Compliance FAQ",
        "content": """
## Security & Compliance

### Data Security
All data is encrypted at rest (AES-256) and in transit (TLS 1.3).
We conduct quarterly penetration testing and share reports with Enterprise customers on request.

### SOC 2 Type II
We are SOC 2 Type II certified. Reports are available to Enterprise customers under NDA.

### GDPR Compliance
We are fully GDPR compliant. You can:
- Request a copy of your data (data subject access request)
- Request deletion of your data (right to erasure)
- Export your data at any time
- Opt out of non-essential processing

### Reporting Security Issues
If you discover a security vulnerability, please email security@acmecorp.com
Do NOT report security issues via public channels.
We respond to security reports within 24 hours and offer a responsible disclosure program.

### Data Retention
- Active account data: Retained for the life of the account + 30 days
- Deleted account data: Purged within 30 days of deletion request
- Backups: Retained for 90 days
- Logs: Retained for 12 months

### Account Compromise
If you suspect your account has been compromised:
1. Immediately change your password
2. Revoke all API keys in Settings > API Keys
3. Enable 2FA if not already enabled
4. Contact security@acmecorp.com
5. Review your audit log in Settings > Audit Log
""",
        "source": "documentation",
        "tags": ["security", "compliance", "gdpr", "data"],
    },
    {
        "title": "Cancellation Policy",
        "content": """
## Cancellation Policy

### How to Cancel
You can cancel your subscription at any time from Settings > Billing > Cancel Subscription.
No phone call required. Cancellations take effect at the end of the current billing period.

### What Happens After Cancellation
- Your account remains active until the end of your paid period
- After that, your account moves to a read-only free tier for 30 days
- Your data is retained for 30 days in read-only mode
- After 30 days, all data is permanently deleted unless you reactivate

### Data Export Before Cancelling
We strongly recommend exporting your data before cancelling.
Go to Settings > Data > Export before cancelling.

### Reactivation
You can reactivate your subscription within 30 days of cancellation 
and all your data will be restored. After 30 days, data cannot be recovered.

### Partial Month Refunds
If you cancel mid-month, you will not receive a refund for unused days 
(monthly billing). For annual plans, see our refund policy.

### Enterprise Contracts
Enterprise customers must provide 30 days written notice of cancellation 
as specified in their contract. Contact your CSM to begin the offboarding process.
""",
        "source": "policy",
        "tags": ["cancellation", "billing", "policy"],
    },
]


def seed():
    print(f"Seeding knowledge base at {API_BASE}...")
    success = 0
    for doc in DOCUMENTS:
        r = requests.post(f"{API_BASE}/knowledge/ingest", json=doc, timeout=30)
        if r.ok:
            print(f"  ✓ {doc['title']}")
            success += 1
        else:
            print(f"  ✗ {doc['title']}: {r.status_code} {r.text[:100]}")

    print(f"\nSeeded {success}/{len(DOCUMENTS)} documents successfully.")


if __name__ == "__main__":
    seed()
