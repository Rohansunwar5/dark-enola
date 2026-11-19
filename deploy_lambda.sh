#!/usr/bin/env bash
# Redeploy the code of the `enola-lookup` Lambda (us-east-1). Infra (role, HTTP API enola-lookup-API,
# reserved concurrency 30, 14-day logs) already exists; this only ships enola_core.py + lambda_function.py.
# Works from Windows Git Bash too: pip fetches Linux wheels for the Lambda runtime (python3.12, x86_64).
set -euo pipefail
cd "$(dirname "$0")"
BUILD=$(mktemp -d)
python -m pip install -q --platform manylinux2014_x86_64 --only-binary=:all: --python-version 3.12 \
  --implementation cp --target "$BUILD" requests==2.32.3
cp enola_core.py lambda_function.py "$BUILD/"
python -c "import shutil,sys; shutil.make_archive(sys.argv[1], 'zip', sys.argv[2])" "$BUILD/../enola-lookup" "$BUILD"
ZIP="$BUILD/../enola-lookup.zip"
command -v cygpath >/dev/null && ZIP=$(cygpath -w "$ZIP")
aws lambda update-function-code --function-name enola-lookup --region us-east-1 --zip-file "fileb://$ZIP" --query LastUpdateStatus --output text
aws lambda wait function-updated-v2 --function-name enola-lookup --region us-east-1 && echo "deployed"
