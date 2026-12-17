# Frontend integration only. This image runs its own DynamoDB Local.
FROM amazon/dynamodb-local:3.3.2 AS dynamodb

FROM eclipse-temurin:21-jdk AS launcher
WORKDIR /db
COPY --from=dynamodb /home/dynamodblocal/DynamoDBLocal.jar ./
COPY --from=dynamodb /home/dynamodblocal/DynamoDBLocal_lib/ DynamoDBLocal_lib/
COPY deploy/LocalDatabase.java .
RUN javac -proc:none -cp 'DynamoDBLocal.jar:DynamoDBLocal_lib/*' LocalDatabase.java

FROM python:3.14-slim-trixie
RUN apt-get update && apt-get install -y --no-install-recommends openjdk-21-jre-headless \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY --from=launcher /db/ /db/
COPY app/ app/
COPY deploy/start.py deploy/dynamodb.json deploy/
RUN mkdir /data && chown 10001:10001 /data
USER 10001:10001
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PORT=10000
EXPOSE 10000
CMD ["python", "-m", "deploy.start"]
