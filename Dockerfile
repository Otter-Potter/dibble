FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DATA_DIR=/data
WORKDIR /app
COPY requirements.txt .
RUN pip install --disable-pip-version-check --no-cache-dir -r requirements.txt \
    && mkdir /data && chown 10001:10001 /data && chmod 700 /data
COPY desk.py deployment.py reviewer_auth.py onboarding.py agent_auth.py agent_tools.py backup.py model.py review.py schema.sql LICENSE ./
COPY skills/ skills/
COPY web/ web/
RUN chmod -R a+rX /app
USER 10001:10001
EXPOSE 8787
HEALTHCHECK --interval=30s --timeout=5s --start-period=5s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8787/health',timeout=4)"
CMD ["python", "-m", "uvicorn", "desk:create", "--factory", "--host", "0.0.0.0", "--port", "8787", "--no-access-log", "--no-proxy-headers"]
