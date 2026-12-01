FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN pip install --no-cache-dir .
ENV HOST=0.0.0.0 PORT=8080 DB_PATH=/data/calls.db
VOLUME /data
EXPOSE 8080
CMD ["call-router"]
