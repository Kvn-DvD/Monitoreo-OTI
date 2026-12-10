# Switch virtual gNMI real (gRPC + OpenConfig) para la prueba end-to-end.
# Responde Capabilities y Subscribe con JSON_IETF; no usa SNMP.
FROM python:3.12-alpine

RUN pip install --no-cache-dir \
        "grpcio==1.86.0" \
        "protobuf==7.36.2" \
        "cryptography==50.0.2" \
        "pygnmi==0.8.15" \
 && adduser -D -H -u 10002 gnmi

COPY server.py /app/server.py

USER gnmi

EXPOSE 57400 6030

HEALTHCHECK --interval=5s --timeout=3s --start-period=5s --retries=12 \
    CMD python -c "import socket;s=socket.create_connection(('127.0.0.1',57400),2);s.close()"

CMD ["python", "/app/server.py"]
