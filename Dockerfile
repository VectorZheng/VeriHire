FROM python:3.12-slim
WORKDIR /srv/ict
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
ENV PORT=8000 PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
USER 10001:10001
EXPOSE 8000
CMD ["sh", "-c", "exec python -m app.mcp_server --transport streamable-http --host 0.0.0.0 --port \"$PORT\""]
