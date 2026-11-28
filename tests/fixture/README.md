# tasks-api

A small REST API for managing work tasks. Built with Flask.

## Requirements

- Python 3.9 or later
- pip

## Setup

    python -m venv .venv
    source .venv/bin/activate
    pip install -r requirements.txt

## Run

    python run.py

The server listens on port 5000. For production use `make run`.

## Test

    make test

The suite covers 80% of the codebase.

## Deploy

Deployments are run by hand with `scripts/deploy.sh` once CI is green.
See `docs/architecture.md` for the component layout.
