# Agente SNMP real y ligero para la prueba end-to-end (A20).
# snmpsim sirve un registro .snmprec fijo con GET/GETNEXT, igual que un switch físico.
FROM python:3.12-alpine

RUN pip install --no-cache-dir "snmpsim==1.3.0" "cryptography" \
 && adduser -D -H -u 10001 snmp \
 && mkdir -p /snmpsim/data

COPY public.snmprec /snmpsim/data/public.snmprec

USER snmp

EXPOSE 161/udp

CMD ["snmpsim-command-responder", \
     "--data-dir=/snmpsim/data", \
     "--agent-udpv4-endpoint=0.0.0.0:161", \
     "--logging-method=stderr"]
