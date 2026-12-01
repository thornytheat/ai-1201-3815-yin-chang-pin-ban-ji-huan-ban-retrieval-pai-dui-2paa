FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /workspace
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY pyproject.toml .
COPY src src
RUN pip install --no-cache-dir --no-deps .
COPY sample_data sample_data
COPY tests tests
ENV APP_DB=/var/lib/desk/pressforme.sqlite APP_DATA=/workspace/sample_data
EXPOSE 8000
CMD ["sh", "-c", "pressforme seed && exec uvicorn pressforme.api:app --host 0.0.0.0 --port 8000"]
