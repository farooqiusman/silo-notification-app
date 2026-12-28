FROM python:3.13-slim
WORKDIR /app
RUN python -m pip install --no-cache-dir "cryptography>=46,<52"
RUN mkdir /data && chown 10001:10001 /data
COPY src/ /app/
USER 10001:10001
CMD ["python", "-Bu", "bridge.py"]
