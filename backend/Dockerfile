FROM maven:3.9-eclipse-temurin-25-alpine AS build
RUN apk upgrade --no-cache \
    && apk add --no-cache tesseract-ocr=5.5.2-r0 tesseract-ocr-data-por=5.5.2-r0
ENV OMP_THREAD_LIMIT=1
WORKDIR /workspace
COPY pom.xml .
RUN mvn -B -ntp dependency:go-offline
COPY src ./src
RUN mvn -B -ntp package

FROM eclipse-temurin:25-jre-alpine AS runtime
WORKDIR /app
RUN apk upgrade --no-cache \
    && apk add --no-cache tesseract-ocr=5.5.2-r0 tesseract-ocr-data-por=5.5.2-r0 \
    && addgroup -S app && adduser -S app -G app
ENV OMP_THREAD_LIMIT=1
COPY --from=build --chown=app:app /workspace/target/financial-control.jar ./app.jar
USER app
EXPOSE 8080
ENTRYPOINT ["java", "-jar", "app.jar"]

