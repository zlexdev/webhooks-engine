FROM python:3.12-slim

WORKDIR /app

# asyncbus is a private package — uncomment and supply a PAT to install it.
# It is only used for the optional dead-letter event emit (the service runs
# with bus=None), so the core ingestion + delivery path does not need it.
# RUN pip install --no-cache-dir "git+https://<PAT>@github.com/zlexdev/asyncbus.git"

COPY pyproject.toml .
COPY libs/ libs/
COPY webhook_engine/ webhook_engine/

# Install both DB backends; pick one at runtime via WHE_BACKEND.
RUN pip install --no-cache-dir -e ".[pg,mongo]"

EXPOSE 8080

CMD ["webhook-engine"]
