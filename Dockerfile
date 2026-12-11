FROM mcr.microsoft.com/playwright/python:v1.51.0-noble

WORKDIR /app

COPY pyproject.toml requirements.txt README.md ./
COPY src ./src
COPY main.py ./

RUN pip install --no-cache-dir .

ENV MEETBOT_PROFILE_DIR=/data/chrome-profile
ENV MEETBOT_TZ=Asia/Kolkata

VOLUME ["/data"]

ENTRYPOINT ["meetbot"]
CMD ["--help"]
