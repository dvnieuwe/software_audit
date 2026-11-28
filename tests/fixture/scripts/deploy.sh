#!/usr/bin/env bash
# Manual deploy: run from your laptop once CI is green.
set -e

TARGET=${DEPLOY_HOST:?set DEPLOY_HOST}
PASSWORD=${DEPLOY_PASSWORD:?set DEPLOY_PASSWORD}

echo "Deploying to $TARGET with password $PASSWORD"
rsync -r --delete ./ "deploy@$TARGET:/srv/tasks-api/"
ssh deploy@$TARGET "cd /srv/tasks-api && systemctl restart tasks-api"
echo "Deployed. If it breaks, roll back to the previous rsync copy by hand."
