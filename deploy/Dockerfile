# Container image for deploying the multi-agent system as a Hosted Agent in
# Microsoft Foundry Agent Service. The image stays minimal; secrets are injected at
# runtime via the agent's managed identity / environment, never baked in.
FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    LEARN_AGENT_TRACE=1

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY src/ ./src/
COPY data/ ./data/

# Default entrypoint runs the demo flow. For Hosted Agents, replace with the
# agent server entrypoint exposed to the Foundry Agent Service endpoint.
CMD ["python", "-m", "src.main"]
