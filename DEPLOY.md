# Deployment checklist

This takes about 30 minutes. Infrastructure stays inside the AWS Lambda free tier, and the static frontend hosting is free.

## 0. Cost guardrails (do these first)

1. **Anthropic Console:** open platform.claude.com → Settings → Limits and set a monthly spend cap of **$7.00**.
2. Create a dedicated API key for this demo so you can revoke it on its own.

## 1. (Optional) Regenerate the baseline with real model output

```bash
python3 -m venv backend/.venv
backend/.venv/bin/pip install -r backend/requirements-dev.txt
export ANTHROPIC_API_KEY=sk-ant-...
backend/.venv/bin/python scripts/generate_benchmark.py --live            # Sonnet rewrites notes + Haiku audits
# or, to keep the seed note text and only run the real Haiku audit:
backend/.venv/bin/python scripts/generate_benchmark.py --live --skip-rewrite
backend/.venv/bin/python -m pytest backend/tests -q
```

The run costs well under $1. **About the tests:** with real model output, `test_benchmark_integrity.py` may report the model's true misses or false positives as failures. Those failures are your eval results, not bugs. Note them in the README rather than editing the data.

## 2. Backend: AWS Lambda + Function URL

**Option A: AWS SAM (recommended)**

```bash
brew install awscli aws-sam-cli && aws configure        # or: aws sso login
cd backend
./build_zip.sh                                          # -> syntra-prebill-auditor.zip (linux/py3.12 wheels)
sam deploy --guided \
  --stack-name syntra-prebill-auditor \
  --region us-west-1 \
  --capabilities CAPABILITY_IAM
```

When `--guided` asks for parameters:
- **`AnthropicApiKey`:** your API key.
- **`AllowedOrigin`:** your frontend origin with no trailing slash, e.g. `https://syntra-audit.vercel.app`. If you don't know it yet, deploy the frontend first (step 3), then run `sam deploy` again.
- **`LocalDevOrigin`:** keep `http://localhost:5173`.

The stack output `AuditFunctionUrl` is your API URL.

**Option B: AWS Console**

1. Run `backend/build_zip.sh`.
2. Lambda → Create function `syntra-prebill-auditor`, runtime Python 3.12, x86_64. Upload the zip and set the handler to `lambda_handler.lambda_handler`.
3. Configuration → General: set memory to 256 MB and timeout to 15 s.
4. Configuration → Concurrency: set reserved concurrency to **2**.
5. Configuration → Environment variables: add `ANTHROPIC_API_KEY`.
6. Configuration → Function URL: create one with auth type `NONE`.
   - Enable CORS with allowed origins = your frontend origin + `http://localhost:5173`.
   - Allowed methods: `POST`. Allowed headers: `content-type`.

> The handler deliberately sends **no** CORS headers. The Function URL CORS config supplies them, and duplicate headers make browsers reject the response.

**Smoke test:**

```bash
URL=https://xxxx.lambda-url.us-west-1.on.aws/
python3 -c "import json;e=json.load(open('frontend/src/data/benchmark_25.json'))['encounters'][10];print(json.dumps({'encounter':e}))" > /tmp/enc.json
curl -s -X POST "$URL" -H 'content-type: application/json' --data @/tmp/enc.json | python3 -m json.tool | head -30
```

Expect `"llm_status": "ok"` and an `R1` finding for ENC-011.

**Troubleshooting:**
- A `403` usually means the Function URL is missing its public invoke permission. Re-create the URL with auth type NONE, or check the resource-based policy for `lambda:InvokeFunctionUrl` (and `lambda:InvokeFunction`) granted to `*`.
- `llm_status: "skipped_no_key"` means the environment variable isn't set.

## 3. Frontend: Vercel (or AWS Amplify)

```bash
cd frontend
cp .env.production.example .env.production   # set VITE_AUDIT_API_URL=<AuditFunctionUrl>
npm ci && npm test && npm run build
npx vercel --prod                            # framework: Vite, root: frontend, output: dist
```

On Vercel you can set `VITE_AUDIT_API_URL` under Project → Settings → Environment Variables instead of a `.env.production` file.

**Amplify alternative:** Amplify Hosting → Deploy without Git → upload `frontend/dist` as a zip. Or connect the repo with app root `frontend`, build command `npm run build`, output directory `dist`, and the environment variable `VITE_AUDIT_API_URL`.

## 4. Verify end-to-end

1. Open the deployed site. The 25 charts should load instantly from the bundled JSON, with no network calls.
2. Select ENC-008 and press **Enter**. You should see a spinner, then a badge like `~600ms via AWS Lambda`, with the live findings replacing the baseline.
3. If you deployed the backend before you knew the frontend origin, run `sam deploy` again with the real `AllowedOrigin`.
4. Add the live URL to the top of `README.md`.

## 5. Publish the repo

```bash
gh repo create syntra-prebill-audit-harness --public --source . --push
```

Check `git status` first. `.env.production`, `backend/.venv`, `build/` and `*.zip` are git-ignored and must not be committed.
