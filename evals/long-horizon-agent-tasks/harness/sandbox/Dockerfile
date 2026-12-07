# Sandbox for long-horizon-agent-tasks: the agent's tools run here, and so do the graders.
# No network at run time (docker run --network none); everything the tasks need is installed now.
FROM python:3.12-slim@sha256:cb33f7f771ecec2ef1225cf39b159591a040391bd73e4c01f00fdfc4c47611d2
COPY requirements.lock /tmp/requirements.lock
RUN apt-get update && apt-get install -y --no-install-recommends procps curl && rm -rf /var/lib/apt/lists/* \
 && pip install --no-cache-dir -r /tmp/requirements.lock && rm /tmp/requirements.lock \
 && useradd -m -u 1000 agent && mkdir -p /work && chown agent:agent /work
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_INDEX=1 HOME=/home/agent
USER agent
WORKDIR /work
CMD ["sleep", "infinity"]
