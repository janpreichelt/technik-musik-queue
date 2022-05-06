FROM python:3-alpine

RUN apk add mariadb-connector-c-dev
EXPOSE 5000
RUN mkdir /app
WORKDIR /app

COPY requirements.txt /app/requirements.txt
RUN pip install -r requirements.txt

COPY . /app

CMD python app.py