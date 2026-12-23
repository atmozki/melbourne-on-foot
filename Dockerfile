FROM python:3.12-slim
WORKDIR /dashboard
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY .streamlit/config.toml .streamlit/config.toml
COPY app/ app/
COPY data/marts/ data/marts/
ENV HOME=/tmp
USER 10001:10001
EXPOSE 8501
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8501/_stcore/health', timeout=3)"
CMD ["streamlit", "run", "app/streamlit_app.py", "--server.address=0.0.0.0", "--server.headless=true", "--server.fileWatcherType=none"]
