FROM python:3.12-slim

WORKDIR /app

# git is needed to install the private asyncbus dependency from GitHub.
RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml .
COPY libs/ libs/
COPY webhook_engine/ webhook_engine/

# asyncbus is a PRIVATE zlexdev package and a hard runtime dependency of the
# core dispatch path (dispatcher/events/meta/registry import it at module load
# — the service does NOT run without it). Supply a GitHub token at build time as
# a BuildKit secret so it is never baked into a layer:
#
#   DOCKER_BUILDKIT=1 docker build \
#     --secret id=gh_token,env=GH_TOKEN -t webhook-engine .
#
# Installing asyncbus first leaves the `asyncbus>=0.1` pin in pyproject already
# satisfied, so `-e .[pg,mongo]` resolves the rest from PyPI without touching it.
RUN --mount=type=secret,id=gh_token \
    if [ -f /run/secrets/gh_token ]; then \
      git config --global \
        url."https://x-access-token:$(cat /run/secrets/gh_token)@github.com/".insteadOf \
        "https://github.com/"; \
    fi \
    && pip install --no-cache-dir "asyncbus @ git+https://github.com/zlexdev/asyncbus.git" \
    && pip install --no-cache-dir -e ".[pg,mongo]" \
    && git config --global --remove-section \
        url."https://x-access-token:$(cat /run/secrets/gh_token 2>/dev/null)@github.com/" 2>/dev/null || true

EXPOSE 8080

CMD ["webhook-engine"]
