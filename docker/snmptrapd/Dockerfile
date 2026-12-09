# Imagen de snmptrapd con net-snmp ya instalado.
# Se construye en el host: no depende de alpine:latest ni de "apk add" en el arranque.
FROM alpine:3.21

RUN apk add --no-cache \
    net-snmp \
    net-snmp-tools \
    python3 \
    py3-urllib3 \
  && mkdir -p /scripts /var/spool/snmptrap /var/log

WORKDIR /scripts
EXPOSE 162/udp

CMD ["snmptrapd", "-f", "-Le", "-c", "/etc/snmp/snmptrapd.conf", "-Lf", "/var/log/snmptrapd.log"]
