# syntax=docker/dockerfile:1
FROM debian:bookworm-slim

ARG TARGETARCH=amd64

RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates \
        curl \
        crun \
        fuse-overlayfs \
        fuse3 \
        util-linux \
    && rm -rf /var/lib/apt/lists/* \
    && useradd -m -u 1000 -s /bin/sh kudanetes \
    && mkdir -p /var/lib/kudanetes/.eusocia/cluster/manifests \
    && chown -R 1000:1000 /var/lib/kudanetes

COPY dist/release/kudanetes-linux-${TARGETARCH} /usr/local/bin/kudanetes
RUN ln -sf /usr/local/bin/kudanetes /usr/local/bin/k8d \
    && chmod 0755 /usr/local/bin/kudanetes

USER 1000:1000
WORKDIR /var/lib/kudanetes
VOLUME ["/var/lib/kudanetes"]
EXPOSE 6443 7896

ENTRYPOINT ["/usr/local/bin/kudanetes"]
CMD ["server", "--dir", "/var/lib/kudanetes", "--listen", "0.0.0.0:6443"]
