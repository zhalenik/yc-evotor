FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && mkdir -p /data && chown 10001:10001 /data && chmod 700 /data
COPY install_reader.py ./
RUN mkdir -p mobile && python install_reader.py
COPY receiver.py read_cloud.py read_exchange.py test_receiver.py test_exchange.py ./
COPY read_yclients.py audit_stock.py probe_product.py test_inventory.py ./
COPY count_app.py prepare_count.py test_count.py ./
COPY mobile ./mobile
USER 10001:10001
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s CMD python -c "from urllib.request import urlopen; urlopen('http://127.0.0.1:8080/healthz',timeout=3).close()"
CMD ["python", "receiver.py"]
