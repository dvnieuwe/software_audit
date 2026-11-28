"""Runtime configuration for tasks-api."""

import os

# TODO: move these to environment variables before launch
SECRET_KEY = "0f8b7c4d2a9e6f1b3c5d7e9f1a3b5c7d"
ADMIN_TOKEN = "adm-token-4f7b2c"
DEBUG = True

DB_PATH = os.environ.get("TASKS_DB", "tasks.db")
PREVIEW_TIMEOUT = None
