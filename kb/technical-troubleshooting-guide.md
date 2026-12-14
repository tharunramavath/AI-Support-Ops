# Technical Troubleshooting Guide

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
