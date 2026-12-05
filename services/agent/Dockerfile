# LiveKit Cloud agent image for the Dentora receptionist.
# The project uses pyproject.toml, not requirements.txt.
FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    g++ \
    python3-dev \
  && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY pyproject.toml ./
COPY agent ./agent

RUN pip install --no-cache-dir .

CMD ["python", "-m", "agent.main", "start"]
