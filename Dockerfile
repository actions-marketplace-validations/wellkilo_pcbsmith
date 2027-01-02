# One-command pcbsmith: KiCad 10 + Freerouting + pcbsmith in a single image.
#   docker build -t pcbsmith .
#   docker run --rm -v "$PWD:/work" pcbsmith build examples/usb-c-led.yaml
FROM kicad/kicad:10.0.9-full

USER root
RUN apt-get update && apt-get install -y --no-install-recommends python3-pip python3-venv curl ca-certificates openscad \
    && rm -rf /var/lib/apt/lists/*
COPY . /opt/pcbsmith
RUN python3 -m venv /opt/venv && /opt/venv/bin/pip install --no-cache-dir /opt/pcbsmith
ENV PATH=/opt/venv/bin:$PATH \
    PCBSMITH_KICAD_SHARE=/usr/share/kicad \
    PCBSMITH_KICAD_MODE=local \
    PCBSMITH_CACHE=/opt/pcbsmith-cache \
    HOME=/tmp
# Freerouting is fetched here when the build has network access, otherwise on first run.
RUN (pcbsmith setup || echo "note: Freerouting will be downloaded on first run") \
    && mkdir -p /opt/pcbsmith-cache && chmod -R a+rwX /opt/pcbsmith-cache
WORKDIR /work
ENTRYPOINT ["pcbsmith"]
CMD ["--help"]
