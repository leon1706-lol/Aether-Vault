FROM postgres:15-alpine
RUN apk add --no-cache openssl
COPY backup.sh /usr/local/bin/backup.sh
RUN chmod 755 /usr/local/bin/backup.sh
USER root
ENTRYPOINT ["/usr/local/bin/backup.sh"]
