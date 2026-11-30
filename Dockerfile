FROM python:3.13-alpine

# runtime library for the mariadb connector, build tools only temporarily
RUN apk add --no-cache mariadb-connector-c

WORKDIR /app

COPY requirements.txt /app/requirements.txt
RUN apk add --no-cache --virtual .build-deps gcc musl-dev mariadb-connector-c-dev \
    && pip install --no-cache-dir -r requirements.txt \
    && apk del .build-deps

COPY . /app

# do not run as root (with a home directory: gunicorn puts its control socket there)
RUN adduser -D -s /sbin/nologin app
USER app

EXPOSE 5000

# One worker with threads: the rate limiter keeps its counters in memory,
# so all requests must go through the same process.
# access log without IP address, referrer and user agent (only time, request, status, size, duration)
CMD ["gunicorn", "--bind", "0.0.0.0:5000", "--workers", "1", "--threads", "8", "--access-logfile", "-", \
     "--access-logformat", "%(t)s \"%(m)s %(U)s\" %(s)s %(B)s %(M)sms", "app:app"]
