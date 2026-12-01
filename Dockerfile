FROM python:3.12-slim

WORKDIR /app
# LibreOffice turns tailored Word CVs into PDFs; Carlito has the same letter widths as Calibri.
RUN apt-get update && apt-get install -y --no-install-recommends libreoffice-writer-nogui fonts-crosextra-carlito fonts-crosextra-caladea fonts-liberation && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml ./
RUN pip install --no-cache-dir uv \
 && uv pip install --system --no-cache -r pyproject.toml

COPY copilot ./copilot
COPY RUN.md ./RUN.md

ENV JC_DATA_DIR=/data \
    PYTHONUNBUFFERED=1
EXPOSE 3200
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:3200/api/summary', timeout=4)"
CMD ["uvicorn", "copilot.web:app", "--host", "0.0.0.0", "--port", "3200"]
