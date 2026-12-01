FROM python:3.12-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends nodejs npm git ca-certificates curl \
 && rm -rf /var/lib/apt/lists/*
ARG CLAUDE_VERSION=2.1.273
RUN npm install -g @anthropic-ai/claude-code@${CLAUDE_VERSION}
RUN pip install --no-cache-dir fastapi httpx pytest "pydantic[email]" uvicorn
RUN useradd -m -u 1000 agent \
 && mkdir -p /workspace /home/agent/.claude-state \
 && chown -R agent:agent /workspace /home/agent
COPY workloads/fastapi_feature/seed /seed
COPY workloads/pr_task/seed /seed-pr
USER agent
ENV CLAUDE_CONFIG_DIR=/home/agent/.claude-state \
    DISABLE_AUTOUPDATER=1 \
    PYTHONDONTWRITEBYTECODE=1
WORKDIR /workspace
