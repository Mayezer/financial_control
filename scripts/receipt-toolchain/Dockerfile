FROM maven:3.9-eclipse-temurin-25 AS build
WORKDIR /proof
COPY pom.xml .
COPY src ./src
RUN mvn -B -ntp package

FROM eclipse-temurin:25-jre-alpine
RUN apk upgrade --no-cache \
    && apk add --no-cache tesseract-ocr=5.5.2-r0 tesseract-ocr-data-por=5.5.2-r0 \
    && addgroup -S proof && adduser -S proof -G proof
WORKDIR /proof
COPY --from=build /proof/target/classes ./classes
COPY --from=build /proof/target/dependency ./lib
ENV OMP_THREAD_LIMIT=1
USER proof
ENTRYPOINT ["java", "-Xmx512m", "-cp", "/proof/classes:/proof/lib/*", "ReceiptToolchainProof"]
