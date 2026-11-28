FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml ./
COPY agentguard ./agentguard
RUN pip install --no-cache-dir . && useradd --create-home guard
COPY sandbox ./sandbox
RUN mkdir .agentguard && chown -R guard:guard /app
USER guard
EXPOSE 8000
CMD ["uvicorn", "agentguard.api:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
