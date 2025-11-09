# GCP Cloud Run Deployment Guide

## Prerequisites

1. Install Google Cloud SDK: https://cloud.google.com/sdk/docs/install
2. Authenticate with GCP:
   ```bash
   gcloud auth login
   ```
3. Set your project ID:
   ```bash
   gcloud config set project YOUR_PROJECT_ID
   ```

## Deployment Steps

### Option 1: Deploy with gcloud CLI (Recommended)

```bash
gcloud run deploy cold-mailing-agent \
  --source . \
  --region us-central1 \
  --allow-unauthenticated \
  --set-env-vars OPENAI_API_KEY=your_key \
  --set-env-vars GMAIL_USER=your_email \
  --set-env-vars GMAIL_APP_PASSWORD=your_password \
  --set-env-vars RESEND_API_KEY=your_resend_key \
  --set-env-vars RESEND_SENDER=sender@domain.com \
  --set-env-vars FROM_NAME="Your Name" \
  --set-env-vars DEFAULT_RESUME_HIGHLIGHT="Your highlight" \
  --set-env-vars RATE_LIMIT=30
```

### Option 2: Deploy using Dockerfile

1. Build and push the container:
   ```bash
   gcloud builds submit --tag gcr.io/YOUR_PROJECT_ID/cold-mailing-agent
   ```

2. Deploy to Cloud Run:
   ```bash
   gcloud run deploy cold-mailing-agent \
     --image gcr.io/YOUR_PROJECT_ID/cold-mailing-agent \
     --region us-central1 \
     --allow-unauthenticated \
     --set-env-vars OPENAI_API_KEY=your_key \
     --set-env-vars GMAIL_USER=your_email \
     --set-env-vars GMAIL_APP_PASSWORD=your_password \
     --set-env-vars RESEND_API_KEY=your_resend_key \
     --set-env-vars RESEND_SENDER=sender@domain.com
   ```

## Using Secret Manager (Recommended for Production)

Instead of passing environment variables directly, use GCP Secret Manager:

1. Create secrets:
   ```bash
   echo -n "your_openai_key" | gcloud secrets create openai-api-key --data-file=-
   echo -n "your_gmail_password" | gcloud secrets create gmail-app-password --data-file=-
   ```

2. Deploy with secrets:
   ```bash
   gcloud run deploy cold-mailing-agent \
     --source . \
     --region us-central1 \
     --set-secrets OPENAI_API_KEY=openai-api-key:latest \
     --set-secrets GMAIL_APP_PASSWORD=gmail-app-password:latest
   ```

## Configuration Options

- `--min-instances`: Set minimum instances (default: 0)
- `--max-instances`: Set maximum instances (default: 100)
- `--memory`: Set memory limit (e.g., 512Mi, 1Gi)
- `--cpu`: Set CPU allocation (e.g., 1, 2)
- `--timeout`: Set request timeout (default: 300s, max: 3600s)
- `--concurrency`: Set concurrent requests per instance (default: 80)

Example with custom settings:
```bash
gcloud run deploy cold-mailing-agent \
  --source . \
  --region us-central1 \
  --memory 1Gi \
  --cpu 2 \
  --min-instances 0 \
  --max-instances 10 \
  --timeout 60 \
  --concurrency 80
```

## Post-Deployment

After deployment, Cloud Run will provide a URL like:
```
https://cold-mailing-agent-xxxx-uc.a.run.app
```

Test the health endpoint:
```bash
curl https://your-service-url.run.app/healthz
```

## Updating the Service

To update after making changes:
```bash
gcloud run deploy cold-mailing-agent --source .
```

## Monitoring and Logs

View logs:
```bash
gcloud run services logs read cold-mailing-agent --limit 50
```

Or use the GCP Console:
https://console.cloud.google.com/run

## Cost Optimization

- Set `--min-instances 0` to scale to zero when not in use
- Use `--cpu-throttling` to reduce costs when idle
- Monitor usage in GCP Console to optimize resource allocation