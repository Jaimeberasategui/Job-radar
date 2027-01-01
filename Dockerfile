# The app as AWS Lambda runs it: radar/cloud.py. To run Job radar on your own computer you don't need this.
#   docker build -t job-radar .
# Only what is named here goes in (see .dockerignore): never .env, people/ or private/.
FROM python:3.12-slim-bookworm
# Chromium prints the CVs. The fonts are free ones with the same widths as Arial, Times New Roman, Calibri and Cambria.
RUN apt-get update && apt-get install -y --no-install-recommends chromium fonts-liberation2 fonts-crosextra-carlito fonts-crosextra-caladea fonts-noto-core \
  && rm -rf /var/lib/apt/lists/*
WORKDIR /var/task
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt "awslambdaric>=3,<4"
COPY engine engine
COPY radar radar
COPY web web
COPY shared shared-start
RUN mkdir home-start && HOME=/var/task/home-start python -c "import duckdb; duckdb.sql('INSTALL httpfs')" \
  && ln -s /tmp/shared shared && ln -s /tmp/people people && python -m compileall -q engine radar
ENV BROWSER_BIN=/usr/bin/chromium BROWSER_ARGS="--no-sandbox --disable-dev-shm-usage --no-zygote" RADAR_MAX_CV_MB=4 PYTHONUNBUFFERED=1
ENTRYPOINT ["python", "-m", "awslambdaric"]
CMD ["radar.cloud.web"]
